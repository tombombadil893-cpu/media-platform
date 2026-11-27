import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Download, Pause, Play, RefreshCw, SkipForward, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, bytes, date, label, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";
import {
  Action,
  Confirm,
  Empty,
  Facts,
  Heading,
  Load,
  Status,
} from "@/components/common";

export function SelectionFacts({ selection }: { selection: any }) {
  return selection ? (
    <Facts
      data={{
        source: selection.provider,
        protocol: selection.protocol,
        audio: selection.audio?.language,
        DUB: selection.audio?.kind,
        quality: selection.quality?.resolution,
        video: selection.quality?.video_codec,
        size: selection.quality?.size_bytes
          ? bytes(selection.quality.size_bytes)
          : "Verified after acquisition",
        status: selection.eligible ? "Eligible" : "Blocked",
        reason: selection.reasons?.map(label).join(", ") || undefined,
      }}
    />
  ) : (
    <p>No eligible release was selected.</p>
  );
}

export function DownloadsPage() {
  const { profile } = useHousehold();
  const [offset, setOffset] = useState(0),
    [filter, setFilter] = useState("all");
  const query = useQuery(
      `/web/profiles/${profile!.id}/downloads?offset=${offset}`,
      10000,
    ),
    batches = useQuery(`/batches/profiles/${profile!.id}?limit=20`, 15000);
  return (
    <>
      <Heading
        title="Downloads"
        description="A calm, ordered queue. Verified before it reaches your library."
      >
        <Button
          variant="outline"
          onClick={() => {
            query.refresh();
            batches.refresh();
          }}
        >
          <RefreshCw />
          Refresh
        </Button>
      </Heading>
      <div className="callout">
        Multi-episode requests download in order, starting with the first
        unfinished episode. A held episode keeps later episodes waiting.
      </div>
      <Tabs value={filter} onValueChange={setFilter} className="space-top">
        <TabsList>
          <TabsTrigger value="all">All downloads</TabsTrigger>
          <TabsTrigger value="active">Active</TabsTrigger>
          <TabsTrigger value="attention">Needs attention</TabsTrigger>
          <TabsTrigger value="completed">Completed</TabsTrigger>
        </TabsList>
      </Tabs>
      <Load query={query}>
        {(data) => {
          const items = data.items.filter(
            (item: any) =>
              filter === "all" ||
              (filter === "active"
                ? ["queued", "downloading", "verifying", "importing"].includes(
                    item.state,
                  )
                : filter === "attention"
                  ? ["paused", "failed", "cancelled"].includes(item.state)
                  : item.state === "completed"),
          );
          return (
            <>
              <div className="download-list space-top">
                {items.length ? (
                  items.map((item: any) => (
                    <Link
                      className="download-row"
                      key={item.id}
                      to={"/downloads/transfers/" + item.id}
                    >
                      <div className="download-symbol">
                        <Download />
                      </div>
                      <div className="download-main">
                        <h3>{item.title}</h3>
                        <p>
                          {item.part} · Episode {item.episode}
                        </p>
                        <Progress
                          value={
                            (100 * item.bytes_downloaded) / item.size_bytes
                          }
                        />
                        <small>
                          {item.waiting_for_label
                            ? "Waiting for " + item.waiting_for_label
                            : label(item.error_code ?? item.state)}
                        </small>
                      </div>
                      <div className="download-stats">
                        <Status value={item.state} />
                        <small>
                          {bytes(item.bytes_downloaded)} /{" "}
                          {bytes(item.size_bytes)}
                        </small>
                        <small>
                          {item.bytes_per_second
                            ? bytes(item.bytes_per_second) + "/s"
                            : "—"}
                        </small>
                      </div>
                    </Link>
                  ))
                ) : (
                  <Empty title="No downloads in this selection">
                    Open a title and review an episode or season to get started.
                  </Empty>
                )}
              </div>
              <div className="pagination">
                <Button
                  variant="outline"
                  disabled={!offset}
                  onClick={() => setOffset(Math.max(0, offset - 30))}
                >
                  Previous
                </Button>
                <small>
                  Page {offset / 30 + 1} · filters apply to this page
                </small>
                <Button
                  variant="outline"
                  disabled={data.next_offset === null}
                  onClick={() => setOffset(data.next_offset)}
                >
                  Next
                </Button>
              </div>
            </>
          );
        }}
      </Load>
      <h2 className="space-top">Batch requests</h2>
      <Load query={batches}>
        {(data) =>
          data.length ? (
            <div className="record-list">
              {data.map((batch: any) => (
                <Link
                  className="record-row"
                  key={batch.id}
                  to={"/downloads/batches/" + batch.id}
                >
                  <span>Batch · {date(batch.created_at)}</span>
                  <Status value={batch.state} />
                </Link>
              ))}
            </div>
          ) : (
            <p className="muted space-top">No batch requests yet.</p>
          )
        }
      </Load>
    </>
  );
}

