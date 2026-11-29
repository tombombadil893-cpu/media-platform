import { useEffect, useRef, useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  ArrowRight,
  Bookmark,
  Check,
  Download,
  Play,
  Search,
  SkipForward,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import {
  Action,
  Confirm,
  Empty,
  Failure,
  Heading,
  Load,
  Poster,
  Section,
  Status,
  TitleGrid,
  Facts,
} from "@/components/common";
import {
  api,
  ApiError,
  bytes,
  label,
  useQuery,
  type Episode,
  type MediaVersion,
  type Title,
  type TitleDetail,
} from "@/lib/api";
import { useHousehold } from "@/lib/context";

export function HomePage() {
  const { profile } = useHousehold();
  const root = "/web/profiles/" + profile!.id;
  const titles = useQuery<{ items: Title[] }>(
      root + "/titles?sort=newest&limit=12",
    ),
    history = useQuery(root + "/history?limit=12"),
    downloads = useQuery(root + "/downloads?limit=5", 15000);
  const featured = titles.data?.items[0];
  return (
    <>
      <Heading
        title={"Good to see you, " + profile!.name}
        description="Your next story is waiting."
      />
      {featured ? (
        <div className="home-hero">
          <div className="hero-decoration">
            <Poster title={featured} wide />
          </div>
          <div className="hero-copy">
            <span className="eyebrow">FROM YOUR COLLECTION</span>
            <h2>{featured.name}</h2>
            <p>
              {featured.year ?? "Year unavailable"} · {label(featured.format)} ·{" "}
              {featured.episodes} known episodes
            </p>
            <div className="row">
              <Button asChild>
                <Link to={"/titles/" + featured.id}>
                  <Play />
                  Open title
                </Link>
              </Button>
              <Button variant="outline" asChild>
                <Link to="/anime">Browse anime</Link>
              </Button>
            </div>
          </div>
        </div>
      ) : (
        <div className="home-hero welcome">
          <div className="hero-copy">
            <span className="eyebrow">YOUR EVENING STARTS HERE</span>
            <h2>A home for every story.</h2>
            <p>
              Your catalogue, saved titles and downloads will appear here as you
              build your collection.
            </p>
            <Button asChild>
              <Link to="/anime">
                Explore your catalogue <ArrowRight />
              </Link>
            </Button>
          </div>
          <div className="hero-symbol">
            <Play />
          </div>
        </div>
      )}
      <div className="main-aside">
        <div>
          <Section title="Continue watching" to="/history">
            <Load query={history}>
              {(data) => {
                const items = data.items
                  .filter(
                    (item: any) => !item.completed_at && item.position_ms > 0,
                  )
                  .slice(0, 3);
                return items.length ? (
                  <div className="continue-grid">
                    {items.map((item: any) => (
                      <Link
                        className="continue-card"
                        key={item.episode_id}
                        to={`/titles/${item.title_id}?episode=${item.episode_id}`}
                      >
                        <div className="continue-image">
                          <Poster title={{ name: item.title }} wide />
                          <span className="play-circle">
                            <Play size={20} />
                          </span>
                        </div>
                        <h3>{item.title}</h3>
                        <p>
                          {item.part} · Episode {item.episode}
                        </p>
                        <Progress
                          value={(100 * item.position_ms) / item.duration_ms}
                        />
                      </Link>
                    ))}
                  </div>
                ) : (
                  <Empty title="Pick up where you leave off">
                    Start a downloaded episode and your progress will appear
                    here.
                  </Empty>
                );
              }}
            </Load>
          </Section>
          <Section title="In your catalogue" to="/anime">
            <Load query={titles}>
              {(data) => <TitleGrid items={data.items} />}
            </Load>
          </Section>
        </div>
        <aside className="stack">
          <div className="panel">
            <Section title="Recent downloads" to="/downloads">
              <Load query={downloads}>
                {(data) =>
                  data.items.length ? (
                    <div className="stack tight">
                      {data.items.map((item: any) => (
                        <Link
                          key={item.id}
                          to={"/downloads/transfers/" + item.id}
                          className="queue-mini"
                        >
                          <strong>
                            {item.title} · E{item.episode}
                          </strong>
                          <Status value={item.state} />
                          <Progress
                            value={
                              (100 * item.bytes_downloaded) / item.size_bytes
                            }
                          />
                          <small>
                            {bytes(item.bytes_downloaded)} /{" "}
                            {bytes(item.size_bytes)}
                          </small>
                        </Link>
                      ))}
                    </div>
                  ) : (
                    <p>All quiet. Reviewed downloads will appear here.</p>
                  )
                }
              </Load>
            </Section>
          </div>
          <div className="panel">
            <span className="eyebrow">JUST THE WAY YOU LIKE IT</span>
            <h3>Your voice, your quality.</h3>
            <p>Set your preferred DUB and quality before the next download.</p>
            <Link className="text-link" to="/settings/audio">
              Audio & quality <ArrowRight size={14} />
            </Link>
          </div>
          <div className="panel">
            <h3>Keep something for later</h3>
            <p>
              Save titles to your watchlist. Monitoring and automatic downloads
              are separate choices.
            </p>
            <Link className="text-link" to="/watchlist">
              Open watchlist <ArrowRight size={14} />
            </Link>
          </div>
        </aside>
      </div>
    </>
  );
}

const catalogueSettled = (data: any) => data.online?.state !== "checking";
export function Browse({ kind }: { kind?: string }) {
  const { profile } = useHousehold();
  const [params, setParams] = useSearchParams();
  const queryText = params.get("q") ?? "";
  const [input, setInput] = useState(queryText);
  useEffect(() => {
    setInput(queryText);
  }, [queryText, kind]);
  const query = useQuery(
    "/web/profiles/" +
      profile!.id +
      (queryText.trim().length >= 2 && (!kind || kind === "anime")
        ? "/anime-discovery?"
        : "/titles?") +
      new URLSearchParams({
        q: queryText,
        status: params.get("status") ?? "all",
        sort: params.get("sort") ?? "name",
        offset: params.get("offset") ?? "0",
        include_sources: "true",
        ...(kind ? { kind } : {}),
      }),
    1500,
    catalogueSettled,
  );
  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    next.set(key, value);
    if (key !== "offset") next.delete("offset");
    setParams(next);
  };
  const name =
    kind === "anime"
      ? "Anime"
      : kind === "movie"
        ? "Movies"
        : kind === "tv"
          ? "TV shows"
          : "Search";
  return (
    <>
      <Heading
        title={name}
        description={
          kind === "anime"
            ? "Every title together. Downloaded when it’s ready. Watched when you’ve been there."
            : "Find your next story in the household catalogue."
        }
      />
      <div className="browse-tools">
        <form
          className="search-box"
          onSubmit={(e) => {
            e.preventDefault();
            if (input.trim() === queryText) query.refresh();
            else update("q", input.trim());
          }}
        >
          <Search size={18} />
          <Input
            aria-label="Search titles"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="English, Japanese or Russian title…"
            maxLength={160}
          />
          <Button type="submit" variant="ghost">
            Search
          </Button>
        </form>
        <select
          aria-label="Availability filter"
          value={params.get("status") ?? "all"}
          onChange={(e) => update("status", e.target.value)}
        >
          <option value="all">All titles</option>
          <option value="downloaded">Downloaded</option>
          <option value="watched">Watched</option>
          <option value="saved">Watchlist</option>
        </select>
        <select
          aria-label="Sort titles"
          value={params.get("sort") ?? "name"}
          onChange={(e) => update("sort", e.target.value)}
        >
          <option value="name">Title A–Z</option>
          <option value="newest">Recently added</option>
          <option value="year">Newest year</option>
        </select>
      </div>
      <Load query={query}>
        {(data) => (
          <>
            {data.online?.state === "checking" && (
              <p className="muted" role="status">
                Updating catalogue matches… Cached results are ready to open.
              </p>
            )}
            {data.online?.state === "disabled" && (
              <p className="callout">
                Online anime catalogue is disabled. Your local library is still
                searchable.
              </p>
            )}
            {data.online?.state === "unavailable" && (
              <div className="callout" role="status">
                Some results are temporarily unavailable. Showing available
                matches; try Search again shortly.
              </div>
            )}
            {data.online?.state === "not_configured" && (
              <div className="callout" role="status">
                Connect an anime source in Settings to include new titles in
                search.
              </div>
            )}
            {data.online?.state === "owner_only" && (
              <div className="callout" role="status">
                Additional anime matches are available to this profile’s owner.
              </div>
            )}
            {data.online?.state === "invalid_query" && (
              <div className="callout" role="status">
                Use 2–160 characters and a title rather than a link to search
                all titles.
              </div>
            )}
            {data.online?.truncated && (
              <p className="muted" role="status">
                More matches may be available. Refine your search to narrow the
                results.
              </p>
            )}
            {data.providers?.length > 0 && (
              <p className="muted" role="status">
                {data.providers
                  .map(
                    (p: any) =>
                      `${label(p.provider)}: ${p.state === "ready" ? "available" : label(p.state)}`,
                  )
                  .join(" · ")}
              </p>
            )}
            <div className="section-head">
              <small>{data.total} titles</small>
              <div className="legend">
                <span className="dot" />
                Downloaded <span className="dot amber" />
                Watched
              </div>
            </div>
            {data.online?.state === "checking" && !data.items.length ? (
              <div className="empty-state" role="status">
                <h2>Finding anime…</h2>
                <p>Checking English, Japanese and Russian titles.</p>
              </div>
            ) : (
              <TitleGrid items={data.items} />
            )}
            <div className="pagination">
              <Button
                variant="outline"
                disabled={data.offset === 0}
                onClick={() =>
                  update(
                    "offset",
                    String(Math.max(0, data.offset - data.limit)),
                  )
                }
              >
                Previous
              </Button>
              <span>
                {data.total ? data.offset + 1 : 0}–
                {Math.min(data.offset + data.limit, data.total)} of {data.total}
              </span>
              <Button
                variant="outline"
                disabled={data.offset + data.limit >= data.total}
                onClick={() =>
                  update("offset", String(data.offset + data.limit))
                }
              >
                Next
              </Button>
            </div>
          </>
        )}
      </Load>
      {kind && kind !== "anime" && (
        <div className="callout space-top">
          Movie and TV acquisition is unconfigured. Existing local titles remain
          available to watch.
        </div>
      )}
    </>
  );
}

