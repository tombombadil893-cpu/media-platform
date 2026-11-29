"""Bounded publisher metadata parsers. No script execution or implicit mirrors."""

import ast
import base64
import json
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

from media_platform.provider_http import ProviderError
from media_platform.torrent_meta import parse

ORIGINS = {
    "anidub": "https://tr.anidub.com",
    "anistar": "https://anistar.org",
    "animevost": "https://animevost.org",
}
LABELS = {
    "aniliberty": "AniLiberty",
    "anidub": "AniDUB",
    "anistar": "AniStar",
    "animevost": "Animevost",
}


def poster_url(provider: str, value: Any) -> str | None:
    """Only public raster artwork at known publisher paths; never arbitrary URLs."""
    if (
        provider not in ORIGINS
        or not isinstance(value, str)
        or len(value) > 600
        or any(ord(c) <= 32 for c in value)
    ):
        return None
    try:
        parsed = urlsplit(value)
        origin = f"https://{parsed.netloc}" if parsed.netloc else ORIGINS[provider]
        allowed = {ORIGINS[provider]}
        if provider == "anidub":
            allowed.update({"https://static2.statics.life", "https://static3.statics.life"})
        if (
            parsed.scheme not in {"", "https"}
            or origin not in allowed
            or parsed.fragment
            or (parsed.query and not re.fullmatch(r"v=?[0-9]{1,10}", parsed.query))
            or not re.fullmatch(
                r"/(?:uploads/(?:posts|posters)|tracker/poster|online/poster)/"
                r"[A-Za-z0-9_/-]+\.(?:jpg|jpeg|png|webp)",
                parsed.path,
                re.I,
            )
        ):
            return None
        return origin + parsed.path + ("?" + parsed.query if parsed.query else "")
    except ValueError:
        return None


def decode_page(raw: bytes) -> str:
    declaration = re.search(rb"charset\s*=\s*[\"']?\s*([a-zA-Z0-9_-]+)", raw[:8192], re.I)
    encoding = declaration[1].decode("ascii").lower() if declaration else "utf-8"
    if encoding not in {"utf-8", "utf8", "windows-1251", "cp1251"}:
        raise ProviderError("provider_encoding")
    try:
        return raw.decode(encoding, errors="strict")
    except UnicodeError:
        raise ProviderError("provider_encoding") from None


class Page(HTMLParser):
    def __init__(self, document: str):
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, Any]] = []
        self.words: list[str] = []
        self.images: list[str] = []
        self.heading = 0
        self.anchor: dict[str, Any] | None = None
        self.hidden = 0
        self.feed(document)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        if self.hidden:
            return
        if tag == "img":
            source = dict(attrs).get("src") or ""
            self.images.append(source)
            if self.anchor is not None:
                self.anchor["image"] = source
        if tag in {"h1", "h2", "h3"}:
            self.heading += 1
        if tag == "a":
            self.anchor = {
                "href": dict(attrs).get("href", ""),
                "text": "",
                "heading": bool(self.heading),
            }

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {"h1", "h2", "h3"}:
            self.heading = max(0, self.heading - 1)
        if tag == "a" and self.anchor is not None:
            self.links.append(self.anchor)
            self.anchor = None

    def handle_data(self, data: str) -> None:
        if self.hidden:
            return
        self.words.append(data.strip())
        if self.anchor is not None:
            self.anchor["text"] += data


def clean(value: str) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    if (
        not value
        or len(value) > 300
        or any(ord(c) < 32 for c in value)
        or "://" in value
        or "<" in value
    ):
        raise ProviderError("provider_invalid_search")
    return value


def names(value: str) -> list[str]:
    value = re.sub(
        r"\s*\[\s*(?:OVA\s+)?\d+(?:\s*[-–,]\s*\d+)*(?:\s+из\s+(?:\d+|\?+))?"
        r"(?:\s+(?:серия|серии|серий|эпизод|эпизода|эпизодов))?(?:\s*\+\s*OVA)?\s*\]",
        "",
        value,
        flags=re.I,
    )
    return list(dict.fromkeys(clean(v) for v in value.split(" / ")[:4] if v.strip()))


def media_format(value: str) -> str | None:
    text = value.casefold()
    if re.search(r"\b(dorama|дорама)\b", text):
        return None
    if re.match(r"\s*(?:тв|tv)\b", text):
        return "series"  # e.g. TV (10 episodes + OVA), not a standalone OVA.
    for pattern, result in [
        (r"(?:anime_movie|/movie/|/film/|полнометраж|\bmovie\b|\bфильм\b)", "movie"),
        (r"(?:anime_ova|/ova/|\bova\b|\bов[аa]\b)", "ova"),
        (r"(?:/special/|\bspecial\b|спешл|спецвыпуск)", "special"),
        (r"(?:/ona/|\bona\b|\bweb\b)", "ona"),
        (r"(?:anime_tv|/tv/|\bтв\b|\btv\b|сериал)", "series"),
    ]:
        if re.search(pattern, text):
            return result
    return None


