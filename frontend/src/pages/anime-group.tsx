import { useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Download, MonitorPlay } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import {
  Action,
  Confirm,
  Empty,
  Facts,
  Heading,
  Load,
} from "@/components/common";
import { api, bytes, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";

export function AnimeGroup() {
  const { snapshot, group } = useParams();
  const { profile, session } = useHousehold();
  const prefix = `/web/profiles/${profile!.id}`;
  const path = `${prefix}/anime-groups/${snapshot}/${group}`;
  const details = useQuery(path);
  const [season, setSeason] = useState("");
  const selectedSeason = season || details.data?.seasons?.[0]?.id || "";
  const episodes = useQuery(
    selectedSeason ? `${path}/seasons/${selectedSeason}` : null,
  );
  const [number, setNumber] = useState(0);
  const selectedNumber = number || episodes.data?.episodes?.[0] || 0;
  const [provider, setProvider] = useState<any>(null);
  const [torrent, setTorrent] = useState("");
  const [files, setFiles] = useState<any>(null);
  const [fileIndex, setFileIndex] = useState(0);
  const [format, setFormat] = useState("series");
  const [titleId, setTitleId] = useState("");
  const [reason, setReason] = useState("");
  const [trusted, setTrusted] = useState(false);
  const [review, setReview] = useState<any>(null);
  const selectionRevision = useRef(0);
  const navigate = useNavigate();
  const currentSeason = details.data?.seasons?.find(
    (s: any) => s.id === selectedSeason,
  );
  const selection = {
    snapshot,
    group: Number(group),
    entry: provider?.entry,
    torrent_id: torrent,
  };
  function resetFiles() {
    selectionRevision.current += 1;
    setFiles(null);
    setReview(null);
    setTrusted(false);
    setReason("");
  }
  function reset() {
    resetFiles();
    setProvider(null);
    setTorrent("");
  }
  return (
    <>
      <div className="breadcrumbs">
        <Link to="/anime">Anime</Link>
        <span>/</span>Seasons & episodes
      </div>
      <Load query={details}>
        {(data) => (
          <>
            <Heading
              title={data.name}
              description="Choose a season and episode, then the provider you want to download from."
            />
            <div className="panel stack">
              <div className="browse-tools">
                <label>
                  Season{" "}
                  <select
                    aria-label="Season"
                    value={selectedSeason}
                    onChange={(e) => {
                      setSeason(e.target.value);
                      setNumber(0);
                      reset();
                    }}
                  >
                    {data.seasons.map((s: any) => (
                      <option key={s.id} value={s.id}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </label>
                <Button
                  variant="outline"
                  disabled={episodes.loading}
                  onClick={() => {
                    reset();
                    episodes.refresh();
                  }}
                >
                  Refresh availability
                </Button>
                <label>
                  Episode{" "}
                  <select
                    aria-label="Episode"
                    value={selectedNumber}
                    disabled={
                      episodes.loading || !episodes.data?.episodes?.length
                    }
                    onChange={(e) => {
                      setNumber(Number(e.target.value));
                      reset();
                    }}
                  >
                    {!episodes.data?.episodes?.length && (
                      <option value={0}>No verified episode listing yet</option>
                    )}
                    {episodes.data?.episodes?.map((n: number) => (
                      <option key={n} value={n}>
                        Episode {n}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {currentSeason?.local_titles?.map((t: any) => (
                <Button asChild variant="outline" key={t.id}>
                  <Link to={`/titles/${t.id}`}>
                    <MonitorPlay size={16} />
                    Open library player
                  </Link>
                </Button>
              ))}
              <Load query={episodes}>
                {(value) => (
                  <>
                    {value.truncated && (
                      <p className="muted" role="status">
                        This is a partial episode listing. Search a more
                        specific season or release to find additional episodes.
                      </p>
                    )}
                    <h2>
                      {selectedNumber
                        ? `Episode ${selectedNumber} · providers`
                        : "Provider availability"}
                    </h2>
                    <div className="stack">
                      {value.providers.map((p: any) => {
                        const episode = p.episodes.find(
                          (e: any) => e.number === selectedNumber,
                        );
                        return (
                          <article
                            className="panel"
                            key={`${p.provider}-${p.entry}`}
                          >
                            <div className="section-head">
                              <h3>{p.label}</h3>
                              <Badge variant="outline">
                                {p.state !== "ready"
                                  ? "Temporarily unavailable"
                                  : episode
                                    ? "Episode listed"
                                    : "No episode listed"}
                              </Badge>
                            </div>
                            <p className="muted">
                              {p.voice_attested
                                ? "Russian DUB · publisher attestation"
                                : "Voice evidence requires review"}
                            </p>
                            <Button
                              disabled={!episode || p.state !== "ready"}
                              onClick={() => {
                                reset();
                                setProvider({ ...p, episode });
                                setFormat(currentSeason?.format || "series");
                                setTitleId("");
                                setTorrent(
                                  p.provider === "animevost"
                                    ? episode.source_episode_id
                                    : episode.torrent_id ||
                                        p.torrent_id ||
                                        String(p.torrents?.[0]?.id || ""),
                                );
                              }}
                            >
                              <Download size={16} />
                              Choose {p.label}
                            </Button>
                          </article>
                        );
                      })}
                      {!value.providers.length && (
                        <Empty title="No provider listing in this search">
                          Use the library player above or search a more specific
                          title.
                        </Empty>
                      )}
                    </div>
                  </>
                )}
              </Load>
            </div>
          </>
        )}
      </Load>
      {provider && (
        <section className="panel stack space-top">
          <Heading title={`${provider.label} · Episode ${selectedNumber}`} />
          {provider.provider === "aniliberty" ? (
            <>
              <p>
                Use the existing AniLiberty source review to choose and enroll
                its exact torrent file.
              </p>
              <Button asChild>
                <Link to={`/admin/providers/new?release=${provider.source_id}`}>
                  Review AniLiberty source
                </Link>
              </Button>
            </>
          ) : session.user.role !== "admin" ? (
            <p>
              An administrator must review a new source before its first
              download.
            </p>
          ) : (
            <>
              {provider.torrents?.length > 0 && (
                <label>
                  Release
                  <select
                    aria-label="Torrent release"
                    value={torrent}
                    onChange={(e) => {
                      setTorrent(e.target.value);
                      resetFiles();
                    }}
                  >
                    {provider.torrents
                      .filter(
                        (t: any) =>
                          t.episode === selectedNumber ||
                          provider.episodes.some(
                            (e: any) =>
                              e.number === selectedNumber &&
                              String(e.torrent_id || provider.torrent_id) ===
                                String(t.id),
                          ),
                      )
                      .map((t: any) => (
                        <option key={t.id} value={String(t.id)}>
                          {t.label || t.quality || `Release ${t.id}`}
                        </option>
                      ))}
                  </select>
                </label>
              )}
              <Action
                action={async () => {
                  const revision = selectionRevision.current;
                  const value = await api(
                    `${prefix}/site-preview`,
                    "POST",
                    selection,
                  );
                  if (revision !== selectionRevision.current) return;
                  setFiles(value);
                  setFileIndex(
                    value.files.find(
                      (f: any) => f.episode_hint === selectedNumber,
                    )?.index ??
                      value.files[0]?.index ??
                      0,
                  );
                }}
              >
                Inspect episode files
              </Action>
              {files && (
                <>
                  {currentSeason?.local_titles?.length > 0 && (
                    <label>
                      Catalogue title
                      <select
                        aria-label="Catalogue title"
                        value={titleId}
                        onChange={(e) => setTitleId(e.target.value)}
                      >
                        <option value="">Create a separate title</option>
                        {currentSeason.local_titles.map((t: any) => (
                          <option key={t.id} value={t.id}>
                            Use existing: {t.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  <label>
                    Exact media file
                    <select
                      aria-label="Exact media file"
                      value={fileIndex}
                      onChange={(e) => setFileIndex(Number(e.target.value))}
                    >
                      {files.files.map((f: any) => (
                        <option key={f.index} value={f.index}>
                          {f.name} · {bytes(f.size_bytes)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Release type
                    <select
                      aria-label="Release type"
                      value={format}
                      onChange={(e) => setFormat(e.target.value)}
                    >
                      <option value="series">TV series</option>
                      <option value="movie">Movie</option>
                      <option value="ova">OVA</option>
                      <option value="ona">ONA</option>
                      <option value="special">Special</option>
                    </select>
                  </label>
                  <label>
                    Acquisition permission
                    <Input
                      aria-label="Acquisition permission"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      maxLength={500}
                      placeholder="Record why this source is permitted for your use"
                    />
                  </label>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={trusted}
                      onChange={(e) => setTrusted(e.target.checked)}
                    />
                    I reviewed this episode/file and trust the publisher’s
                    Russian DUB claim.
                  </label>
                  <p className="muted">
                    Integrity, video quality and audio binding are checked
                    before library import. Your saved DUB and quality policy
                    still applies.
                  </p>
                  <Action
                    disabled={
                      !trusted ||
                      reason.trim().length < 3 ||
                      !files.files.length
                    }
                    action={async () => {
                      const revision = selectionRevision.current;
                      const value = await api(`${prefix}/site-review`, "POST", {
                        ...selection,
                        file_index: fileIndex,
                        episode: selectedNumber,
                        source_episode_id:
                          provider.provider === "animevost"
                            ? provider.episode.source_episode_id
                            : provider.provider === "anistar" &&
                                provider.torrents.some(
                                  (t: any) =>
                                    String(t.id) === torrent &&
                                    t.episode === selectedNumber,
                                )
                              ? `torrent-${torrent}`
                              : `torrent-${torrent}-file-${fileIndex}`,
                        title_id: titleId || null,
                        format,
                        season: currentSeason?.season || 1,
                        cour: currentSeason?.cour ?? null,
                        permission_reason: reason,
                        trust_publisher_voice: true,
                      });
                      if (revision === selectionRevision.current)
                        setReview(value);
                    }}
                  >
                    Review source selection
                  </Action>
                </>
              )}
            </>
          )}
        </section>
      )}
      <Confirm
        open={Boolean(review)}
        setOpen={(open) => {
          if (!open) setReview(null);
        }}
        title="Save this exact source selection?"
        description="This confirms the title, episode/file mapping and publisher permission. You will review the download before it starts."
        button="Save and review download"
        action={async () => {
          const result = await api(`${prefix}/site-confirm`, "POST", {
            review_id: review.review_id,
          });
          navigate(
            `/downloads/review/${result.episode_id}?candidate=${result.candidate_id}`,
          );
        }}
      >
        {review && (
          <Facts
            data={{
              title: review.name,
              season: review.season,
              part: review.cour,
              type: review.format,
              episode: review.episode,
              provider: review.provider,
              file: review.file.name,
              size: bytes(review.file.size_bytes),
              permission: review.permission_reason,
            }}
          />
        )}
      </Confirm>
    </>
  );
}