function Player({
  episode,
  version,
}: {
  episode: Episode;
  version: MediaVersion | undefined;
}) {
  const { notice } = useHousehold();
  const [session, setSession] = useState<any>(null),
    [preparation, setPreparation] = useState<any>(null),
    [subtitle, setSubtitle] = useState("off"),
    [takeover, setTakeover] = useState(false),
    [error, setError] = useState("");
  const video = useRef<HTMLVideoElement>(null),
    mounted = useRef(true),
    live = useRef<any>(null),
    saves = useRef(Promise.resolve()),
    lastPosition = useRef(episode.position_ms),
    lastSave = useRef(0);
  const start = async (takeOver = false) => {
    if (!version) return;
    try {
      if (live.current) {
        await api("/web/playback/" + live.current.id, "DELETE");
        live.current = null;
        setSession(null);
      }
      const next = await api("/web/playback", "POST", {
        transfer_id: version.transfer_id,
        take_over: takeOver,
        device_name: "Web browser",
      });
      if (!mounted.current) {
        await api("/web/playback/" + next.id, "DELETE");
        return;
      }
      live.current = next;
      setSession(next);
      setPreparation({ state: next.preparation, subtitles: [] });
      setSubtitle("off");
      setError("");
    } catch (e) {
      if (e instanceof ApiError && e.code === "playback_active")
        setTakeover(true);
      else setError((e as Error).message);
    }
  };
  const save = (state: string) => {
    const position = video.current
      ? Math.round(video.current.currentTime * 1000)
      : lastPosition.current;
    lastPosition.current = position;
    saves.current = saves.current.then(async () => {
      const active = live.current;
      if (!active) return;
      try {
        const updated = await api("/web/playback/" + active.id, "PATCH", {
          version: active.version,
          position_ms: position,
          state,
        });
        active.version = updated.version;
        if (state === "closed") live.current = null;
      } catch (e) {
        live.current = null;
        video.current?.pause();
        setError((e as Error).message);
      }
    });
  };
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      saves.current = saves.current.then(async () => {
        const active = live.current;
        if (!active) return;
        live.current = null;
        await api("/web/playback/" + active.id, "PATCH", {
          version: active.version,
          position_ms: lastPosition.current,
          state: "closed",
        }).catch(() => {});
      });
    };
  }, []);
  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await api("/web/playback/" + session.id + "/status");
        if (cancelled) return;
        setPreparation(result);
        if (["queued", "running"].includes(result.state))
          timer = setTimeout(poll, 2000);
      } catch (e) {
        if (!cancelled)
          setPreparation({
            state: "failed",
            error: (e as Error).message,
            subtitles: [],
          });
      }
    };
    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [session]);
  useEffect(() => {
    const tracks = video.current?.textTracks;
    if (tracks)
      for (let i = 0; i < tracks.length; i++)
        tracks[i].mode = String(i) === subtitle ? "showing" : "disabled";
  }, [subtitle]);
  useEffect(() => {
    const leaving = () => {
      const active = live.current;
      if (!active) return;
      void fetch("/api/v1/web/playback/" + active.id, {
        method: "PATCH",
        credentials: "same-origin",
        keepalive: true,
        headers: {
          "Content-Type": "application/json",
          "X-Media-Client": "web",
        },
        body: JSON.stringify({
          version: active.version,
          position_ms: video.current
            ? Math.round(video.current.currentTime * 1000)
            : lastPosition.current,
          state: "closed",
        }),
      });
    };
    window.addEventListener("pagehide", leaving);
    return () => window.removeEventListener("pagehide", leaving);
  }, []);
  return (
    <>
      <div className="video-stage">
        {session && preparation?.state !== "ready" ? (
          <div className="player-idle" role="status" aria-live="polite">
            <Play size={44} />
            <h3>
              {preparation?.state === "failed" ||
              preparation?.state === "cancelled"
                ? "Playback needs attention"
                : "Preparing your episode"}
            </h3>
            <p>
              {preparation?.error ??
                (preparation?.state === "running"
                  ? "Preparing the selected audio and subtitles. Your original download is preserved."
                  : "Waiting for the playback worker. This page will start the player when it’s ready.")}
            </p>
            {(preparation?.state === "failed" ||
              preparation?.state === "cancelled") && (
              <Action action={() => start()}>Retry playback</Action>
            )}
            <Action
              variant="outline"
              action={async () => {
                await api("/web/playback/" + session.id, "DELETE");
                live.current = null;
                setSession(null);
                setPreparation(null);
              }}
            >
              Close player
            </Action>
          </div>
        ) : session ? (
          <video
            ref={video}
            src={session.media_url}
            controls
            playsInline
            autoPlay
            preload="metadata"
            onLoadedMetadata={() => {
              if (video.current)
                video.current.currentTime =
                  session.position_ms >= session.duration_ms * 0.95
                    ? 0
                    : session.position_ms / 1000;
            }}
            onTimeUpdate={() => {
              lastPosition.current = Math.round(
                (video.current?.currentTime ?? 0) * 1000,
              );
              if (Date.now() - lastSave.current > 15000) {
                lastSave.current = Date.now();
                save(video.current?.paused ? "paused" : "playing");
              }
            }}
            onPause={() => save("paused")}
            onEnded={() => save("ended")}
            onError={() => {
              setError(
                "This browser could not decode this media version. Try another compatible version.",
              );
              notice("Playback failed; your download has been preserved.");
            }}
          >
            {preparation?.subtitles?.map((track: any) => (
              <track
                key={track.index}
                kind="subtitles"
                src={track.url}
                srcLang={track.language}
                label={`${track.label} (${track.language})`}
              />
            ))}
          </video>
        ) : (
          <div className="player-idle">
            <Play size={44} />
            <h3>
              {version?.playable
                ? "Ready when you are"
                : version
                  ? "Original format unavailable in this browser"
                  : "This episode isn’t downloaded yet"}
            </h3>
            <p>
              {version?.playable
                ? `${episode.position_ms > 0 ? "Resume" : "Play"} episode ${episode.number} in original quality.`
                : (version?.unavailable_reason ??
                  "Choose Download to review an available release.")}
            </p>
            {version?.playable && (
              <Action variant="default" action={() => start()}>
                <Play />
                {episode.position_ms > 0 ? "Resume episode" : "Play episode"}
              </Action>
            )}
          </div>
        )}
      </div>
      {session && preparation?.state === "ready" && (
        <div className="player-track-controls">
          <span>
            Audio: {version?.audio?.language ?? "Selected track"} ·{" "}
            {version?.audio?.group?.name ?? "Verified version"}
            {preparation.audio_copied === false ? " · AAC playback copy" : ""}
          </span>
          <label>
            Subtitles
            <select
              aria-label="Subtitles"
              value={subtitle}
              onChange={(e) => setSubtitle(e.target.value)}
            >
              <option value="off">Off</option>
              {preparation.subtitles.map((track: any, index: number) => (
                <option key={track.index} value={String(index)}>
                  {track.label} ({track.language})
                </option>
              ))}
            </select>
          </label>
          {!preparation.subtitles.length && (
            <small>No supported text subtitles in this file.</small>
          )}
          {preparation.unsupported_subtitles > 0 && (
            <small>
              {preparation.unsupported_subtitles} subtitle track(s) need a
              native player or exceed the track limit.
            </small>
          )}
        </div>
      )}
      {error && (
        <div className="callout bad" role="alert">
          {error}
        </div>
      )}
      {session && !session.saves_progress && (
        <small>
          Shared profile: playback is available; only its owner changes viewing
          history.
        </small>
      )}
      <Confirm
        open={takeover}
        setOpen={setTakeover}
        title="Continue here?"
        description="Another player is saving progress for this episode. Taking over closes that player session."
        action={() => start(true)}
        button="Take over playback"
      />
    </>
  );
}

