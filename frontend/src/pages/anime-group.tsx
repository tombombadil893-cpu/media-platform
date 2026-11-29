import { useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowDownToLine,
  ArrowRight,
  CalendarDays,
  Check,
  ChevronRight,
  Download,
  Eye,
  Film,
  LoaderCircle,
  Play,
  RefreshCw,
  Square,
  Star,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { Action, Confirm, Empty, Load } from "@/components/common";
import { api, date, label, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";

type Mode = "full" | "from" | "watch" | "single";
const strategies = [
  {
    mode: "full" as Mode,
    title: "Download Full Series",
    description: "All available episodes, then new releases automatically.",
    icon: Download,
  },
  {
    mode: "from" as Mode,
    title: "Download From Episode",
    description:
      "Start where you choose. Download that episode and everything after it.",
    icon: ArrowRight,
  },
  {
    mode: "watch" as Mode,
    title: "Watch",
    description:
      "Only new releases from now on. Leave the existing episodes untouched.",
    icon: Eye,
  },
];
const providers: Record<string, string> = {
  animevost: "Animevost",
  anidub: "AniDUB",
  anistar: "AniStar",
  aniliberty: "AniLiberty",
};
const issues: Record<string, string> = {
  saved_policy_blocks_download:
    "Your saved audio or quality preferences block this release. Review Audio & quality to continue.",
  episode_file_ambiguous:
    "This release contains ambiguous episode files. Choose another provider or review its files in Providers.",
  provider_unavailable:
    "The provider is temporarily unavailable. Monitoring will retry automatically.",
  provider_cooldown:
    "Waiting for the provider’s request limit. Monitoring will retry automatically.",
  source_permission_revoked:
    "This provider was disabled by an administrator. Review its status in Settings → Providers.",
  episode_cancelled:
    "A cancelled episode is holding the sequence. Skip it to continue with later episodes.",
  episode_paused: "An episode is paused. Resume it or skip it to continue.",
  restore_review_required:
    "Monitoring was stopped after recovery. Choose a strategy to review and restart it.",
};

export function AnimeGroup({
  sourceSnapshot,
  catalogue,
  providerPanel,
}: {
  sourceSnapshot?: string;
  catalogue?: any;
  providerPanel?: ReactNode;
} = {}) {
  const params = useParams();
  const snapshot = sourceSnapshot || params.snapshot;
  const group = sourceSnapshot ? "0" : params.group;
  const strategyId = params.strategyId;
  const { profile, session, notice } = useHousehold();
  const navigate = useNavigate();
  const prefix = `/web/profiles/${profile!.id}`;
  const groupPath = `${prefix}/anime-groups/${snapshot}/${group}`;
  const detailPath = strategyId
    ? `/web/anime-strategies/${strategyId}`
    : groupPath;
  const details = useQuery(detailPath, strategyId ? 5000 : 0);
  const saved = useQuery(
    !strategyId && profile?.owner_id === session.user.id
      ? `${prefix}/anime-strategies`
      : null,
    5000,
  );
  const data =
    details.data && catalogue
      ? {
          ...details.data,
          name: catalogue.name,
          poster_url: catalogue.poster_url || details.data.poster_url,
          metadata: {
            ...details.data.metadata,
            ...catalogue.metadata,
            synopsis:
              details.data.metadata?.synopsis || catalogue.metadata.synopsis,
          },
        }
      : details.data;
  const entries = data?.sources || data?.entries || [];
  const active = strategyId
    ? data
    : saved.data?.items?.find((item: any) =>
        item.sources.some((source: any) =>
          (catalogue?.entries || entries).some(
            (e: any) =>
              e.provider === source.provider &&
              e.source_id === source.source_id,
          ),
        ),
      );
  const seasons =
    data?.seasons ||
    (Array.from(
      new Map(
        entries.map((e: any) => [
          `${e.season || 1}:${e.cour || 1}`,
          {
            id: `${e.season || 1}:${e.cour || 1}`,
            season: e.season || 1,
            cour: e.cour,
            label: `Season ${e.season || 1}${e.cour ? ` · Part ${e.cour}` : ""}`,
          },
        ]),
      ).values(),
    ) as any[]);
  const [season, setSeason] = useState("");
  const selectedSeason = seasons.some((s: any) => s.id === season)
    ? season
    : seasons[0]?.id || "";
  const availability = useQuery(
    !strategyId && selectedSeason
      ? `${groupPath}/seasons/${selectedSeason}`
      : null,
  );
  const [provider, setProvider] = useState("");
  const providerNames = Array.from(
    new Set(
      entries
        .filter((e: any) => e.provider !== "local")
        .map((e: any) => e.provider),
    ),
  ) as string[];
  const selectedProvider = providerNames.includes(provider)
    ? provider
    : providerNames.includes(active?.provider)
      ? active.provider
      : providerNames[0] || "";
  const providerData = availability.data?.providers?.find(
    (p: any) => p.provider === selectedProvider,
  );
  const seasonValue = seasons.find((s: any) => s.id === selectedSeason);
  const rows = strategyId
    ? (data?.episodes || []).filter(
        (e: any) => `${e.season}:${e.cour || 1}` === selectedSeason,
      )
    : (availability.data?.episodes || []).map((number: number) => {
        const state = active?.episodes?.find(
          (e: any) =>
            e.number === number &&
            e.season === seasonValue?.season &&
            (e.cour || 1) === (seasonValue?.cour || 1),
        );
        const observed = providerData?.episodes?.find(
          (e: any) => e.number === number,
        );
        return {
          number,
          season: seasonValue?.season,
          cour: seasonValue?.cour,
          key: `${seasonValue?.season}:${seasonValue?.cour || 1}:${number}`,
          ...state,
          available: !!observed,
          name: observed?.name,
          air_at: observed?.air_at,
        };
      });
  const metadata = { ...data?.metadata, ...providerData?.metadata };
  const schedule = metadata.schedule || [];
  const [pick, setPick] = useState<{ mode: Mode; episode: number } | null>(
    null,
  );
  const [review, setReview] = useState<any>(null);
  const reviewRevision = useRef(0);
  const [cancel, setCancel] = useState<any>(null);
  const [reveal, setReveal] = useState(false);
  const synopsis = useQuery(
    reveal && metadata.title_id
      ? `/catalogue/titles/${metadata.title_id}/synopsis?reveal=true`
      : null,
  );
  const [artFailed, setArtFailed] = useState(false);
  const cover = !artFailed ? data?.poster_url : null;
  const currentLabel =
    active?.mode === "from"
      ? `Download from S${active.start_season} · E${active.start_episode}`
      : active?.mode === "single"
        ? "Individual episodes"
        : strategies.find((s) => s.mode === active?.mode)?.title;
  async function begin(mode: Mode, episode = rows[0]?.number || 1) {
    reviewRevision.current += 1;
    setPick({ mode, episode });
    setReview(null);
  }
  async function createReview() {
    const revision = reviewRevision.current;
    const response = await api(`${prefix}/anime-strategies/review`, "POST", {
      ...(snapshot ? { snapshot, group: Number(group) } : {}),
      ...(active ? { strategy_id: active.id, version: active.version } : {}),
      provider: selectedProvider,
      mode: pick!.mode,
      start_season: seasonValue?.season || 1,
      start_cour: seasonValue?.cour || 1,
      start_episode: pick!.episode,
    });
    if (revision === reviewRevision.current) setReview(response);
  }
  async function oneEpisode(row: any) {
    if (active) {
      await api(
        `/web/anime-strategies/${active.id}/request/${row.key}`,
        "POST",
        { version: active.version, enabled: true },
      );
      notice(`Episode ${row.number} added to the queue.`);
      if (!strategyId) navigate(`/anime/series/${active.id}`);
      else details.refresh();
    } else await begin("single", row.number);
  }
  return (
    <div className="anime-details">
      <nav className="breadcrumbs" aria-label="Breadcrumb">
        <Link to="/anime">Anime</Link>
        <ChevronRight size={13} />
        <span>{data?.name || "Details"}</span>
      </nav>
      <Load query={details}>
        {() => (
          <>
            <section className="anime-hero">
              {cover && (
                <div
                  className="anime-backdrop"
                  style={{ backgroundImage: `url("${cover}")` }}
                  aria-hidden="true"
                />
              )}
              <div className="anime-cover">
                {cover ? (
                  <img
                    src={cover}
                    alt={`${data.name} cover`}
                    onError={() => setArtFailed(true)}
                  />
                ) : (
                  <Film size={52} aria-hidden="true" />
                )}
              </div>
              <div className="anime-summary">
                <div className="eyebrow">
                  ANIME <span>·</span> {metadata.year || "Year unavailable"}{" "}
                  <span>·</span>{" "}
                  {metadata.airing_status
                    ? label(metadata.airing_status)
                    : "Airing status unavailable"}
                </div>
                <h1>{data.name}</h1>
                <p className="anime-aliases">
                  {metadata.aliases
                    ?.filter((name: string) => name !== data.name)
                    .join(" · ")}
                </p>
                <div className="anime-meta">
                  <span>
                    <Film size={15} />
                    {metadata.total_episodes
                      ? `${metadata.total_episodes} episodes`
                      : `${strategyId ? data.episodes.length : rows.length} episodes listed`}
                  </span>
                  <span>
                    <Star size={15} />
                    {metadata.rating ? `${metadata.rating} / 10` : "Not rated"}
                  </span>
                  <span>
                    <CalendarDays size={15} />
                    {metadata.next_episode_at
                      ? `Next: ${date(metadata.next_episode_at)}`
                      : "Next release not announced"}
                  </span>
                </div>
                {!!metadata.genres?.length && (
                  <div className="row wrap">
                    {metadata.genres.map((genre: string) => (
                      <Badge key={genre} variant="secondary">
                        {genre}
                      </Badge>
                    ))}
                  </div>
                )}
                <div className="anime-synopsis">
                  {metadata.synopsis?.status === "available" ? (
                    <>
                      <Button variant="link" onClick={() => setReveal(!reveal)}>
                        {reveal ? "Hide synopsis" : "Show synopsis"}
                      </Button>
                      {reveal && (
                        <>
                          <Load query={synopsis}>
                            {(value) => (
                              <>
                                <p>{value.text}</p>
                                <small className="muted">
                                  {value.attribution}
                                </small>
                              </>
                            )}
                          </Load>
                        </>
                      )}
                    </>
                  ) : (
                    <p className="muted">
                      A reviewed English synopsis is not available yet.
                    </p>
                  )}
                </div>
                {active?.completed > 0 && (
                  <Button asChild variant="outline">
                    <Link to={`/titles/${active.title_id}`}>
                      <Play size={16} />
                      Open player · {active.completed} downloaded
                    </Link>
                  </Button>
                )}
              </div>
            </section>
            <section
              className="anime-downloads"
              aria-labelledby="download-heading"
            >
              <div className="section-head">
                <div>
                  <h2 id="download-heading">Make it part of your library</h2>
                  <p className="muted">
                    Choose once. New episodes arrive automatically.
                  </p>
                </div>
                {!providerPanel && (
                  <label className="anime-provider">
                    Download from
                    <select
                      aria-label="Download provider"
                      value={selectedProvider}
                      onChange={(e) => setProvider(e.target.value)}
                      disabled={!!strategyId}
                    >
                      {providerNames.map((p) => (
                        <option key={p} value={p}>
                          {providers[p]}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
              {providerPanel}
              <div className="anime-actions">
                {strategies.map(({ mode, title, description, icon: Icon }) => (
                  <button
                    type="button"
                    className={
                      "anime-action " +
                      (active?.enabled && active.mode === mode
                        ? "selected"
                        : "")
                    }
                    key={mode}
                    disabled={
                      !selectedProvider ||
                      session.user.role !== "admin" ||
                      (!strategyId && availability.loading)
                    }
                    onClick={() => void begin(mode)}
                  >
                    <Icon size={22} />
                    <strong>{title}</strong>
                    <p>{description}</p>
                    <span>
                      {active?.enabled && active.mode === mode
                        ? "Change strategy"
                        : "Choose strategy"}
                      <ChevronRight size={15} />
                    </span>
                  </button>
                ))}
              </div>
              {session.user.role !== "admin" && (
                <p className="muted">
                  Ask an administrator to set up this anime’s download strategy.
                </p>
              )}
              {active && (
                <div className="anime-active" role="status">
                  <div className="row">
                    <span
                      className={"activity-dot " + (active.enabled ? "on" : "")}
                    />
                    <div>
                      <strong>
                        {active.error_code === "series_complete"
                          ? "Series complete"
                          : active.enabled
                            ? currentLabel
                            : "Automatic downloads stopped"}
                      </strong>
                      <p>
                        {active.provider_label} · {active.completed} downloaded
                        {active.last_checked_at
                          ? ` · Checked ${date(active.last_checked_at)}`
                          : " · Waiting for first check"}
                      </p>
                    </div>
                  </div>
                  <div className="row wrap">
                    {!strategyId && (
                      <Button asChild variant="outline">
                        <Link to={`/anime/series/${active.id}`}>
                          Open saved details
                        </Link>
                      </Button>
                    )}
                    {active.enabled && (
                      <Action
                        variant="outline"
                        action={async () => {
                          await api(
                            `/web/anime-strategies/${active.id}`,
                            "PATCH",
                            { version: active.version, enabled: false },
                          );
                          notice(
                            "Automatic downloads stopped. Existing downloads are preserved.",
                          );
                          details.refresh();
                          saved.refresh();
                        }}
                      >
                        <Square size={14} />
                        Stop monitoring
                      </Action>
                    )}
                  </div>
                </div>
              )}
              {active?.error_code &&
                active.error_code !== "series_complete" && (
                  <p className="callout" role="status">
                    {issues[active.error_code] ||
                      `Waiting: ${label(active.error_code)}.`}{" "}
                    <Link to="/settings/quality">Audio & quality</Link>
                  </p>
                )}
            </section>
            <section
              className="anime-episodes"
              aria-labelledby="episodes-heading"
            >
              <div className="section-head">
                <h2 id="episodes-heading">
                  Episodes{" "}
                  <span className="muted small">{rows.length} listed</span>
                </h2>
                <Button
                  variant="ghost"
                  onClick={() => {
                    availability.refresh();
                    details.refresh();
                    saved.refresh();
                  }}
                >
                  <RefreshCw size={15} />
                  Refresh
                </Button>
              </div>
              <div className="anime-seasons" role="group" aria-label="Season">
                {seasons.map((s: any) => (
                  <Button
                    key={s.id}
                    variant={s.id === selectedSeason ? "secondary" : "ghost"}
                    aria-pressed={s.id === selectedSeason}
                    onClick={() => setSeason(s.id)}
                  >
                    {s.label}
                  </Button>
                ))}
              </div>
              {!strategyId && availability.loading ? (
                <div className="anime-loading" role="status">
                  <LoaderCircle className="spin" />
                  Checking provider episodes…
                </div>
              ) : !strategyId && availability.error ? (
                <div className="callout" role="alert">
                  {availability.error.message}
                </div>
              ) : (
                <>
                  {availability.data?.truncated && (
                    <p className="muted">
                      The provider returned a partial episode list. Automatic
                      setup will ask for a more specific release.
                    </p>
                  )}
                  {!rows.length ? (
                    <Empty title="No episodes listed yet">
                      Watch this anime to monitor future releases, or try
                      another provider.
                    </Empty>
                  ) : (
                    <div className="episode-list">
                      <div className="episode-list-head">
                        <span>Episode</span>
                        <span>Release date</span>
                        <span>Status</span>
                        <span className="sr-only">Actions</span>
                      </div>
                      {rows.map((row: any) => {
                        const scheduled = schedule.find(
                          (e: any) =>
                            e.season === row.season && e.number === row.number,
                        );
                        const transfer = row.transfer;
                        const percent = transfer
                          ? Math.min(
                              100,
                              (100 * transfer.bytes_done) / transfer.size_bytes,
                            )
                          : 0;
                        const status =
                          transfer?.state ||
                          (row.skipped
                            ? "skipped"
                            : row.included && active?.enabled
                              ? "waiting"
                              : row.available === false
                                ? "not listed"
                                : "available");
                        const canCancel =
                          transfer &&
                          !["completed", "cancelled"].includes(transfer.state);
                        return (
                          <article className="episode-row" key={row.key}>
                            <div className="episode-name">
                              <span className="episode-number">
                                {String(row.number).padStart(2, "0")}
                              </span>
                              <div>
                                <strong>
                                  {row.name ||
                                    scheduled?.name ||
                                    `Episode ${row.number}`}
                                </strong>
                                <small>
                                  {providers[selectedProvider]}
                                  {row.available === false
                                    ? " · Not listed"
                                    : ""}
                                </small>
                              </div>
                            </div>
                            <time className="episode-date">
                              {row.air_at || scheduled?.air_at
                                ? date(row.air_at || scheduled.air_at)
                                : "Not announced"}
                            </time>
                            <div className="episode-status">
                              <span
                                className={
                                  status === "completed"
                                    ? "download-complete"
                                    : ""
                                }
                              >
                                {status === "completed" ? (
                                  <>
                                    <Check size={14} />
                                    Downloaded
                                  </>
                                ) : (
                                  label(status)
                                )}
                              </span>
                              {transfer &&
                                !["completed", "cancelled", "failed"].includes(
                                  status,
                                ) && (
                                  <>
                                    <Progress value={percent} />
                                    <small>{Math.round(percent)}%</small>
                                  </>
                                )}
                            </div>
                            <div className="episode-controls">
                              {transfer?.state === "completed" ? (
                                <Button variant="ghost" asChild>
                                  <Link
                                    to={`/titles/${active.title_id}`}
                                    aria-label={`Play episode ${row.number}`}
                                  >
                                    <Play size={16} />
                                  </Link>
                                </Button>
                              ) : transfer ? (
                                <>
                                  <Button variant="ghost" asChild>
                                    <Link to={`/downloads/${transfer.id}`}>
                                      Details
                                    </Link>
                                  </Button>
                                  {canCancel && (
                                    <Button
                                      variant="ghost"
                                      size="icon"
                                      aria-label={`Cancel episode ${row.number}`}
                                      onClick={() => setCancel(row)}
                                    >
                                      <Square size={14} />
                                    </Button>
                                  )}
                                  {["cancelled", "failed", "paused"].includes(
                                    transfer.state,
                                  ) &&
                                    !row.skipped && (
                                      <Action
                                        variant="ghost"
                                        action={async () => {
                                          await api(
                                            `/web/anime-strategies/${active.id}/skip/${row.key}`,
                                            "POST",
                                            {
                                              version: active.version,
                                              enabled: false,
                                            },
                                          );
                                          details.refresh();
                                          saved.refresh();
                                        }}
                                      >
                                        Skip
                                      </Action>
                                    )}
                                </>
                              ) : (
                                <Action
                                  variant="ghost"
                                  disabled={
                                    row.available === false ||
                                    session.user.role !== "admin"
                                  }
                                  action={() => oneEpisode(row)}
                                >
                                  <ArrowDownToLine size={16} />
                                  <span>Download</span>
                                </Action>
                              )}
                            </div>
                          </article>
                        );
                      })}
                    </div>
                  )}
                  {!!schedule.filter(
                    (e: any) =>
                      e.season === seasonValue?.season &&
                      !rows.some((r: any) => r.number === e.number),
                  ).length && (
                    <div className="anime-upcoming">
                      <h3>Upcoming episodes</h3>
                      {schedule
                        .filter(
                          (e: any) =>
                            e.season === seasonValue?.season &&
                            !rows.some((r: any) => r.number === e.number),
                        )
                        .map((e: any) => (
                          <p key={e.source_episode_id}>
                            Episode {e.number} ·{" "}
                            {e.name || "Title not announced"}
                            <span>{date(e.air_at)}</span>
                          </p>
                        ))}
                    </div>
                  )}
                </>
              )}
            </section>
          </>
        )}
      </Load>
      <Confirm
        open={!!pick}
        setOpen={(open) => {
          if (!open) {
            reviewRevision.current += 1;
            setPick(null);
            setReview(null);
          }
        }}
        title={
          pick?.mode === "single"
            ? `Download episode ${pick.episode}`
            : strategies.find((s) => s.mode === pick?.mode)?.title || "Download"
        }
        description={
          pick?.mode === "watch"
            ? "Start with the next new release. Episodes already listed by this provider will be excluded."
            : pick?.mode === "from"
              ? "Download the selected episode and all later episodes, including future releases."
              : pick?.mode === "single"
                ? "Add this episode using your saved audio and quality preferences."
                : "Download all available episodes across the listed seasons from this provider, then monitor for new releases."
        }
        button={review ? "Confirm strategy" : "Review selection"}
        action={async () => {
          if (!review) {
            await createReview();
            return false;
          }
          const result = await api(
            `${prefix}/anime-strategies/confirm`,
            "POST",
            { review_id: review.review_id },
          );
          notice(
            "Strategy saved. Downloads will follow your saved preferences.",
          );
          navigate(`/anime/series/${result.id}`);
          details.refresh();
        }}
      >
        <div className="stack">
          <p>
            <strong>{providers[selectedProvider]}</strong> · {data?.name}
          </p>
          {pick?.mode === "from" && !review && (
            <label>
              Start at episode
              <select
                aria-label="Starting episode"
                value={pick.episode}
                onChange={(e) =>
                  setPick({ ...pick, episode: Number(e.target.value) })
                }
              >
                {rows
                  .filter((r: any) => r.available !== false)
                  .map((r: any) => (
                    <option key={r.key} value={r.number}>
                      Season {r.season} · Episode {r.number}
                    </option>
                  ))}
              </select>
            </label>
          )}
          {review && (
            <div className="callout">
              <strong>
                {review.available} available episodes · {review.seasons}{" "}
                season(s)
              </strong>
              <p>{review.message}</p>
            </div>
          )}
          <small className="muted">
            Already downloaded episodes are reused. Your saved DUB and quality
            preferences apply. You can change or stop the strategy at any time.
          </small>
        </div>
      </Confirm>
      <Confirm
        open={!!cancel}
        setOpen={(open) => {
          if (!open) setCancel(null);
        }}
        title={`Cancel episode ${cancel?.number}?`}
        description="This stops the download and skips it in this strategy. Downloaded media is preserved, and later episodes can continue."
        button="Cancel episode"
        action={async () => {
          await api(
            `/web/anime-strategies/${active.id}/cancel/${cancel.key}`,
            "POST",
            {
              version: active.version,
              transfer_id: cancel.transfer.id,
              transfer_version: cancel.transfer.version,
            },
          );
          notice("Episode cancelled and skipped.");
          details.refresh();
          saved.refresh();
        }}
      />
    </div>
  );
}
