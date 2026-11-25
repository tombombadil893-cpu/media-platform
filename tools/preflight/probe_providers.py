"""Bounded, opt-in public API checks. Never fetch media, torrents, or credentials."""

import argparse
import datetime as dt
import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINTS = {
    "aniliberty_contract": "https://api.anilibria.app/storage/api/docs/v1?aniliberty-api-v1-docs.json",
    "aniliberty_status": "https://api.anilibria.app/api/v1/app/status",
    "kitsu_catalogue": "https://kitsu.app/api/edge/anime?page%5Blimit%5D=1&fields%5Banime%5D=slug,titles,synopsis,episodeCount",
}
LIMIT = 2 * 1024 * 1024


def probe(name, url):
    result = {"name": name, "url": url, "acquisition_enabled": False}
    accept = (
        "application/vnd.api+json" if name == "kitsu_catalogue" else "application/json"
    )
    request = urllib.request.Request(
        url, headers={"User-Agent": "MediaPlatform-Preflight/0.1", "Accept": accept}
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("Response exceeds preflight size limit")
            result.update(
                status=response.status, final_url=response.url, bytes=len(raw)
            )
            result["headers"] = {
                key: value
                for key, value in response.headers.items()
                if key.lower()
                in {
                    "content-type",
                    "retry-after",
                    "cache-control",
                    "x-ratelimit-limit",
                    "x-ratelimit-remaining",
                }
            }
            data = json.loads(raw)
            result["json_type"] = type(data).__name__
            if name == "aniliberty_contract":
                result["sha256"] = hashlib.sha256(raw).hexdigest()
                result["api_info"] = data.get("info")
                result["global_security"] = data.get("security")
                result["paths"] = sorted(data.get("paths", {}))
                result["schema_fields"] = {
                    key: sorted(value.get("properties", {}))
                    for key, value in data.get("components", {})
                    .get("schemas", {})
                    .items()
                    if key
                    in {
                        "models.anime.releases.v1.release.episode",
                        "models.anime.torrents.v1.torrent",
                    }
                }
            elif name == "kitsu_catalogue":
                rows = data.get("data", [])
                result["records_received"] = len(rows)
                result["attribute_names"] = (
                    sorted(rows[0].get("attributes", {})) if rows else []
                )
                result["synopsis_present"] = bool(
                    rows and rows[0].get("attributes", {}).get("synopsis")
                )
                # No catalogue content, descriptions, or media links are retained.
            elif isinstance(data, dict):
                result["field_names"] = sorted(data)
    except urllib.error.HTTPError as exc:
        result.update(status=exc.code, error="HTTPError")
    except (OSError, ValueError) as exc:
        result.update(error=type(exc).__name__, message=str(exc))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Allow three bounded public metadata/documentation requests",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--only", choices=ENDPOINTS, nargs="+")
    args = parser.parse_args()
    if not args.live:
        parser.error("External requests require --live")
    report = {
        "observed_at_utc": dt.datetime.now(dt.UTC).isoformat(),
        "scope": "Public documentation and minimal metadata connectivity; no permission determination",
        "results": [
            probe(name, url)
            for name, url in ENDPOINTS.items()
            if not args.only or name in args.only
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for result in report["results"]:
        print(result["name"], result.get("status", result.get("error")))
    return (
        0
        if all(
            200 <= r.get("status", 0) < 300 and "error" not in r
            for r in report["results"]
        )
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