def article_path(provider: str, value: str) -> tuple[str, str] | None:
    parsed = urlsplit(value)
    try:
        if parsed.scheme and parsed.scheme != "https":
            return None
        if parsed.netloc and (
            parsed.hostname != urlsplit(ORIGINS[provider]).hostname
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
    except ValueError:
        return None
    path = parsed.path
    if (
        parsed.query
        or parsed.fragment
        or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,500}", path)
        or ".." in path
    ):
        return None
    match = re.search(r"/(\d{1,10})-[^/]+\.html$", path)
    return (match[1], path) if match else None


def search_page(provider: str, document: str) -> list[dict[str, Any]]:
    if provider == "anistar":
        return anistar_search(document)
    found: dict[str, dict[str, Any]] = {}
    page = Page(document)
    posters = {}
    for link in page.links:
        path = article_path(provider, link["href"] or "")
        image = poster_url(provider, link.get("image"))
        if path and image:
            posters[path[0]] = image
    if provider == "anidub":
        for block in re.split(r'<div[^>]+class=["\']search_post["\'][^>]*>', document)[1:21]:
            card = Page(block)
            card_link = next((a for a in card.links if a["heading"]), None)
            path = article_path(provider, card_link["href"] or "") if card_link else None
            image = next((p for i in card.images if (p := poster_url(provider, i))), None)
            if path and image:
                posters[path[0]] = image
    for link in page.links:
        path = article_path(provider, link["href"] or "")
        if (
            not path
            or not link["heading"]
            or re.search(r"dorama|дорама", path[1] + link["text"], re.I)
        ):
            continue
        try:
            titles = names(link["text"])
        except ProviderError:
            continue
        if titles:
            found[path[0]] = {
                "provider": provider,
                "source_id": path[0],
                "path": path[1],
                "titles": titles,
                "format": media_format(path[1]) or media_format(" ".join(titles)),
                "year": None,
                "poster": posters.get(path[0]),
            }
        if len(found) >= 20:
            break
    return list(found.values())


def anistar_search(document: str) -> list[dict[str, Any]]:
    results = []
    # AniStar's search response uses title_left/news_header rather than H2 cards.
    # News and manga share that search; require an explicit audiovisual type field.
    for block in re.split(r'<div[^>]+class=["\']news_header["\'][^>]*>', document)[1:21]:
        page = Page(block)
        link = next((a for a in page.links if article_path("anistar", a["href"] or "")), None)
        fields = " ".join(page.words)
        field = re.search(r"(?:Серии|Тип)\s*:?[ \t]*([^:]{1,70})", fields, re.I)
        kind = media_format(field[1]) if field else None
        if not link or not kind:
            continue
        path = article_path("anistar", link["href"])
        assert path
        year = re.search(r"Год (?:выпуска|выхода)\s*:\s*((?:19|20)\d{2})", fields, re.I)
        results.append(
            {
                "provider": "anistar",
                "source_id": path[0],
                "path": path[1],
                "titles": names(link["text"]),
                "format": kind,
                "year": int(year[1]) if year else None,
                "poster": next((p for i in page.images if (p := poster_url("anistar", i))), None),
            }
        )
    return results


def literal_series(value: str) -> list[dict[str, Any]]:
    if len(value) > 24000:
        raise ProviderError("provider_episode_limit")
    # Only literal dictionaries of strings are accepted. Never eval publisher JavaScript.
    try:
        tree = ast.parse(value, mode="eval").body
        if not isinstance(tree, ast.Dict) or len(tree.keys) > 200:
            raise ValueError
        pairs = []
        for key, item in zip(tree.keys, tree.values, strict=True):
            if (
                not isinstance(key, ast.Constant)
                or not isinstance(item, ast.Constant)
                or type(key.value) is not str
                or type(item.value) is not str
            ):
                raise ValueError
            match = re.fullmatch(r"\s*(\d{1,5})\s+серия\s*", key.value, re.I)
            if not match or not re.fullmatch(r"[0-9]{1,15}", item.value):
                continue  # trailers, specials and unknown labels stay out of regular episodes
            pairs.append({"source_episode_id": item.value, "number": int(match[1])})
        if len({p["number"] for p in pairs}) != len(pairs) or len(
            {p["source_episode_id"] for p in pairs}
        ) != len(pairs):
            raise ValueError
        return sorted(pairs, key=lambda item: item["number"])
    except ValueError, SyntaxError, RecursionError:
        raise ProviderError("provider_invalid_episodes") from None