export function DownloadReview() {
  const [searchParams] = useSearchParams();
  const selectedCandidate = searchParams.get("candidate");
  const { id } = useParams(),
    { profile } = useHousehold(),
    navigate = useNavigate();
  const prefix = `/acquisition/profiles/${profile!.id}`;
  const query = useQuery(`${prefix}/episodes/${id}/options`);
  const [plan, setPlan] = useState<any>(null),
    [challenge, setChallenge] = useState<any>(null),
    [confirm, setConfirm] = useState(false);
  async function choose(candidate: any) {
    const selected = await api(
      prefix + "/selections",
      "POST",
      { episode_id: id, candidate_id: candidate.candidate_id },
      crypto.randomUUID(),
    );
    if (selected.existing_transfer) {
      navigate("/downloads/transfers/" + selected.existing_transfer.id);
      return;
    }
    setPlan(selected.plan);
    setChallenge(null);
    setConfirm(false);
  }
  return (
    <>
      <Heading
        title="Review this episode"
        description="Choose one eligible release. Your DUB, quality and source permissions are checked again before the download starts."
      />
      <Load query={query}>
        {(data) => (
          <div className="review-layout">
            <div className="stack">
              {data.candidates?.length ? (
                data.candidates.filter((candidate: any) => !selectedCandidate || candidate.candidate_id === selectedCandidate).map((candidate: any) => (
                  <article className="panel" key={candidate.candidate_id}>
                    <div className="section-head">
                      <h2>
                        {candidate.provider} ·{" "}
                        {candidate.quality?.resolution ? `${candidate.quality.resolution}p` : "Quality checked before import"}
                      </h2>
                      <Status
                        value={candidate.eligible ? "ready" : "blocked"}
                      />
                    </div>
                    <SelectionFacts selection={candidate} />
                    {candidate.pending_checks?.length > 0 && (
                      <p className="muted">
                        Video quality, audio stream binding, integrity and decoding are
                        verified after acquisition.
                      </p>
                    )}
                    <Action
                      disabled={!candidate.eligible}
                      variant="default"
                      action={() => choose(candidate)}
                    >
                      Review this release
                    </Action>
                  </article>
                ))
              ) : (
                <Empty title="No current release options">
                  A configured provider, current episode mapping and permitted
                  source are required. Refresh after your administrator reviews
                  the source.
                </Empty>
              )}
            </div>
            <aside className="panel review-summary">
              <h2>Your selection</h2>
              {plan ? (
                <>
                  <Status value={plan.state} />
                  <SelectionFacts selection={plan.snapshot.selected} />
                  <p>
                    Review expires {date(plan.expires_at)}. Confirming queues
                    this exact release.
                  </p>
                  <Action
                    disabled={plan.state !== "proposed"}
                    variant="default"
                    action={async () => {
                      setChallenge(
                        await api(
                          prefix + `/plans/${plan.id}/challenge`,
                          "POST",
                          { version: plan.version },
                        ),
                      );
                      setConfirm(true);
                    }}
                  >
                    Continue to confirmation
                  </Action>
                </>
              ) : (
                <p>Select a release to see its final review here.</p>
              )}
            </aside>
          </div>
        )}
      </Load>
      <Confirm
        open={confirm}
        setOpen={setConfirm}
        title="Confirm this download?"
        description="The app will acquire the reviewed release, verify it and import it into your library. Completed torrent tasks are then removed while media is preserved."
        button="Confirm download"
        action={async () => {
          const transfer = await api(
            prefix + `/plans/${plan.id}/confirm`,
            "POST",
            { version: challenge.version, token: challenge.token },
          );
          navigate("/downloads/transfers/" + transfer.id);
        }}
      >
        {plan && <SelectionFacts selection={plan.snapshot.selected} />}
      </Confirm>
    </>
  );
}