export function TitlePage() {
  const { id } = useParams();
  const { profile, notice } = useHousehold();
  const navigate = useNavigate();
  const [search] = useSearchParams();
  const query = useQuery<TitleDetail>(
    `/web/profiles/${profile!.id}/titles/${id}`,
  );
  const [episodeId, setEpisodeId] = useState(search.get("episode") ?? ""),
    [transferId, setTransferId] = useState(""),
    [synopsis, setSynopsis] = useState<any>(null),
    [revealed, setRevealed] = useState(false),
    [extra, setExtra] = useState<Episode[]>([]),
    [nextOffset, setNextOffset] = useState<number | null>(null),
    [bulk, setBulk] = useState(""),
    [mark, setMark] = useState(false);
  useEffect(() => {
    setEpisodeId(search.get("episode") ?? "");
    setTransferId("");
    setSynopsis(null);
    setRevealed(false);
    setExtra([]);
    setNextOffset(null);
  }, [id, profile!.id, search]);
  const data = query.data,
    episodes = [...(data?.episodes ?? []), ...extra],
    episode =
      episodes.find((e) => e.id === episodeId) ??
      episodes.find(
        (e) => e.versions.some((v) => v.playable) && !e.completed,
      ) ??
      episodes[0],
    version =
      episode?.versions.find((v) => v.transfer_id === transferId) ??
      episode?.versions.find((v) => v.playable) ??
      episode?.versions[0];
  const parts = Array.from(
    new Map(
      episodes.map((e) => [
        e.part_id,
        { id: e.part_id, name: e.part_name, season: e.season },
      ]),
    ).values(),
  );
  const savePreference = async (change: Record<string, unknown>) => {
    await api(`/web/profiles/${profile!.id}/titles/${id}/preference`, "PUT", {
      ...data!.preference,
      ...change,
    });
    query.refresh();
  };
  return (
    <Load query={query}>
      {(title: TitleDetail) => (
        <>
          <div className="breadcrumbs">
            <Link
              to={
                title.kind === "movie"
                  ? "/movies"
                  : title.kind === "tv"
                    ? "/tv"
                    : "/anime"
              }
            >
              {title.kind === "tv" ? "TV shows" : label(title.kind)}
            </Link>
            <span>/</span>
            <span>{title.name}</span>
          </div>
          <section className="title-hero">
            <div className="detail-poster">
              <Poster title={title} />
            </div>
            <div className="title-copy">
              <span className="eyebrow">
                {label(title.kind)} · {label(title.format)}
              </span>
              <h1>{title.name}</h1>
              <p>
                {title.year ?? "Year unavailable"} · {episodes.length}
                {title.next_offset ? " +" : ""} known episodes · Original
                quality
              </p>
              <div className="row wrap">
                <Badge variant="outline">
                  {episodes.filter((e) => e.versions.length).length} episodes
                  downloaded
                </Badge>
                {title.watched && (
                  <Badge className="status-watched">Watched</Badge>
                )}
              </div>
              <div className="row wrap space-top">
                <Action
                  disabled={!title.owner}
                  variant={title.preference.saved ? "outline" : "default"}
                  action={() =>
                    savePreference({ saved: !title.preference.saved })
                  }
                >
                  <Bookmark />
                  {title.preference.saved
                    ? "Saved to watchlist"
                    : "Save to watchlist"}
                </Action>
                <Button
                  variant="outline"
                  disabled={!title.owner}
                  onClick={() => setMark(true)}
                >
                  <Check />
                  {title.watched ? "Mark unwatched" : "Mark watched"}
                </Button>
                <Button variant="outline" asChild>
                  <Link to={"/watchlist/" + id}>Monitoring</Link>
                </Button>
              </div>
              <div className="synopsis">
                <Button
                  variant="ghost"
                  onClick={async () => {
                    if (revealed) {
                      setRevealed(false);
                      return;
                    }
                    try {
                      setSynopsis(
                        await api(
                          `/catalogue/titles/${id}/synopsis?reveal=true`,
                        ),
                      );
                      setRevealed(true);
                    } catch (e) {
                      notice((e as Error).message);
                    }
                  }}
                >
                  {revealed
                    ? "Hide synopsis"
                    : "Reveal synopsis · spoilers hidden"}
                </Button>
                {revealed && (
                  <div>
                    <p className="preserve-text">
                      {synopsis?.text ??
                        "A reviewed English synopsis is not available yet."}
                    </p>
                    {synopsis?.attribution && (
                      <small>{synopsis.attribution}</small>
                    )}
                  </div>
                )}
              </div>
            </div>
          </section>
          <div className="player-layout">
            <section>
              <div className="section-head">
                <h2>
                  Watch{" "}
                  {episode ? "episode " + episode.number : "when it arrives"}
                </h2>
                {episode?.completed && (
                  <Badge className="status-watched">Watched</Badge>
                )}
              </div>
              {episode ? (
                <>
                  <div className="player-toolbar">
                    <select
                      aria-label="Season or part"
                      value={episode.part_id}
                      onChange={(e) => {
                        setEpisodeId(
                          episodes.find((ep) => ep.part_id === e.target.value)!
                            .id,
                        );
                        setTransferId("");
                      }}
                    >
                      {parts.map((part) => (
                        <option key={part.id} value={part.id}>
                          {part.name}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Episode"
                      value={episode.id}
                      onChange={(e) => {
                        setEpisodeId(e.target.value);
                        setTransferId("");
                      }}
                    >
                      {episodes
                        .filter((e) => e.part_id === episode.part_id)
                        .map((ep) => (
                          <option key={ep.id} value={ep.id}>
                            Episode {ep.number}
                            {ep.completed ? " · Watched" : ""}
                            {!ep.versions.length ? " · Not downloaded" : ""}
                          </option>
                        ))}
                    </select>
                    <Button
                      variant="ghost"
                      disabled={
                        episodes.indexOf(episode) === episodes.length - 1
                      }
                      onClick={() => {
                        setEpisodeId(
                          episodes[episodes.indexOf(episode) + 1].id,
                        );
                        setTransferId("");
                      }}
                    >
                      Next <SkipForward />
                    </Button>
                    <select
                      aria-label="Downloaded audio version"
                      value={version?.transfer_id ?? ""}
                      onChange={(e) => setTransferId(e.target.value)}
                    >
                      {!episode.versions.length && (
                        <option value="">No local DUB</option>
                      )}
                      {episode.versions.map((v, i) => (
                        <option key={v.transfer_id} value={v.transfer_id}>
                          {v.audio.language?.toUpperCase() ?? "Audio"} ·{" "}
                          {v.audio.group?.name ?? label(v.audio.kind)} ·{" "}
                          {v.resolution}p
                          {episode.versions.length > 1
                            ? " · Version " + (i + 1)
                            : ""}
                        </option>
                      ))}
                    </select>
                  </div>
                  <Player
                    key={episode.id + version?.transfer_id}
                    episode={episode}
                    version={version}
                  />
                  <div className="player-footer">
                    <small>
                      {version
                        ? `${String(version.container).toUpperCase()} · ${bytes(version.size_bytes)} · Original file`
                        : "Download this episode to watch locally."}
                    </small>
                    <Button disabled={!title.owner} variant="outline" asChild>
                      <Link to={"/downloads/review/" + episode.id}>
                        <Download />
                        Review download
                      </Link>
                    </Button>
                  </div>
                  {(nextOffset ?? title.next_offset) !== null &&
                    nextOffset !== -1 && (
                      <Action
                        action={async () => {
                          const page = await api<TitleDetail>(
                            `/web/profiles/${profile!.id}/titles/${id}?offset=${nextOffset ?? title.next_offset}`,
                          );
                          setExtra((current) => [...current, ...page.episodes]);
                          setNextOffset(page.next_offset ?? -1);
                        }}
                        disabled={nextOffset === -1}
                      >
                        Load more episodes into the selector
                      </Action>
                    )}
                </>
              ) : (
                <Empty title="Episodes haven’t been mapped yet">
                  An administrator can review the provider record before any
                  download is requested.
                </Empty>
              )}
            </section>
            <aside className="stack">
              <div className="panel">
                <span className="eyebrow">MAKE IT A SERIES</span>
                <h3>Download in order</h3>
                <p>
                  Start with the first unfinished episode. Each next episode
                  waits until the previous one is verified and imported.
                </p>
                <div className="stack tight space-top">
                  <Button
                    disabled={!title.owner || !episode}
                    onClick={() => setBulk("season")}
                    variant="outline"
                  >
                    Review this season
                  </Button>
                  <Button
                    disabled={!title.owner || !episode}
                    onClick={() => setBulk("title")}
                    variant="outline"
                  >
                    Review whole title
                  </Button>
                </div>
              </div>
              <div className="panel">
                <h3>Audio & quality</h3>
                <p>
                  Your profile’s DUB and quality preferences apply before a
                  release can be confirmed.
                </p>
                <Link className="text-link" to={"/settings/audio?title=" + id}>
                  Manage preferences <ArrowRight size={14} />
                </Link>
              </div>
            </aside>
          </div>
          <Confirm
            open={!!bulk}
            setOpen={() => setBulk("")}
            title="Build a download review"
            description="This prepares a fixed selection in episode order. You will review the actual releases before confirming downloads."
            button="Prepare review"
            action={async () => {
              const batch = await api(
                "/batches",
                "POST",
                {
                  profile_id: profile!.id,
                  title_id: id,
                  scope: bulk,
                  ...(bulk === "season" ? { season: episode?.season } : {}),
                  mode: "assisted",
                },
                crypto.randomUUID(),
              );
              navigate("/downloads/batches/" + batch.id);
            }}
          />
          <Confirm
            open={mark}
            setOpen={setMark}
            title={
              title.watched ? "Mark title unwatched?" : "Mark title watched?"
            }
            description="This changes viewing history only. Your downloaded files are preserved."
            action={() =>
              savePreference({
                watched: !title.watched,
                reset_completion: title.watched,
              })
            }
          />
        </>
      )}
    </Load>
  );
}

export function SourcePreview() {
  const { id } = useParams(),
    { profile, session } = useHousehold();
  const [preview, setPreview] = useState<any>(null),
    [error, setError] = useState<Error | null>(null);
  return (
    <>
      <Heading
        title="Source preview"
        description="Review the provider’s exact title and episode evidence before enrollment."
      />
      <div className="callout">
        Provider results are evidence. They do not create a catalogue match or
        approve a download.
      </div>
      <div className="space-top">
        <Action
          action={async () => {
            try {
              setPreview(
                await api(
                  `/acquisition/profiles/${profile!.id}/provider-preview`,
                  "POST",
                  { release_id: Number(id) },
                ),
              );
              setError(null);
            } catch (e) {
              setError(e as Error);
            }
          }}
        >
          Load AniLiberty release
        </Action>
      </div>
      {error && <Failure error={error} />}{" "}
      {preview && (
        <div className="panel space-top">
          <h2>
            {preview.preview?.observation?.titles?.[0]?.text ??
              "Provider release"}
          </h2>
          <Facts
            data={{
              release: id,
              year: preview.preview?.observation?.year,
              provider: "AniLiberty",
              status: "Review required",
            }}
          />
          <p>
            {preview.preview?.observation?.episodes?.length ?? 0} reported
            episodes · {preview.preview?.files?.length ?? 0} files in the
            selected release.
          </p>
          <p>
            Episode identities and audio evidence are checked during enrollment.
            Metadata availability does not mean this title is downloaded.
          </p>
          {session.user.role === "admin" && (
            <Button asChild className="space-top">
              <Link to={"/admin/providers/new?release=" + id}>
                Review enrollment
              </Link>
            </Button>
          )}
        </div>
      )}
    </>
  );
}