def vost_details(document: dict[str, Any], source_id: str) -> dict[str, Any]:
    rows = document.get("data")
    if not isinstance(rows, list) or len(rows) != 1 or str(rows[0].get("id")) != source_id:
        raise ProviderError("provider_identity_changed")
    row = rows[0]
    year = re.search(r"\b(?:19|20)\d{2}\b", str(row.get("year", "")))
    count = re.search(r"(?:из|of)\s+(\d{1,4})\b", str(row.get("title", "")), re.I)
    genres = row.get("genre", [])
    if isinstance(genres, str):
        genres = [g.strip() for g in genres.split(",")]
    rating = row.get("rating")
    metadata = {
        "genres": [
            g for g in genres[:30] if isinstance(g, str) and 0 < len(g) <= 80 and "<" not in g
        ]
        if isinstance(genres, list)
        else [],
        "total_episodes": int(count[1]) if count else None,
        "rating": rating if type(rating) in {int, float} and 0 <= rating <= 10 else None,
        "airing_status": row.get("status")
        if row.get("status") in {"ongoing", "completed", "upcoming"}
        else None,
    }
    return {
        "provider": "animevost",
        "source_id": source_id,
        "titles": names(row["title"]),
        "format": media_format(str(row.get("type", ""))),
        "year": int(year[0]) if year else None,
        "episodes": literal_series(row["series"]),
        "torrents": [],
        "voice_attested": True,
        "metadata": metadata,
    }


def torrent_links(provider: str, document: str) -> tuple[list[dict[str, Any]], bool]:
    page = Page(document)
    links: list[dict[str, Any]] = []
    endpoint = "download" if provider == "anidub" else "gettorrent"
    pattern = re.compile(
        rf"(?:{re.escape(ORIGINS[provider])}(?::443)?)?/engine/{endpoint}\.php\?id=(\d{{1,10}})$"
    )
    for link in page.links:
        match = pattern.fullmatch(link["href"] or "")
        if match and match[1] not in {t["id"] for t in links}:
            episode = re.search(r"Серия\s+(\d{1,5})\b", link["text"], re.I)
            links.append(
                {
                    "id": match[1],
                    "label": clean(link["text"] or "Torrent"),
                    "episode": int(episode[1]) if episode else None,
                }
            )
    voice = bool(
        re.search(
            r"Озвуч(?:ивание|ка)\s*:?.{0,100}(?:AniDUB|русская озвучка|многоголосая)",
            " ".join(page.words),
            re.I,
        )
    )
    if provider == "anidub":
        # Named performers support this publisher's Russian-voicing attestation;
        # stream binding and the user's explicit trust review remain separate.
        declared = re.search(r"Озвучивание\s*:\s*([^:]{2,150})", " ".join(page.words), re.I)
        voice = bool(
            declared and not re.match(r"(?:нет|отсутствует|субтитры)\b", declared[1], re.I)
        )
    return links[:1000], voice


def torrent_files(raw: bytes) -> dict[str, Any]:
    meta = parse(base64.b64encode(raw).decode("ascii"))
    files = []
    for index, (name, size) in enumerate(zip(meta.names, meta.sizes, strict=True)):
        if not name.lower().endswith((".mp4", ".mkv", ".webm")):
            continue
        number = re.search(r"(?:^|[ ._-])s(\d{1,3})e(\d{1,5})(?:[ ._-]|$)", name, re.I)
        suffix = re.sub(r"\.[a-zA-Z0-9]+$", "", name)
        suffix = re.sub(
            r"(?:\s*\[(?:480|720|1080|2160)p\]|\s+(?:MVO|SVO|DUB|RUS))+$", "", suffix, flags=re.I
        )
        trailing = re.search(r"(?:_| - )(\d{1,5})$", suffix)
        bracketed = re.search(
            r"\[(\d{1,3})\](?=[_. -]*\[(?:[hx]26[45](?:_|\b)|av1\b|(?:480|720|1080|2160)p\b))",
            name,
            re.I,
        )
        resolution = re.search(r"\b(480|720|1080|2160)p\b", name, re.I)
        files.append(
            {
                "index": index,
                "name": name,
                "size_bytes": size,
                "season_hint": int(number[1]) if number else None,
                "episode_hint": int(number[2])
                if number
                else int(trailing[1])
                if trailing
                else int(bracketed[1])
                if bracketed
                else None,
                "resolution": int(resolution[1]) if resolution else None,
                "container": name.rsplit(".", 1)[-1].lower(),
            }
        )
    return {"info_hash": meta.info_hash, "files": files}


def vost_seed(document: str, episode_id: str, info_hash: str) -> str:
    match = re.search(r"\bHASH\s*=\s*['\"]([a-fA-F0-9]{40})['\"]", document)
    seeds = re.search(r"\bWEBSEEDS\s*=\s*(\[[^\]]{1,3000}\])", document)
    if not match or match[1].lower() != info_hash or not seeds:
        raise ProviderError("provider_torrent_changed")
    try:
        values = json.loads(seeds[1])
    except ValueError:
        raise ProviderError("provider_seed_invalid") from None
    if isinstance(values, list):
        for value in values[:8]:
            if not isinstance(value, str) or len(value) > 8192:
                continue
            parsed = urlsplit(value)
            if (
                parsed.scheme == "https"
                and parsed.netloc == "res.trn.su"
                and parsed.path == f"/720/{episode_id}.mp4"
                and not parsed.fragment
                and not any(ord(c) <= 32 for c in value)
            ):
                return value  # Signed query stays exclusively in private resource storage.
    raise ProviderError("provider_seed_unavailable")