export function TransferPage() {
  const { id } = useParams();
  const query = useQuery("/downloads/" + id, 5000),
    [control, setControl] = useState("");
  return (
    <>
      <div className="breadcrumbs">
        <Link to="/downloads">Downloads</Link>
        <span>/</span>Transfer
      </div>
      <Heading
        title="Download details"
        description="Progress and controls for this accepted download."
      />
      <Load query={query}>
        {(data) => (
          <>
            <div className="panel">
              <div className="section-head">
                <h2>{label(data.state)}</h2>
                <Status value={data.state} />
              </div>
              <Progress
                value={(100 * data.bytes_downloaded) / data.size_bytes}
              />
              <Facts
                data={{
                  downloaded: bytes(data.bytes_downloaded),
                  total: bytes(data.size_bytes),
                  speed: data.bytes_per_second
                    ? bytes(data.bytes_per_second) + "/s"
                    : "—",
                  protocol: data.protocol,
                  attempts: data.attempts,
                  created: date(data.created_at),
                  completed: data.completed_at
                    ? date(data.completed_at)
                    : undefined,
                }}
              />
              {data.waiting_for_label && (
                <div className="callout">
                  Waiting for {data.waiting_for_label} to finish verification
                  and import.
                </div>
              )}
              {data.error_code && (
                <div className="callout">
                  {label(data.error_code)}. Review the source, storage or
                  preceding episode before retrying.
                </div>
              )}
              <div className="row wrap space-top">
                {["queued", "downloading", "verifying", "importing"].includes(
                  data.state,
                ) && (
                  <Button variant="outline" onClick={() => setControl("pause")}>
                    <Pause />
                    Pause
                  </Button>
                )}
                {["paused", "failed"].includes(data.state) && (
                  <Button
                    variant="outline"
                    onClick={() => setControl("resume")}
                  >
                    <Play />
                    Resume
                  </Button>
                )}
                {!["completed", "cancelled"].includes(data.state) && (
                  <Button
                    variant="outline"
                    onClick={() => setControl("cancel")}
                  >
                    <X />
                    Cancel download
                  </Button>
                )}
                {["paused", "failed", "cancelled"].includes(data.state) && (
                  <Button
                    variant="outline"
                    onClick={() => setControl("discard_partial")}
                  >
                    Discard partial file
                  </Button>
                )}
                <Button variant="outline" asChild>
                  <Link to="/downloads">Back to downloads</Link>
                </Button>
              </div>
            </div>
            <Confirm
              open={!!control}
              setOpen={() => setControl("")}
              title={label(control) + " this download?"}
              description={
                control === "discard_partial"
                  ? "This removes only the retained partial download. Verified library media is preserved."
                  : control === "cancel"
                    ? "Cancelling is final for this transfer. Later episodes remain held until you explicitly skip this one."
                    : "The app rechecks current permissions and dependencies before resuming work."
              }
              action={async () => {
                await api("/downloads/" + id + "/actions", "POST", {
                  version: data.version,
                  action: control,
                });
                query.refresh();
              }}
            />
          </>
        )}
      </Load>
    </>
  );
}

