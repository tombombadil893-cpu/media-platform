import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { Database, HardDrive, Plus, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Progress } from "@/components/ui/progress";
import { Textarea } from "@/components/ui/textarea";
import { api, bytes, date, label, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";
import { GeminiSettings } from "@/components/gemini-settings";
import {
  Action,
  Confirm,
  Empty,
  Facts,
  Heading,
  Load,
  Status,
} from "@/components/common";

export function AdminPage() {
  const { page } = useParams();
  if (page === "accounts") return <Accounts />;
  if (page === "providers") return <Providers />;
  if (page === "metadata") return <MetadataPage />;
  if (page === "storage") return <StoragePage />;
  if (page === "schedules") return <SchedulePage />;
  if (page === "integrations") return <IntegrationsPage />;
  if (page === "backups") return <BackupsPage />;
  if (page === "system") return <SystemPage />;
  if (page === "audit") return <AuditPage />;
  return <Empty title="Administration page not found" />;
}

function Accounts() {
  const { session, notice } = useHousehold();
  const [offset, setOffset] = useState(0),
    [review, setReview] = useState<any>(null),
    [busy, setBusy] = useState(false);
  const query = useQuery("/users?limit=30&offset=" + offset);
  return (
    <>
      <Heading
        title="Household accounts"
        description="Private access for the people you share your home with."
      />
      <div className="main-aside wide-aside">
        <Load query={query}>
          {(data) => (
            <div>
              <div className="record-list">
                {data.map((user: any) => (
                  <div className="record-row" key={user.id}>
                    <span className="avatar">
                      {user.username.slice(0, 1).toUpperCase()}
                    </span>
                    <div>
                      <h3>{user.username}</h3>
                      <small>
                        {label(user.role)} · Created {date(user.created_at)}
                      </small>
                    </div>
                    <Status value={user.active ? "active" : "disabled"} />
                    <Button
                      variant="outline"
                      disabled={user.id === session.user.id}
                      onClick={() => setReview(user)}
                    >
                      {user.active ? "Disable" : "Enable"}
                    </Button>
                  </div>
                ))}
              </div>
              <div className="pagination">
                <Button
                  variant="outline"
                  disabled={!offset}
                  onClick={() => setOffset(Math.max(0, offset - 30))}
                >
                  Previous
                </Button>
                <Button
                  variant="outline"
                  disabled={data.length < 30}
                  onClick={() => setOffset(offset + 30)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </Load>
        <form
          className="panel stack"
          onSubmit={async (e) => {
            e.preventDefault();
            const element = e.currentTarget,
              form = new FormData(element);
            setBusy(true);
            try {
              await api("/users", "POST", {
                username: form.get("username"),
                password: form.get("password"),
                role: form.get("role"),
              });
              element.reset();
              query.refresh();
              notice("Household account created.");
            } catch (err) {
              notice((err as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <h2>Add an account</h2>
          <Label htmlFor="account-name">Username</Label>
          <Input
            id="account-name"
            name="username"
            autoComplete="off"
            pattern="[a-z0-9][a-z0-9_.-]{2,63}"
            required
          />
          <Label htmlFor="account-password">Initial password</Label>
          <Input
            id="account-password"
            name="password"
            type="password"
            autoComplete="new-password"
            minLength={12}
            maxLength={256}
            required
          />
          <Label htmlFor="account-role">Role</Label>
          <select id="account-role" name="role">
            <option value="member">Household member</option>
            <option value="admin">Administrator</option>
          </select>
          <Button disabled={busy} type="submit">
            <Plus />
            Create account
          </Button>
        </form>
      </div>
      <Confirm
        open={!!review}
        setOpen={() => setReview(null)}
        title={
          (review?.active ? "Disable " : "Enable ") +
          (review?.username ?? "account") +
          "?"
        }
        description="Disabling revokes login sessions and prevents new automatic work. Existing media is retained."
        action={async () => {
          await api("/users/" + review.id, "PATCH", { active: !review.active });
          query.refresh();
        }}
      />
    </>
  );
}

function Providers() {
  const query = useQuery("/tracking/feeds?limit=100"),
    capabilities = useQuery("/tracking/capabilities");
  const [review, setReview] = useState<any>(null);
  return (
    <>
      <Heading
        title="Providers"
        description="Separate source metadata, permissions and acquisition grants."
      >
        <Button asChild>
          <Link to="/admin/providers/new">
            <Plus />
            Review a source
          </Link>
        </Button>
      </Heading>
      <Load query={query}>
        {(data) =>
          data.length ? (
            <div className="stack">
              {data.map((feed: any) => (
                <article className="panel" key={feed.id}>
                  <div className="section-head">
                    <h2>{feed.provider}</h2>
                    <Status value={feed.enabled ? "active" : "disabled"} />
                  </div>
                  <Facts
                    data={{
                      adapter: feed.adapter,
                      last_checked: date(feed.last_checked_at),
                      last_success: date(feed.last_success_at),
                      permission: feed.permission_basis,
                      permission_expires: date(feed.permission_expires_at),
                      pending_mappings: feed.pending_mappings,
                      error: feed.error_code ?? undefined,
                    }}
                  />
                  <p>{feed.permission_reason}</p>
                  <div className="row wrap">
                    <Button variant="outline" onClick={() => setReview(feed)}>
                      {feed.enabled ? "Disable polling" : "Review activation"}
                    </Button>
                    <Button variant="outline" asChild>
                      <Link
                        to={"/admin/metadata/review?source=" + feed.record_id}
                      >
                        Review source identity
                      </Link>
                    </Button>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <Empty title="No configured feeds">
              Enroll a permitted source and review its identities before
              activation.
            </Empty>
          )
        }
      </Load>
      <div className="callout space-top">
        Movie and TV acquisition remains unconfigured. Enabling a feed does not
        grant automatic acquisition to a profile.
      </div>
      <SourcePermissions />
      <details className="panel space-top">
        <summary>Installed provider capabilities</summary>
        <Load query={capabilities}>{(data) => <Structured data={data} />}</Load>
      </details>
      <Confirm
        open={!!review}
        setOpen={() => setReview(null)}
        title={
          review?.enabled
            ? "Disable this source?"
            : "Enable this reviewed source?"
        }
        description="This changes provider polling. Downloads still require acquisition permission, identity mappings and an explicit profile grant or review."
        action={async () => {
          await api("/tracking/feeds/" + review.id + "/state", "POST", {
            version: review.version,
            enabled: !review.enabled,
          });
          query.refresh();
        }}
      />
    </>
  );
}

function SourcePermissions() {
  const query = useQuery("/planning/sources?limit=100");
  const [edit, setEdit] = useState<any>(null),
    [review, setReview] = useState(false);
  return (
    <section className="panel space-top stack">
      <h2>Acquisition permissions</h2>
      <p>
        Each provider needs a separately reviewed download permission. Sources
        requiring post-download seeding cannot be used.
      </p>
      <Load query={query}>
        {(data) =>
          data.map((source: any) => (
            <div className="section-head" key={source.provider}>
              <div>
                <strong>{source.provider}</strong>
                <p>
                  Direct downloads: {source.allow_http ? "Allowed" : "Blocked"}{" "}
                  · Torrents: {source.allow_torrent ? "Allowed" : "Blocked"}
                </p>
              </div>
              <Button variant="outline" onClick={() => setEdit({ ...source })}>
                Edit permission
              </Button>
            </div>
          ))
        }
      </Load>
      <Button
        variant="outline"
        onClick={() =>
          setEdit({
            provider: "",
            version: 0,
            reason: "",
            allow_http: false,
            allow_torrent: false,
            requires_seeding: false,
          })
        }
      >
        Review another provider
      </Button>
      {edit && (
        <div className="stack">
          <Label htmlFor="permission-provider">Exact provider identifier</Label>
          <Input
            id="permission-provider"
            value={edit.provider}
            disabled={edit.version > 0}
            onChange={(e) => setEdit({ ...edit, provider: e.target.value })}
          />
          {[
            ["allow_http", "Allow direct downloads"],
            ["allow_torrent", "Allow torrent downloads"],
            [
              "requires_seeding",
              "This source requires seeding after completion",
            ],
          ].map(([key, title]) => (
            <label className="row" key={key}>
              <Checkbox
                checked={edit[key]}
                onCheckedChange={(value) =>
                  setEdit({ ...edit, [key]: !!value })
                }
              />
              {title}
            </label>
          ))}
          <Label htmlFor="permission-reason">Permission basis and reason</Label>
          <Textarea
            id="permission-reason"
            value={edit.reason}
            onChange={(e) => setEdit({ ...edit, reason: e.target.value })}
            maxLength={1000}
          />
          <div className="row">
            <Button
              disabled={!edit.provider || edit.reason.trim().length < 5}
              onClick={() => setReview(true)}
            >
              Review permission change
            </Button>
            <Button variant="ghost" onClick={() => setEdit(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      <Confirm
        open={review}
        setOpen={setReview}
        title="Save this provider permission?"
        description="This affects future acquisition for every household profile. Existing identity, policy, origin and per-download checks still apply."
        action={async () => {
          const { provider, ...data } = edit;
          await api(
            "/planning/sources/" + encodeURIComponent(provider),
            "PUT",
            data,
          );
          setEdit(null);
          query.refresh();
        }}
      >
        {edit && <Facts data={edit} />}
      </Confirm>
    </section>
  );
}

function Structured({ data }: { data: any }) {
  if (Array.isArray(data))
    return (
      <div className="stack tight">
        {data.length ? (
          data.map((value, i) => (
            <div className="subtle panel" key={i}>
              <Structured data={value} />
            </div>
          ))
        ) : (
          <p>None configured.</p>
        )}
      </div>
    );
  if (data && typeof data === "object")
    return (
      <div className="structured">
        {Object.entries(data).map(([key, value]) => (
          <div key={key}>
            <strong>{label(key)}</strong>
            {value && typeof value === "object" ? (
              <Structured data={value} />
            ) : (
              <span>
                {typeof value === "boolean"
                  ? value
                    ? "Yes"
                    : "No"
                  : label(value)}
              </span>
            )}
          </div>
        ))}
      </div>
    );
  return <span>{label(data)}</span>;
}

function StoragePage() {
  const { notice } = useHousehold();
  const roots = useQuery("/operations/storage"),
    scans = useQuery("/operations/scans", 15000);
  const [selected, setSelected] = useState("");
  const scan = useQuery(
    selected ? "/operations/scans/" + selected : null,
    selected ? 15000 : 0,
  );
  return (
    <>
      <Heading
        title="Storage"
        description="Keep an eye on your library, without deleting or silently adopting files."
      >
        <Action
          action={async () => {
            const row = await api("/operations/scans", "POST");
            setSelected(row.id);
            scans.refresh();
            notice("Library scan queued.");
          }}
        >
          <RefreshCw />
          Scan library
        </Action>
      </Heading>
      <Load query={roots}>
        {(data) =>
          data.length ? (
            <div className="two-col">
              {data.map((root: any) => (
                <section className="panel" key={root.root_id}>
                  <HardDrive />
                  <h2>{label(root.kind)}</h2>
                  {root.error_code ? (
                    <div className="callout bad">{label(root.error_code)}</div>
                  ) : (
                    <>
                      <Progress
                        value={100 * (1 - root.free_bytes / root.total_bytes)}
                      />
                      <Facts
                        data={{
                          free: bytes(root.free_bytes),
                          capacity: bytes(root.total_bytes),
                          managed_library: bytes(root.managed_library_bytes),
                          reserved: bytes(root.reserved_bytes),
                        }}
                      />
                      {root.warning && (
                        <div className="callout">
                          Available capacity is below outstanding reservations
                          and the free-space margin.
                        </div>
                      )}
                    </>
                  )}
                </section>
              ))}
            </div>
          ) : (
            <Empty title="Storage is not enrolled">
              Use the server’s storage-init command with new empty private
              directories.
            </Empty>
          )
        }
      </Load>
      <h2 className="space-top">Scan history</h2>
      <Load query={scans}>
        {(data) =>
          data.length ? (
            <div className="record-list">
              {data.map((item: any) => (
                <button
                  className="record-row"
                  key={item.id}
                  onClick={() => setSelected(item.id)}
                >
                  <span>{date(item.created_at)}</span>
                  <Status value={item.state} />
                  <span>View findings →</span>
                </button>
              ))}
            </div>
          ) : (
            <p className="muted space-top">No library scans recorded.</p>
          )
        }
      </Load>
      {selected && (
        <div className="panel space-top">
          <h2>Scan findings</h2>
          <Load query={scan}>
            {(data) => (
              <Structured
                data={{
                  state: data.state,
                  summary: data.summary,
                  error: data.error_code,
                }}
              />
            )}
          </Load>
        </div>
      )}
    </>
  );
}

function SchedulePage() {
  const query = useQuery("/operations/downloads");
  return (
    <>
      <Heading
        title="Download schedule"
        description="The effective server policy, including time windows and bandwidth shares."
      />
      <Load query={query}>
        {(data) => (
          <div className="two-col">
            <div className="panel">
              <h2>
                {data.allowed
                  ? "Downloads may start now"
                  : "Downloads are waiting"}
              </h2>
              <Facts
                data={{
                  next_opening: data.next_open_at
                    ? date(data.next_open_at)
                    : "Paused",
                  timezone: data.configuration.timezone,
                  parallel_titles: data.configuration.max_concurrent,
                  download_share: data.download_share_bytes_per_second
                    ? bytes(data.download_share_bytes_per_second) + "/s"
                    : "Unlimited",
                  upload_share: data.upload_share_bytes_per_second
                    ? bytes(data.upload_share_bytes_per_second) + "/s"
                    : "Unlimited",
                }}
              />
              <h3>Configured windows</h3>
              <Structured data={data.configuration.windows} />
              <h3 className="space-top">Bandwidth windows</h3>
              <Structured data={data.configuration.bandwidth_windows} />
            </div>
            <div className="panel">
              <h2>Change the schedule</h2>
              <p>
                Scheduling is server configuration shared by the API and worker.
                Edit the download_operations section in the private server
                configuration, then restart both services.
              </p>
              <p>
                Empty windows permit downloads at any time. Each title’s batch
                still follows episode order.
              </p>
              <Link className="text-link" to="/help">
                Open server help →
              </Link>
            </div>
          </div>
        )}
      </Load>
    </>
  );
}

function IntegrationsPage() {
  const query = useQuery("/integrations"),
    bindings = useQuery("/integrations/telegram/bindings");
  const [revoke, setRevoke] = useState<any>(null);
  return (
    <>
      <Heading
        title="Optional connections"
        description="Connect them when you’re ready. The core app works on its own."
      />
      <Load query={query}>
        {(data) => (
          <div className="two-col">
            {["telegram", "gemini"].map((name) => (
              <article className="panel" key={name}>
                <h2>{name === "telegram" ? "Telegram" : "Gemini"}</h2>
                <Status value={data[name].enabled ? "enabled" : "disabled"} />
                <Structured data={data[name]} />
                <p>
                  {name === "gemini"
                    ? "Paste your Google AI Studio key below. Recommended connection settings are filled in."
                    : "Telegram credentials and endpoint settings belong in private server configuration."}
                </p>
              </article>
            ))}
          </div>
        )}
      </Load>
      <GeminiSettings onSaved={query.refresh} />
      <section className="panel space-top">
        <h2>Your Telegram links</h2>
        <Load query={bindings}>
          {(data) =>
            data.length ? (
              data.map((binding: any) => (
                <div className="record-row" key={binding.id}>
                  <span>Linked {date(binding.created_at)}</span>
                  <Status value={binding.active ? "active" : "revoked"} />
                  {binding.active && (
                    <Button
                      variant="outline"
                      onClick={() => setRevoke(binding)}
                    >
                      Unlink
                    </Button>
                  )}
                </div>
              ))
            ) : (
              <p>No linked Telegram accounts.</p>
            )
          }
        </Load>
      </section>
      <Confirm
        open={!!revoke}
        setOpen={() => setRevoke(null)}
        title="Unlink this Telegram account?"
        description="Future commands and notices through this link will stop."
        action={async () => {
          await api("/integrations/telegram/bindings/" + revoke.id, "DELETE");
          bindings.refresh();
        }}
      />
    </>
  );
}

function BackupsPage() {
  return (
    <>
      <Heading
        title="Backups & recovery"
        description="Protect your catalogue, profiles and viewing history."
      />
      <div className="two-col">
        <article className="panel stack">
          <Database />
          <h2>Private metadata backups</h2>
          <p>
            Backups contain accounts, preferences, reviewed catalogue data and
            history. Library media needs its own backup policy.
          </p>
          <div className="callout">
            Backup creation and restore remain local administrator operations.
            This page does not claim a backup succeeded without an operator
            receipt.
          </div>
          <h3>Create and verify on the server</h3>
          <code className="command">
            sudo /opt/media-platform/current/venv/bin/media-platform-backup
            create
          </code>
          <p>
            Verify the resulting bundle before copying it to a separately
            protected destination.
          </p>
        </article>
        <article className="panel stack">
          <h2>A careful restore</h2>
          <ol>
            <li>
              Use the matching application version and schema from the backup.
            </li>
            <li>Restore into a separate empty PostgreSQL database.</li>
            <li>Restore media separately and explicitly reattach storage.</li>
            <li>
              Sign in again and review sources, watches and integrations before
              activation.
            </li>
          </ol>
          <p>
            Restored browser sessions are revoked and playback sessions closed.
            Viewing history is retained. No restored download starts itself.
          </p>
          <Link className="text-link" to="/admin/system">
            Check current release →
          </Link>
        </article>
      </div>
    </>
  );
}

function SystemPage() {
  const ready = useQuery("/health/ready", 15000),
    workers = useQuery("/workers", 15000),
    jobs = useQuery("/jobs?limit=30", 15000);
  return (
    <>
      <Heading
        title="System status"
        description="Live readiness and worker activity for this installation."
      />
      <div className="two-col">
        <div className="panel">
          <h2>Application</h2>
          <Load query={ready}>{(data) => <Facts data={data} />}</Load>
          <p>Native Ubuntu service · no production Node server required.</p>
        </div>
        <div className="panel">
          <h2>Workers</h2>
          <Load query={workers}>
            {(data) =>
              data.length ? (
                <Structured data={data} />
              ) : (
                <Empty title="No worker heartbeat">
                  Check the native worker service on the server.
                </Empty>
              )
            }
          </Load>
        </div>
      </div>
      <h2 className="space-top">Recent jobs</h2>
      <Load query={jobs}>
        {(data) =>
          data.length ? (
            <div className="record-list">
              {data.map((job: any) => (
                <div className="record-row" key={job.id}>
                  <div>
                    <h3>{label(job.kind)}</h3>
                    <small>{date(job.created_at)}</small>
                    {job.error_code && <p>{label(job.error_code)}</p>}
                  </div>
                  <Status value={job.state} />
                </div>
              ))}
            </div>
          ) : (
            <p className="muted space-top">No jobs recorded.</p>
          )
        }
      </Load>
    </>
  );
}
function AuditPage() {
  const [offset, setOffset] = useState(0);
  const query = useQuery("/audit-events?limit=50&offset=" + offset);
  return (
    <>
      <Heading
        title="Activity log"
        description="Recorded account, configuration and review actions."
      />
      <Load query={query}>
        {(data) => (
          <>
            <div className="record-list">
              {data.length ? (
                data.map((event: any) => (
                  <article className="record-row" key={event.id}>
                    <div>
                      <h3>
                        {label(event.event ?? event.action ?? event.kind)}
                      </h3>
                      <small>{date(event.created_at)}</small>
                    </div>
                    <details>
                      <summary>Details</summary>
                      <Structured
                        data={
                          event.details ?? {
                            actor: event.actor_id,
                            subject: event.subject_id,
                          }
                        }
                      />
                    </details>
                  </article>
                ))
              ) : (
                <Empty title="No events in this page" />
              )}
            </div>
            <div className="pagination">
              <Button
                variant="outline"
                disabled={!offset}
                onClick={() => setOffset(Math.max(0, offset - 50))}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                disabled={data.length < 50}
                onClick={() => setOffset(offset + 50)}
              >
                Next
              </Button>
            </div>
          </>
        )}
      </Load>
    </>
  );
}

function MetadataLookup({
  imported,
}: {
  imported: (recordId: string) => void;
}) {
  const { profile } = useHousehold();
  const [text, setText] = useState(""),
    [result, setResult] = useState<any>(null),
    [preview, setPreview] = useState<any>(null),
    [review, setReview] = useState(false);
  const path = `/metadata/profiles/${profile!.id}`;
  return (
    <details className="panel space-bottom">
      <summary>Find TVmaze metadata</summary>
      <div className="stack space-top">
        <p>
          Optional credential-free series metadata. The server connection must
          be configured first; TMDB remains disabled.
        </p>
        <Label htmlFor="metadata-search">Series title</Label>
        <Input
          id="metadata-search"
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={120}
        />
        <Action
          disabled={text.trim().length < 2}
          action={async () => {
            setPreview(null);
            setResult(
              await api(path + "/search", "POST", { query: text.trim() }),
            );
          }}
        >
          Search metadata
        </Action>
        {result?.results.map((item: any) => (
          <div className="section-head" key={item.show_id}>
            <span>
              {item.name} · {item.year ?? "Year unknown"} · {item.type}
            </span>
            <Action
              variant="outline"
              action={async () =>
                setPreview(
                  await api(path + "/preview", "POST", {
                    show_id: item.show_id,
                  }),
                )
              }
            >
              Preview
            </Action>
          </div>
        ))}
        {result && !result.results.length && <p>No matching series.</p>}
        {preview && (
          <div className="stack">
            <h3>
              {preview.document.observation.titles
                .map((item: any) => item.text)
                .join(" / ")}
            </h3>
            <Facts
              data={{
                year: preview.document.observation.year,
                episodes: preview.document.observation.episodes.length,
                truncated: preview.document.truncated,
                genres: preview.document.genres.join(", "),
              }}
            />
            <p>{preview.document.attribution}</p>
            <Button onClick={() => setReview(true)}>
              Review metadata import
            </Button>
          </div>
        )}
        <Confirm
          open={review}
          setOpen={setReview}
          title="Import these source observations?"
          description="This saves evidence for review. Canonical identity, episode mappings and English synopsis approval remain separate; no download starts."
          action={async () => {
            const saved = await api(path + "/import", "POST", {
              snapshot_id: preview.id,
              confirm: true,
            });
            imported(saved.record_id);
            setPreview(null);
          }}
        />
      </div>
    </details>
  );
}

export function MetadataPage() {
  const [params, setParams] = useSearchParams();
  const source = params.get("source") ?? "";
  const sources = useQuery("/catalogue/sources?limit=100"),
    observations = useQuery(
      source ? `/catalogue/sources/${source}/observations?limit=1` : null,
    ),
    resolution = useQuery(
      source ? `/catalogue/sources/${source}/resolution` : null,
    ),
    synopses = useQuery(
      source ? `/catalogue/sources/${source}/synopses?limit=100` : null,
    ),
    titles = useQuery("/catalogue/titles?limit=100");
  const [target, setTarget] = useState(""),
    [part, setPart] = useState(""),
    [reason, setReason] = useState(""),
    [review, setReview] = useState<any>(null),
    [sourceEpisode, setSourceEpisode] = useState(""),
    [targetEpisode, setTargetEpisode] = useState("");
  const parts = useQuery(target ? `/catalogue/titles/${target}/parts` : null),
    episodes = useQuery(
      part ? `/catalogue/parts/${part}/episodes?limit=100` : null,
    ),
    episodeResolution = useQuery(
      source && sourceEpisode
        ? `/catalogue/sources/${source}/episodes/${encodeURIComponent(sourceEpisode)}/resolution`
        : null,
    );
  useEffect(() => {
    setTarget("");
    setPart("");
    setSourceEpisode("");
    setTargetEpisode("");
    setReason("");
  }, [source]);
  const snapshot = observations.data?.[0];
  return (
    <>
      <Heading
        title="Metadata review"
        description="Confirm exact identities and review English text before it reaches title pages."
      />
      <MetadataLookup
        imported={(recordId) => {
          sources.refresh();
          setParams({ source: recordId });
        }}
      />
      <div className="field narrow">
        <Label htmlFor="source-record">Source record</Label>
        <select
          id="source-record"
          value={source}
          onChange={(e) => setParams({ source: e.target.value })}
        >
          <option value="">Select a source record</option>
          {sources.data?.map((record: any) => (
            <option key={record.id} value={record.id}>
              {record.provider} · {record.source_id} · revision{" "}
              {record.revision}
            </option>
          ))}
        </select>
      </div>
      {!source ? (
        <Empty title="Choose a source to review">
          Source observations are evidence, not automatic catalogue matches.
          TMDB remains disabled.
        </Empty>
      ) : (
        <>
          <Load query={observations}>
            {(data) =>
              data[0] && (
                <section className="panel space-top">
                  <h2>
                    {data[0].payload.titles.map((t: any) => t.text).join(" / ")}
                  </h2>
                  <Facts
                    data={{
                      kind: data[0].payload.kind,
                      year: data[0].payload.year,
                      episodes: data[0].payload.episodes.length,
                      revision: data[0].revision,
                      observed: date(data[0].observed_at),
                    }}
                  />
                </section>
              )
            }
          </Load>
          <div className="two-col space-top">
            <section className="panel stack">
              <h2>Title identity</h2>
              <Load query={resolution}>
                {(data) => (
                  <>
                    <Status value={data.status} />
                    <p>
                      {data.reason ??
                        "Review the source title, year and numbering before confirming a match."}
                    </p>
                  </>
                )}
              </Load>
              <Label htmlFor="target-title">Canonical title</Label>
              <select
                id="target-title"
                value={target}
                onChange={(e) => {
                  setTarget(e.target.value);
                  setPart("");
                }}
              >
                <option value="">Select exact title</option>
                {titles.data?.map((title: any) => (
                  <option key={title.id} value={title.id}>
                    {title.name} ({title.year ?? "year unknown"})
                  </option>
                ))}
              </select>
              <Label htmlFor="target-part">Season / part</Label>
              <select
                id="target-part"
                value={part}
                onChange={(e) => setPart(e.target.value)}
              >
                <option value="">Whole title</option>
                {parts.data?.map((item: any) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              <Label htmlFor="identity-reason">Review reason</Label>
              <Textarea
                id="identity-reason"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                minLength={10}
                maxLength={500}
              />
              <Button
                disabled={
                  !target || reason.trim().length < 10 || !resolution.data
                }
                onClick={() => setReview({ type: "mapping" })}
              >
                Review title mapping
              </Button>
              <CreateCatalogue refresh={titles.refresh} />
            </section>
            <section className="panel stack">
              <h2>Episode identity</h2>
              <p>
                Confirm each exact source episode against the correct part. File
                names alone do not establish identity.
              </p>
              <Label htmlFor="source-episode">Source episode</Label>
              <select
                id="source-episode"
                value={sourceEpisode}
                onChange={(e) => setSourceEpisode(e.target.value)}
              >
                <option value="">Choose source episode</option>
                {snapshot?.payload.episodes.map((ep: any) => (
                  <option
                    key={ep.source_episode_id}
                    value={ep.source_episode_id}
                  >
                    Episode {ep.number} · {ep.name ?? ep.kind}
                  </option>
                ))}
              </select>
              <Label htmlFor="canonical-episode">
                Canonical episode in selected part
              </Label>
              <select
                id="canonical-episode"
                value={targetEpisode}
                onChange={(e) => setTargetEpisode(e.target.value)}
              >
                <option value="">Choose exact episode</option>
                {episodes.data?.map((ep: any) => (
                  <option key={ep.id} value={ep.id}>
                    Episode {ep.number} · {ep.name ?? ""}
                  </option>
                ))}
              </select>
              {episodeResolution.data && (
                <Status value={episodeResolution.data.status} />
              )}
              <Button
                disabled={
                  !sourceEpisode ||
                  !targetEpisode ||
                  reason.trim().length < 10 ||
                  !episodeResolution.data
                }
                onClick={() => setReview({ type: "episode" })}
              >
                Review episode mapping
              </Button>
              <CreateEpisode
                title={target}
                part={part}
                refresh={() => {
                  parts.refresh();
                  episodes.refresh();
                }}
              />
            </section>
          </div>
          <section className="panel space-top">
            <h2>English synopsis review</h2>
            <Load query={synopses}>
              {(data) =>
                data.length ? (
                  <div className="stack">
                    {data.map((item: any) => (
                      <article key={item.id} className="panel subtle">
                        <div className="section-head">
                          <strong>
                            {item.language} · {item.attribution}
                          </strong>
                          <Status value={item.review} />
                        </div>
                        <p className="preserve-text">{item.text}</p>
                        <div className="row space-top">
                          <Button
                            variant="outline"
                            disabled={!item.current}
                            onClick={() =>
                              setReview({
                                type: "synopsis",
                                item,
                                state: "verified_english",
                              })
                            }
                          >
                            Verify English & accuracy
                          </Button>
                          <Button
                            variant="outline"
                            disabled={!item.current}
                            onClick={() =>
                              setReview({
                                type: "synopsis",
                                item,
                                state: "rejected",
                              })
                            }
                          >
                            Reject
                          </Button>
                        </div>
                      </article>
                    ))}
                  </div>
                ) : (
                  <p>No synopsis candidates.</p>
                )
              }
            </Load>
          </section>
        </>
      )}
      <Confirm
        open={!!review}
        setOpen={() => setReview(null)}
        title="Confirm this metadata decision?"
        description="The app checks the current source revision and mapping version. This review does not approve acquisition."
        action={async () => {
          if (review.type === "mapping")
            await api(`/catalogue/sources/${source}/mapping`, "PUT", {
              state: "confirmed",
              title_id: target,
              part_id: part || null,
              version: resolution.data.mapping_version ?? 0,
              observation_revision: snapshot.revision,
              reason,
            });
          else if (review.type === "episode")
            await api(
              `/catalogue/sources/${source}/episodes/${encodeURIComponent(sourceEpisode)}/mapping`,
              "PUT",
              {
                episode_id: targetEpisode,
                version: episodeResolution.data.version ?? 0,
                mapping_version: resolution.data.mapping_version,
                observation_revision: snapshot.revision,
                reason,
              },
            );
          else
            await api(
              "/catalogue/synopses/" + review.item.id + "/review",
              "PUT",
              { version: review.item.version, review: review.state },
            );
          resolution.refresh();
          episodeResolution.refresh();
          synopses.refresh();
        }}
      />
    </>
  );
}

function CreateCatalogue({ refresh }: { refresh: () => void }) {
  const { notice } = useHousehold();
  return (
    <details>
      <summary>Create a missing canonical title</summary>
      <form
        className="stack space-top"
        onSubmit={async (e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          try {
            await api("/catalogue/titles", "POST", {
              name: form.get("name"),
              kind: form.get("kind"),
              format: form.get("format"),
              year: form.get("year") ? Number(form.get("year")) : null,
            });
            refresh();
            notice(
              "Canonical title created. Select it and review the source mapping.",
            );
          } catch (err) {
            notice((err as Error).message);
          }
        }}
      >
        <Input
          name="name"
          aria-label="Canonical title name"
          placeholder="Exact title"
          required
          maxLength={300}
        />
        <select name="kind" aria-label="Title kind">
          <option value="anime">Anime</option>
          <option value="movie">Movie</option>
          <option value="tv">TV</option>
        </select>
        <select name="format" aria-label="Title format">
          {["series", "movie", "ova", "ona", "special"].map((format) => (
            <option key={format} value={format}>
              {label(format)}
            </option>
          ))}
        </select>
        <Input
          name="year"
          type="number"
          min={1888}
          max={2200}
          aria-label="Release year"
          placeholder="Release year"
        />
        <Button type="submit" variant="outline">
          Create title
        </Button>
      </form>
    </details>
  );
}
function CreateEpisode({
  title,
  part,
  refresh,
}: {
  title: string;
  part: string;
  refresh: () => void;
}) {
  const { notice } = useHousehold();
  return (
    <details>
      <summary>Create a missing part or episode</summary>
      <form
        className="stack space-top"
        onSubmit={async (e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          try {
            if (part)
              await api("/catalogue/parts/" + part + "/episodes", "POST", {
                number: Number(form.get("number")),
                name: form.get("name") || null,
              });
            else
              await api("/catalogue/titles/" + title + "/parts", "POST", {
                kind: "season",
                season: Number(form.get("number")),
                number: 1,
                name: form.get("name"),
              });
            refresh();
            notice(part ? "Episode created." : "Part created.");
          } catch (err) {
            notice((err as Error).message);
          }
        }}
      >
        <p>
          {part
            ? "Create an episode in the selected part."
            : "Create a season in the selected title."}
        </p>
        <Input
          name="number"
          type="number"
          min={1}
          max={100000}
          aria-label={part ? "Episode number" : "Season number"}
          required
        />
        <Input
          name="name"
          placeholder={part ? "Optional episode name" : "Season name"}
          aria-label="Name"
          required={!part}
          maxLength={300}
        />
        <Button type="submit" variant="outline" disabled={!title}>
          Create {part ? "episode" : "season"}
        </Button>
      </form>
    </details>
  );
}

export function ProviderSetup() {
  const { profile, notice } = useHousehold();
  const [params] = useSearchParams();
  const [release, setRelease] = useState(params.get("release") ?? ""),
    [preview, setPreview] = useState<any>(null),
    [torrent, setTorrent] = useState(""),
    [choices, setChoices] = useState<Record<string, string>>({}),
    [basis, setBasis] = useState("owned"),
    [reason, setReason] = useState(""),
    [trust, setTrust] = useState(false),
    [review, setReview] = useState<any>(null);
  const fetchPreview = async (torrentId?: number) => {
    if (!profile) {
      notice("Choose a profile first.");
      return;
    }
    const result = await api(
      `/acquisition/profiles/${profile.id}/provider-preview`,
      "POST",
      {
        release_id: Number(release),
        ...(torrentId ? { torrent_id: torrentId } : {}),
      },
    );
    setPreview(result);
    setChoices({});
  };
  const evidence = preview?.preview;
  return (
    <>
      <Heading
        title="Review an anime source"
        description="Choose exact episodes and files. Save a disabled feed, then activate it separately."
      />
      <div className="panel stack">
        <h2>1. Preview the release</h2>
        <div className="row">
          <Input
            aria-label="AniLiberty release number"
            type="number"
            min={1}
            value={release}
            onChange={(e) => setRelease(e.target.value)}
            placeholder="AniLiberty release number"
          />
          <Action disabled={!release} action={() => fetchPreview()}>
            Load release
          </Action>
        </div>
        {evidence && (
          <>
            <h3>
              {evidence.observation?.titles
                ?.map((item: any) => item.text)
                .join(" / ") ?? "Provider release"}
            </h3>
            <Facts
              data={{
                year: evidence.observation?.year,
                episodes: evidence.observation?.episodes?.length,
                release: evidence.release_id,
              }}
            />
            <Action
              action={async () => {
                const result = await api("/web/provider-observations", "POST", {
                  snapshot_id: preview.snapshot_id,
                  confirm: true,
                });
                notice(
                  "Source observations imported. Review title and episode mappings before saving a feed.",
                );
                setReview({ record_id: result.record_id, imported: true });
              }}
            >
              Import source evidence for review
            </Action>
            {review?.imported && (
              <Button asChild variant="outline">
                <Link to={"/admin/metadata/review?source=" + review.record_id}>
                  Review title and episode identities
                </Link>
              </Button>
            )}
            <h2>2. Select a torrent and exact files</h2>
            <div className="row">
              <select
                aria-label="Provider torrent"
                value={torrent}
                onChange={(e) => setTorrent(e.target.value)}
              >
                <option value="">Choose torrent version</option>
                {evidence.torrents?.map((item: any) => (
                  <option key={item.id} value={item.id}>
                    {item.id} · {item.quality} · {item.codec}
                  </option>
                ))}
              </select>
              <Action
                disabled={!torrent}
                action={() => fetchPreview(Number(torrent))}
              >
                Inspect files
              </Action>
            </div>
            {evidence.files?.map((file: any) => (
              <div className="file-choice" key={file.index}>
                <div>
                  <strong>{file.name}</strong>
                  <small>{bytes(file.size_bytes)}</small>
                </div>
                <select
                  aria-label={"Episode for " + file.name}
                  value={choices[file.index] ?? ""}
                  onChange={(e) =>
                    setChoices({ ...choices, [file.index]: e.target.value })
                  }
                >
                  <option value="">Do not select this file</option>
                  {evidence.observation.episodes.map((ep: any) => (
                    <option
                      key={ep.source_episode_id}
                      value={ep.source_episode_id}
                    >
                      Source episode {ep.number}
                    </option>
                  ))}
                </select>
              </div>
            ))}
            <h2>3. Permission review</h2>
            <Label htmlFor="permission-basis">Permission basis</Label>
            <select
              id="permission-basis"
              value={basis}
              onChange={(e) => setBasis(e.target.value)}
            >
              <option value="owned">Owned media</option>
              <option value="licensed">Licensed access</option>
              <option value="provider_permission">Provider permission</option>
            </select>
            <Label htmlFor="permission-reason">
              Reason and scope of permission
            </Label>
            <Textarea
              id="permission-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              minLength={10}
              maxLength={500}
            />
            <label className="row">
              <Checkbox
                checked={trust}
                onCheckedChange={(checked) => setTrust(checked === true)}
              />
              I reviewed and trust this provider’s release and voice evidence.
            </label>
            <Action
              disabled={
                !trust ||
                reason.trim().length < 10 ||
                !Object.values(choices).some(Boolean)
              }
              action={async () =>
                setReview(
                  await api("/web/provider-enrollment/review", "POST", {
                    profile_id: profile!.id,
                    snapshot_id: preview.snapshot_id,
                    choices: Object.entries(choices)
                      .filter(([, value]) => value)
                      .map(([file, episode]) => ({
                        file_index: Number(file),
                        source_episode_id: episode,
                      })),
                    permission_basis: basis,
                    permission_reason: reason,
                    trust_release_metadata: true,
                  }),
                )
              }
            >
              Prepare enrollment review
            </Action>
          </>
        )}
      </div>
      <Confirm
        open={!!review?.review_id}
        setOpen={() => setReview(null)}
        title="Save this source configuration?"
        description="Your reviewed selections are saved with polling disabled. Existing configured episode selections are retained. Permission review expires in 30 days. Acquisition remains a separate grant."
        button="Save disabled feed"
        action={async () => {
          await api("/web/provider-enrollment/confirm", "POST", {
            snapshot_id: review.review_id,
            confirm: true,
          });
          notice(
            "Source saved with polling disabled. Activate it from Providers after review.",
          );
        }}
      >
        {review?.items && <Structured data={review.items} />}
      </Confirm>
    </>
  );
}