export function BatchPage() {
  const { id } = useParams();
  const query = useQuery("/batches/" + id, 10000);
  const [challenge, setChallenge] = useState<any>(null),
    [confirm, setConfirm] = useState(false),
    [skip, setSkip] = useState<any>(null),
    [cancel, setCancel] = useState(false);
  return (
    <>
      <div className="breadcrumbs">
        <Link to="/downloads">Downloads</Link>
        <span>/</span>Batch review
      </div>
      <Heading
        title="One episode at a time"
        description="A fixed, reviewed selection. Earliest unfinished episode first."
      />
      <Load query={query}>
        {(data) => (
          <>
            <div className="panel">
              <div className="section-head">
                <h2>Batch request</h2>
                <Status value={data.state} />
              </div>
              <Facts
                data={{
                  order: data.sequence.mode,
                  episodes: data.sequence.total,
                  completed: data.sequence.completed,
                  skipped: data.sequence.skipped,
                  next: data.sequence.next_label ?? "Waiting for review",
                  suspended: data.sequence.suspended,
                }}
              />
              <div className="row wrap">
                {data.state === "proposed" && (
                  <Action
                    variant="default"
                    action={async () => {
                      setChallenge(
                        await api("/batches/" + id + "/challenge", "POST", {
                          version: data.version,
                        }),
                      );
                      setConfirm(true);
                    }}
                  >
                    Review confirmation
                  </Action>
                )}
                {data.state === "authorized" && (
                  <Action
                    action={async () => {
                      await api("/batches/" + id + "/execute", "POST", {
                        version: data.version,
                      });
                      query.refresh();
                    }}
                  >
                    Queue authorized batch
                  </Action>
                )}
                {!["cancelled", "executed"].includes(data.state) && (
                  <Button variant="outline" onClick={() => setCancel(true)}>
                    Cancel review
                  </Button>
                )}
                <Button variant="outline" asChild>
                  <Link to={"/titles/" + data.title_id}>Open title</Link>
                </Button>
              </div>
            </div>
            <div className="callout space-top">
              A failed, paused or cancelled episode holds later episodes.
              Skipping is an explicit decision and does not delete any media.
            </div>
            <div className="stack space-top">
              {data.items.map((item: any) => (
                <article className="panel" key={item.episode_id}>
                  <div className="section-head">
                    <h3>
                      {item.position}. {item.label ?? "Episode"}
                    </h3>
                    <Status
                      value={
                        item.skipped
                          ? "skipped"
                          : (item.transfer?.state ?? item.disposition)
                      }
                    />
                  </div>
                  {item.plan && (
                    <SelectionFacts selection={item.plan.snapshot.selected} />
                  )}
                  <div className="row wrap">
                    {item.transfer && (
                      <Button variant="outline" asChild>
                        <Link to={"/downloads/transfers/" + item.transfer.id}>
                          Download controls
                        </Link>
                      </Button>
                    )}
                    {!item.transfer && item.disposition === "blocked" && (
                      <Button variant="outline" asChild>
                        <Link to={"/downloads/review/" + item.episode_id}>
                          Review another release
                        </Link>
                      </Button>
                    )}
                    {data.state === "executed" &&
                      !item.skipped &&
                      item.transfer?.state !== "completed" && (
                        <Button variant="outline" onClick={() => setSkip(item)}>
                          <SkipForward />
                          Skip this episode
                        </Button>
                      )}
                  </div>
                </article>
              ))}
            </div>
            <Confirm
              open={confirm}
              setOpen={setConfirm}
              title="Confirm this batch?"
              description={`Queue the ${data.items.length} reviewed episodes in their saved order. Existing transfers are reused. Only one episode in this title’s sequence downloads at a time.`}
              button="Confirm sequential download"
              action={async () => {
                await api("/web/batches/" + id + "/confirm", "POST", {
                  version: challenge.version,
                  token: challenge.token,
                });
                query.refresh();
              }}
            />
            <Confirm
              open={!!skip}
              setOpen={() => setSkip(null)}
              title="Skip this episode?"
              description={
                (skip?.label ?? "This episode") +
                " will no longer hold later episodes in this batch. Stop an active transfer before skipping."
              }
              action={async () => {
                await api("/batches/" + id + "/skip", "POST", {
                  version: data.version,
                  episode_id: skip.episode_id,
                  confirm: true,
                });
                query.refresh();
              }}
            />
            <Confirm
              open={cancel}
              setOpen={setCancel}
              title="Cancel this batch review?"
              description="This does not cancel transfers shared with other requests."
              action={async () => {
                await api("/batches/" + id + "/cancel", "POST", {
                  version: data.version,
                });
                query.refresh();
              }}
            />
          </>
        )}
      </Load>
    </>
  );
}
