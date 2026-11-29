import { useEffect, useState, type FormEvent } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  ChevronRight,
  ArrowDown,
  ArrowUp,
  Bell,
  Check,
  Plus,
  Sparkles,
  Trash2,
} from "lucide-react";
import { personalSettings, adminSettings } from "@/lib/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Checkbox } from "@/components/ui/checkbox";
import { Progress } from "@/components/ui/progress";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Action,
  Confirm,
  Empty,
  Facts,
  Heading,
  Load,
  Status,
  TitleGrid,
} from "@/components/common";
import { api, date, label, useQuery } from "@/lib/api";
import { useHousehold } from "@/lib/context";

export function ProfilesPage() {
  const { profiles, profile, selectProfile, reloadProfiles, notice, session } =
    useHousehold();
  const [name, setName] = useState(""),
    [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  return (
    <>
      <Heading
        title="Who’s watching?"
        description="A separate watchlist, viewing history and DUB preferences for each profile."
      />
      <div className="profile-grid">
        {profiles.map((item) => (
          <button
            className={
              "profile-card " + (profile?.id === item.id ? "selected" : "")
            }
            key={item.id}
            onClick={() => {
              selectProfile(item.id);
              navigate("/");
            }}
          >
            <span className="avatar big">
              {item.name.slice(0, 1).toUpperCase()}
            </span>
            <h2>{item.name}</h2>
            <small>
              {item.owner_id === session.user.id
                ? "Your profile"
                : "Shared with you"}
            </small>
          </button>
        ))}
      </div>
      <form
        className="panel narrow space-top stack"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            const created = await api("/profiles", "POST", { name });
            reloadProfiles();
            selectProfile(created.id);
            setName("");
            notice("Profile created.");
          } catch (err) {
            notice((err as Error).message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <h2>Create a profile</h2>
        <Label htmlFor="new-profile">Profile name</Label>
        <Input
          id="new-profile"
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
          maxLength={80}
        />
        <Button disabled={busy} type="submit">
          <Plus />
          Create profile
        </Button>
      </form>
    </>
  );
}

export function SettingsPage() {
  const { session } = useHousehold();
  const health = useQuery<{ status: string }>("/health/ready", 30000);
  const groups = [
    {
      name: "People & sources",
      paths: ["/admin/accounts", "/admin/providers", "/admin/metadata"],
    },
    {
      name: "Storage & downloads",
      paths: ["/admin/storage", "/admin/schedules", "/admin/integrations"],
    },
    {
      name: "Maintenance",
      paths: ["/admin/backups", "/admin/system", "/admin/audit"],
    },
  ];
  return (
    <div className="settings-overview">
      <div className="section-head">
        <h1>Settings</h1>
        <span
          className={
            "server-indicator " +
            (health.data?.status === "ready" ? "ready" : "")
          }
        >
          <span />
          {health.loading
            ? "Checking server…"
            : health.data?.status === "ready"
              ? "Server ready"
              : "Server unavailable"}
        </span>
      </div>
      <p className="settings-intro">A few thoughtful defaults.</p>
      <p className="muted">
        Signed in as <strong>{session.user.username}</strong> (
        {session.user.role === "admin" ? "Administrator" : "Member"}) using the
        Default theme.
      </p>
      <section aria-labelledby="personal-heading" className="settings-section">
        <h2 id="personal-heading">Personal preferences</h2>
        <div className="settings-personal">
          {personalSettings.map(({ path, label, description, icon: Icon }) => (
            <Link className="settings-row" key={path} to={path}>
              <Icon size={20} aria-hidden="true" />
              <span>
                <strong>{label}</strong>
                <small>{description}</small>
              </span>
              <ChevronRight size={17} aria-hidden="true" />
            </Link>
          ))}
        </div>
      </section>
      {session.user.role === "admin" && (
        <section aria-labelledby="server-heading" className="settings-section">
          <h2 id="server-heading">Server administration</h2>
          <p className="muted">Household-wide controls grouped by area.</p>
          <div className="settings-admin">
            {groups.map((group) => (
              <div key={group.name}>
                <h3>{group.name}</h3>
                {adminSettings
                  .filter((item) => group.paths.includes(item.path))
                  .map(({ path, label }) => (
                    <Link key={path} to={path}>
                      {label}
                      <ChevronRight size={16} aria-hidden="true" />
                    </Link>
                  ))}
              </div>
            ))}
          </div>
        </section>
      )}
      <footer className="settings-footer">
        Mediahouse · Your collection, at home.
      </footer>
    </div>
  );
}

const languages = [
  ["ru", "Russian"],
  ["en", "English"],
  ["ja", "Japanese"],
  ["de", "German"],
  ["fr", "French"],
  ["es", "Spanish"],
  ["it", "Italian"],
  ["uk", "Ukrainian"],
];
export function ProfileSettings() {
  const { profile, session, reloadProfiles, notice } = useHousehold();
  const [values, setValues] = useState({
    name: "",
    anime_audio_language: "ru",
    audio_language: "en",
    subtitle_language: "en",
  });
  useEffect(() => {
    if (profile)
      setValues({
        name: profile.name,
        anime_audio_language: profile.anime_audio_language,
        audio_language: profile.audio_language,
        subtitle_language: profile.subtitle_language ?? "",
      });
  }, [profile]);
  const owner = profile?.owner_id === session.user.id;
  return (
    <>
      <Heading
        title="Profile & appearance"
        description="Your languages and familiar surroundings."
      />
      <div className="two-col">
        <form
          className="panel stack"
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              await api("/profiles/" + profile!.id, "PUT", {
                ...values,
                subtitle_language: values.subtitle_language || null,
                version: profile!.version,
              });
              reloadProfiles();
              notice("Profile preferences saved.");
            } catch (err) {
              notice((err as Error).message);
            }
          }}
        >
          <h2>Profile preferences</h2>
          <Label htmlFor="profile-name">Name</Label>
          <Input
            id="profile-name"
            value={values.name}
            onChange={(e) => setValues({ ...values, name: e.target.value })}
            required
            maxLength={80}
            disabled={!owner}
          />
          {[
            ["anime_audio_language", "Anime audio"],
            ["audio_language", "Movie & TV audio"],
            ["subtitle_language", "Subtitles"],
          ].map(([key, title]) => (
            <div className="field" key={key}>
              <Label htmlFor={key}>{title}</Label>
              <select
                id={key}
                value={values[key as keyof typeof values]}
                onChange={(e) =>
                  setValues({ ...values, [key]: e.target.value })
                }
                disabled={!owner}
              >
                {key === "subtitle_language" && (
                  <option value="">None preferred</option>
                )}
                {languages.map(([code, name]) => (
                  <option key={code} value={code}>
                    {name}
                  </option>
                ))}
              </select>
            </div>
          ))}
          <Button type="submit" disabled={!owner}>
            Save profile
          </Button>
          {!owner && (
            <p>Only this profile’s owner can change its preferences.</p>
          )}
        </form>
        <section className="panel">
          <h2>Appearance</h2>
          <p>A quiet charcoal background with warm amber accents.</p>
          <div className="theme-preview">
            <div className="theme-mini-sidebar" />
            <div>
              <span />
              <span />
              <div className="theme-mini-cards">
                <i />
                <i />
                <i />
              </div>
            </div>
          </div>
          <div className="section-head">
            <strong>Default</strong>
            <span className="row">
              <Check size={16} />
              Active
            </span>
          </div>
          <p>Additional themes can be designed later.</p>
        </section>
      </div>
      {owner && <ProfileMembers />}
    </>
  );
}

function ProfileMembers() {
  const { profile } = useHousehold();
  const query = useQuery(`/profiles/${profile!.id}/members`);
  const [username, setUsername] = useState("");
  const [review, setReview] = useState<any>(null);
  return (
    <section className="panel space-top stack">
      <h2>Profile access</h2>
      <p>
        Share this profile’s library, preferences and history with an existing
        household account. Only you can change its preferences and progress.
      </p>
      <Load query={query}>
        {(data) =>
          data.map((member: any) => (
            <div className="section-head" key={member.id}>
              <span>
                {member.username}{" "}
                {member.id === profile!.owner_id
                  ? "· Owner"
                  : !member.active
                    ? "· Disabled"
                    : ""}
              </span>
              {member.id !== profile!.owner_id && (
                <Button variant="outline" onClick={() => setReview({ member })}>
                  Remove access
                </Button>
              )}
            </div>
          ))
        }
      </Load>
      <Label htmlFor="share-username">Household username</Label>
      <Input
        id="share-username"
        value={username}
        onChange={(e) => setUsername(e.target.value)}
        maxLength={64}
      />
      <Button
        variant="outline"
        disabled={!username.trim()}
        onClick={() => setReview({ username: username.trim() })}
      >
        Review sharing
      </Button>
      <Confirm
        open={!!review}
        setOpen={() => setReview(null)}
        title={
          review?.member
            ? "Remove this member’s access?"
            : "Share this profile?"
        }
        description={
          review?.member
            ? `Remove ${review.member.username} from this profile. Their own profile is unchanged.`
            : `Give ${review?.username ?? "this account"} access to this profile’s library and viewing history.`
        }
        action={async () => {
          if (review.member)
            await api(
              `/profiles/${profile!.id}/members/${review.member.id}`,
              "DELETE",
            );
          else
            await api(`/profiles/${profile!.id}/members`, "POST", {
              username: review.username,
            });
          setUsername("");
          query.refresh();
        }}
      />
    </section>
  );
}

export function AudioSettings() {
  const { profile, session, notice } = useHousehold();
  const [params] = useSearchParams();
  const titleId = params.get("title");
  const [defaultScope, setScope] = useState("anime");
  const scope = titleId ? "title:" + titleId : defaultScope;
  const titleQuery = useQuery(
    titleId ? `/web/profiles/${profile!.id}/titles/${titleId}` : null,
  );
  const query = useQuery(`/planning/profiles/${profile!.id}/policies/${scope}`),
    groups = useQuery("/planning/dub-groups?limit=100");
  const [rules, setRules] = useState<any>(null),
    [review, setReview] = useState(false);
  useEffect(() => {
    if (query.data) setRules(structuredClone(query.data.effective.rules));
  }, [query.data]);
  const change = (key: string, value: any) =>
    setRules({ ...rules, [key]: value });
  const owner = profile!.owner_id === session.user.id;
  const reorder = (key: string, index: number, direction: number) => {
    const list = [...rules[key]];
    [list[index], list[index + direction]] = [
      list[index + direction],
      list[index],
    ];
    change(key, list);
  };
  return (
    <>
      <Heading
        title="Audio & quality"
        description="Choose the voice you want to hear, then the picture you want to see."
      />
      {titleId ? (
        <div className="callout">
          Preferences for{" "}
          <strong>{titleQuery.data?.name ?? "this title"}</strong>. Saving
          creates a title-specific override.{" "}
          <Link className="text-link" to="/settings/audio">
            Profile defaults
          </Link>
        </div>
      ) : (
        <Tabs value={scope} onValueChange={setScope}>
          <TabsList>
            <TabsTrigger value="anime">Anime</TabsTrigger>
            <TabsTrigger value="movie">Movies</TabsTrigger>
            <TabsTrigger value="tv">TV shows</TabsTrigger>
          </TabsList>
        </Tabs>
      )}
      <Load query={query}>
        {() =>
          rules && (
            <fieldset disabled={!owner} className="stack space-top">
              <div className="two-col">
                <section className="panel stack">
                  <h2>DUB preferences</h2>
                  <div className="field">
                    <Label htmlFor="audio-mode">Audio selection</Label>
                    <select
                      id="audio-mode"
                      value={rules.audio_mode}
                      onChange={(e) =>
                        setRules({
                          ...rules,
                          audio_mode: e.target.value,
                          preferred_group_id: null,
                          dub_tiers:
                            e.target.value === "custom_priority"
                              ? [
                                  {
                                    group_id: null,
                                    fallback: "any_voice",
                                    wait_seconds: 0,
                                  },
                                ]
                              : [],
                          automatic_upgrades: false,
                        })
                      }
                    >
                      {[
                        "any_voice",
                        "multi_voice",
                        "preferred_only",
                        "upgrade_later",
                        "custom_priority",
                        "original_audio",
                        "any_audio",
                      ].map((mode) => (
                        <option key={mode} value={mode}>
                          {label(mode)}
                        </option>
                      ))}
                    </select>
                  </div>
                  {["preferred_only", "upgrade_later"].includes(
                    rules.audio_mode,
                  ) && (
                    <div className="field">
                      <Label htmlFor="dub-group">Preferred DUB group</Label>
                      <select
                        id="dub-group"
                        value={rules.preferred_group_id ?? ""}
                        onChange={(e) =>
                          change("preferred_group_id", e.target.value || null)
                        }
                      >
                        <option value="">Choose a registered group</option>
                        {groups.data
                          ?.filter((g: any) => g.active)
                          .map((g: any) => (
                            <option key={g.id} value={g.id}>
                              {g.name}
                            </option>
                          ))}
                      </select>
                    </div>
                  )}
                  {rules.audio_mode === "custom_priority" && (
                    <div className="stack tight">
                      <p>
                        Ordered DUB tiers; waits start from locally observed
                        availability.
                      </p>
                      {rules.dub_tiers.map((tier: any, i: number) => (
                        <div className="tier-row" key={i}>
                          <select
                            aria-label={"DUB tier " + (i + 1)}
                            value={tier.group_id ?? tier.fallback ?? ""}
                            onChange={(e) => {
                              const tiers = [...rules.dub_tiers];
                              tiers[i] = {
                                ...tier,
                                ...(["any_voice", "multi_voice"].includes(
                                  e.target.value,
                                )
                                  ? { fallback: e.target.value, group_id: null }
                                  : {
                                      fallback: null,
                                      group_id: e.target.value,
                                    }),
                              };
                              change("dub_tiers", tiers);
                            }}
                          >
                            <option value="any_voice">
                              Any voice fallback
                            </option>
                            <option value="multi_voice">
                              Multi voice fallback
                            </option>
                            {groups.data
                              ?.filter((g: any) => g.active)
                              .map((g: any) => (
                                <option key={g.id} value={g.id}>
                                  {g.name}
                                </option>
                              ))}
                          </select>
                          <Input
                            aria-label={"Tier " + (i + 1) + " wait in hours"}
                            type="number"
                            min={0}
                            max={720}
                            value={tier.wait_seconds / 3600}
                            onChange={(e) => {
                              const tiers = [...rules.dub_tiers];
                              tiers[i] = {
                                ...tier,
                                wait_seconds: Number(e.target.value) * 3600,
                              };
                              change("dub_tiers", tiers);
                            }}
                          />
                          <span>hours</span>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label="Remove tier"
                            onClick={() =>
                              change(
                                "dub_tiers",
                                rules.dub_tiers.filter(
                                  (_: any, index: number) => i !== index,
                                ),
                              )
                            }
                          >
                            <Trash2 />
                          </Button>
                        </div>
                      ))}
                      <Button
                        variant="outline"
                        disabled={rules.dub_tiers.length >= 16}
                        onClick={() =>
                          change("dub_tiers", [
                            ...rules.dub_tiers,
                            {
                              group_id: groups.data?.[0]?.id ?? null,
                              fallback: groups.data?.[0] ? null : "any_voice",
                              wait_seconds:
                                rules.dub_tiers.at(-1)?.wait_seconds ?? 0,
                            },
                          ])
                        }
                      >
                        Add tier
                      </Button>
                    </div>
                  )}
                  <p>
                    Preferred-only never substitutes another voice. Subtitles do
                    not count as dubbed audio.
                  </p>
                  <div className="field">
                    <Label htmlFor="policy-language">
                      Audio language override
                    </Label>
                    <select
                      id="policy-language"
                      value={rules.audio_language ?? ""}
                      onChange={(e) =>
                        change("audio_language", e.target.value || null)
                      }
                    >
                      <option value="">Use profile language</option>
                      {languages.map(([code, name]) => (
                        <option key={code} value={code}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </div>
                </section>
                <section className="panel stack">
                  <h2>Picture & file size</h2>
                  {[
                    ["resolutions", [2160, 1080, 720]],
                    ["video_codecs", ["h264", "hevc", "av1"]],
                  ].map(([key, options]) => (
                    <div key={String(key)}>
                      <Label>{label(key)} · preferred first</Label>
                      <div className="row wrap space-top">
                        {(options as any[]).map((option) => (
                          <label key={option} className="row">
                            <Checkbox
                              checked={rules[String(key)].includes(option)}
                              onCheckedChange={(checked) =>
                                change(
                                  String(key),
                                  checked
                                    ? [...rules[String(key)], option]
                                    : rules[String(key)].filter(
                                        (v: any) => v !== option,
                                      ),
                                )
                              }
                            />
                            {option}
                          </label>
                        ))}
                      </div>
                      <div className="priority-list">
                        {rules[String(key)].map((option: any, i: number) => (
                          <div className="row" key={option}>
                            <span>
                              {i + 1}. {option}
                            </span>
                            <Button
                              size="icon"
                              variant="ghost"
                              aria-label={"Move " + option + " up"}
                              disabled={i === 0}
                              onClick={() => reorder(String(key), i, -1)}
                            >
                              <ArrowUp />
                            </Button>
                            <Button
                              size="icon"
                              variant="ghost"
                              aria-label={"Move " + option + " down"}
                              disabled={i === rules[String(key)].length - 1}
                              onClick={() => reorder(String(key), i, 1)}
                            >
                              <ArrowDown />
                            </Button>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                  <div className="field">
                    <Label htmlFor="hdr">HDR</Label>
                    <select
                      id="hdr"
                      value={rules.hdr}
                      onChange={(e) => change("hdr", e.target.value)}
                    >
                      <option value="sdr_only">SDR only</option>
                      <option value="allow">Allow HDR</option>
                      <option value="require">Require HDR</option>
                    </select>
                  </div>
                  <div className="field">
                    <Label htmlFor="file-size">Maximum file size (GB)</Label>
                    <Input
                      id="file-size"
                      type="number"
                      min={0.01}
                      max={1024}
                      step={0.01}
                      value={rules.max_size_bytes / 1073741824}
                      onChange={(e) =>
                        change(
                          "max_size_bytes",
                          Math.round(Number(e.target.value) * 1073741824),
                        )
                      }
                    />
                  </div>
                </section>
              </div>
              <section className="panel stack">
                <h2>Downloads & automation</h2>
                <div className="row wrap">
                  {["http", "torrent"].map((protocol) => (
                    <label className="row" key={protocol}>
                      <Checkbox
                        checked={rules.protocols.includes(protocol)}
                        onCheckedChange={(checked) =>
                          change(
                            "protocols",
                            checked
                              ? [...rules.protocols, protocol]
                              : rules.protocols.filter(
                                  (value: string) => value !== protocol,
                                ),
                          )
                        }
                      />
                      {protocol === "http" ? "Direct downloads" : "Torrents"}
                    </label>
                  ))}
                </div>
                {[
                  [
                    "allow_deferred_probe",
                    "Allow torrent media verification after acquisition",
                  ],
                  [
                    "automatic_enabled",
                    "Allow automatic downloads for explicitly monitored titles",
                  ],
                  ["automatic_upgrades", "Allow automatic DUB upgrades"],
                ].map(([key, title]) => (
                  <label key={key} className="toggle-row">
                    <span>{title}</span>
                    <Switch
                      checked={rules[key]}
                      onCheckedChange={(value) => change(key, value)}
                    />
                  </label>
                ))}
                <p>
                  Automatic downloads still require a separate grant on each
                  monitored title. Saving preferences does not create a watch.
                </p>
                <details>
                  <summary>More selection preferences</summary>
                  <div className="stack space-top">
                    <div className="field">
                      <Label htmlFor="priority">
                        Download priority (−100 to 100)
                      </Label>
                      <Input
                        id="priority"
                        type="number"
                        min={-100}
                        max={100}
                        value={rules.download_priority}
                        onChange={(e) =>
                          change("download_priority", Number(e.target.value))
                        }
                      />
                    </div>
                    <div className="field">
                      <Label htmlFor="subtitles">Subtitles</Label>
                      <select
                        id="subtitles"
                        value={rules.subtitle_requirement}
                        onChange={(e) =>
                          change("subtitle_requirement", e.target.value)
                        }
                      >
                        <option value="optional">Optional</option>
                        <option value="required">Required</option>
                      </select>
                    </div>
                    {[
                      "audio_codecs",
                      "allowed_providers",
                      "preferred_providers",
                    ].map((key) => (
                      <div className="field" key={key}>
                        <Label htmlFor={key}>
                          {label(key)} · comma separated, preferred first
                        </Label>
                        <Input
                          id={key}
                          defaultValue={rules[key].join(", ")}
                          onBlur={(e) =>
                            change(
                              key,
                              e.target.value
                                .split(",")
                                .map((value) => value.trim())
                                .filter(Boolean),
                            )
                          }
                        />
                      </div>
                    ))}
                  </div>
                </details>
                <Button onClick={() => setReview(true)} disabled={!owner}>
                  Review preference changes
                </Button>
              </section>
            </fieldset>
          )
        }
      </Load>
      <Confirm
        open={review}
        setOpen={setReview}
        title="Save these download preferences?"
        description="These rules apply to future selections and can invalidate plans that no longer match. Existing media is retained."
        action={async () => {
          await api(
            `/planning/profiles/${profile!.id}/policies/${scope}`,
            "PUT",
            { version: query.data.version, rules },
          );
          query.refresh();
          notice("Audio and quality preferences saved.");
        }}
      >
        {rules && (
          <Facts
            data={{
              scope,
              DUB: rules.audio_mode,
              resolutions: rules.resolutions.join(" → "),
              automatic_downloads: rules.automatic_enabled,
              automatic_upgrades: rules.automatic_upgrades,
            }}
          />
        )}
      </Confirm>
    </>
  );
}

export function AccountSettings() {
  const { session, notice } = useHousehold();
  const query = useQuery("/auth/sessions");
  const [revoke, setRevoke] = useState<any>(null),
    [busy, setBusy] = useState(false);
  return (
    <>
      <Heading
        title="Account & security"
        description={"Signed in as " + session.user.username}
      />
      <div className="two-col">
        <form
          className="panel stack"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            const form = new FormData(e.currentTarget);
            try {
              await api("/auth/password", "POST", {
                current_password: form.get("current"),
                new_password: form.get("new"),
              });
              window.dispatchEvent(new Event("media:unauthorized"));
            } catch (err) {
              notice((err as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <h2>Change password</h2>
          <p>
            Changing your password revokes all login sessions, including this
            one.
          </p>
          <Label htmlFor="current-password">Current password</Label>
          <Input
            id="current-password"
            name="current"
            type="password"
            autoComplete="current-password"
            required
          />
          <Label htmlFor="new-password">New password</Label>
          <Input
            id="new-password"
            name="new"
            type="password"
            autoComplete="new-password"
            minLength={12}
            maxLength={256}
            required
          />
          <Button type="submit" disabled={busy}>
            Change password & sign out
          </Button>
        </form>
        <section className="panel">
          <h2>Login sessions</h2>
          <Load query={query}>
            {(data) => (
              <div className="record-list">
                {data.map((item: any) => (
                  <div className="record-row" key={item.id}>
                    <div>
                      <strong>
                        {item.id === session.session_id
                          ? "This session"
                          : "Household session"}
                      </strong>
                      <p>{date(item.created_at)}</p>
                      <small>Expires {date(item.expires_at)}</small>
                    </div>
                    {item.revoked_at ? (
                      <Status value="revoked" />
                    ) : (
                      <Button variant="outline" onClick={() => setRevoke(item)}>
                        Revoke
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </Load>
        </section>
      </div>
      <Confirm
        open={!!revoke}
        setOpen={() => setRevoke(null)}
        title="Revoke this login?"
        description="The session will lose API and playback access."
        action={async () => {
          await api("/auth/sessions/" + revoke.id, "DELETE");
          if (revoke.id === session.session_id)
            window.dispatchEvent(new Event("media:unauthorized"));
          else query.refresh();
        }}
      />
    </>
  );
}

export function PersonalPage({ page }: { page: string }) {
  const { profile, notice, session } = useHousehold();
  const strategies = useQuery(
    page === "watchlist" && profile?.owner_id === session.user.id
      ? `/web/profiles/${profile.id}/anime-strategies`
      : null,
    10000,
  );
  const [offset, setOffset] = useState(0),
    [unread, setUnread] = useState(false),
    [stop, setStop] = useState<any>(null);
  useEffect(() => setOffset(0), [page, profile?.id]);
  const path =
    page === "devices"
      ? "/web/playback"
      : page === "watchlist"
        ? `/web/profiles/${profile!.id}/titles?status=saved&offset=${offset}`
        : page === "history"
          ? `/web/profiles/${profile!.id}/history?offset=${offset}`
          : page === "calendar"
            ? `/web/profiles/${profile!.id}/calendar?offset=${offset}`
            : page === "notifications"
              ? `/tracking/profiles/${profile!.id}/notifications?offset=${offset}&unread_only=${unread}`
              : `/tracking/profiles/${profile!.id}/watches?limit=100`;
  const query = useQuery(path, page === "devices" ? 15000 : 0);
  const title =
    page === "notification-settings"
      ? "Notification preferences"
      : page === "devices"
        ? "Devices & players"
        : page === "history"
          ? "Listory"
          : label(page);
  return (
    <>
      <Heading
        title={title.charAt(0).toUpperCase() + title.slice(1)}
        description={
          page === "watchlist"
            ? "Stories for another evening. Saving a title does not enable automatic downloads."
            : page === "history"
              ? "Your viewing history stays here even when media is no longer in the library."
              : page === "calendar"
                ? "Upcoming air dates from current reviewed metadata. Broadcast dates do not promise DUB availability."
                : page === "devices"
                  ? "Active browser players for your account."
                  : "Updates for this profile, without the noise."
        }
      />
      {page === "notifications" && (
        <label className="row">
          <Switch checked={unread} onCheckedChange={setUnread} />
          Unread only
        </label>
      )}
      <Load query={query}>
        {(data) => {
          if (page === "watchlist")
            return (
              <>
                {!!strategies.data?.items?.length && (
                  <section className="space-top">
                    <h2>Anime strategies</h2>
                    <div className="stack">
                      {strategies.data.items.map((item: any) => (
                        <Link
                          className="settings-row"
                          key={item.id}
                          to={`/anime/series/${item.id}`}
                        >
                          <span>
                            <strong>{item.name}</strong>
                            <small>
                              {item.enabled
                                ? item.mode === "watch"
                                  ? "Watching new releases"
                                  : item.mode === "from"
                                    ? `From episode ${item.start_episode}`
                                    : item.mode === "single"
                                      ? "Individual downloads"
                                      : "Full series"
                                : "Monitoring stopped"}{" "}
                              · {item.provider_label} · {item.completed}{" "}
                              downloaded
                            </small>
                          </span>
                          <ChevronRight size={17} />
                        </Link>
                      ))}
                    </div>
                  </section>
                )}
                <TitleGrid items={data.items} />
                <div className="pagination">
                  <Button
                    variant="outline"
                    disabled={!offset}
                    onClick={() => setOffset(Math.max(0, offset - 36))}
                  >
                    Previous
                  </Button>
                  <span>{data.total} saved titles</span>
                  <Button
                    variant="outline"
                    disabled={offset + 36 >= data.total}
                    onClick={() => setOffset(offset + 36)}
                  >
                    Next
                  </Button>
                </div>
              </>
            );
          if (page === "calendar")
            return (
              <>
                <div className="panel preserve-text">
                  {data.text
                    .split(/\n\n/)
                    .filter((line: string) => !line.startsWith("/calendar"))
                    .map((line: string, i: number) => (
                      <p key={i}>{line}</p>
                    ))}
                </div>
                <div className="pagination">
                  <Button
                    variant="outline"
                    disabled={!offset}
                    onClick={() => setOffset(Math.max(0, offset - 5))}
                  >
                    Earlier
                  </Button>
                  <Button
                    variant="outline"
                    disabled={!data.text.includes("/calendar ")}
                    onClick={() => setOffset(offset + 5)}
                  >
                    Later
                  </Button>
                </div>
              </>
            );
          if (page === "history")
            return data.items.length ? (
              <>
                <div className="record-list">
                  {data.items.map((item: any) => (
                    <Link
                      key={item.episode_id}
                      className="record-row"
                      to={`/titles/${item.title_id}?episode=${item.episode_id}`}
                    >
                      <div>
                        <h3>{item.title}</h3>
                        <p>
                          {item.part} · Episode {item.episode}
                        </p>
                        <Progress
                          value={(100 * item.position_ms) / item.duration_ms}
                        />
                      </div>
                      <div>
                        <Status
                          value={item.completed_at ? "watched" : "in_progress"}
                        />
                        <small>{date(item.updated_at)}</small>
                      </div>
                    </Link>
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
                    disabled={data.next_offset === null}
                    onClick={() => setOffset(data.next_offset)}
                  >
                    Next
                  </Button>
                </div>
              </>
            ) : (
              <Empty title="Your story starts here">
                Play a local episode to begin saving your viewing history.
              </Empty>
            );
          if (page === "devices")
            return data.length ? (
              <div className="record-list">
                {data.map((item: any) => (
                  <div className="record-row" key={item.id}>
                    <div>
                      <h3>{item.device_name}</h3>
                      <p>{item.title}</p>
                      <small>{date(item.updated_at)}</small>
                    </div>
                    <Status value={item.state} />
                    <Button variant="outline" onClick={() => setStop(item)}>
                      Stop player
                    </Button>
                  </div>
                ))}
              </div>
            ) : (
              <Empty title="No active players">
                A player appears here when you open a downloaded episode.
              </Empty>
            );
          if (page === "notification-settings")
            return (
              <>
                <div className="callout">
                  In-app notices follow each title’s monitoring preference.
                  Telegram delivery preferences belong to a linked Telegram
                  account.
                </div>
                <div className="record-list">
                  {data.length ? (
                    data.map((watch: any) => (
                      <Link
                        className="record-row"
                        key={watch.id}
                        to={"/watchlist/" + watch.title_id}
                      >
                        <span>Monitored title</span>
                        <Status
                          value={
                            watch.notifications
                              ? "notifications_on"
                              : "notifications_off"
                          }
                        />
                        <span>Manage →</span>
                      </Link>
                    ))
                  ) : (
                    <Empty title="No monitored titles">
                      Open a title’s monitoring page to choose which updates you
                      receive.
                    </Empty>
                  )}
                </div>
              </>
            );
          return (
            <>
              <div className="record-list space-top">
                {data.length ? (
                  data.map((item: any) => (
                    <article
                      className={
                        "record-row " + (!item.read_at ? "unread" : "")
                      }
                      key={item.id}
                    >
                      <Bell size={20} />
                      <div>
                        <h3>{label(item.kind)}</h3>
                        <p>
                          {item.details.title ??
                            item.details.message ??
                            item.details.reason ??
                            "Open the relevant title or download to inspect its current state."}
                        </p>
                        <small>{date(item.created_at)}</small>
                        {item.details.transfer_id && (
                          <Link
                            className="text-link"
                            to={
                              "/downloads/transfers/" + item.details.transfer_id
                            }
                          >
                            Open download
                          </Link>
                        )}
                      </div>
                      {!item.read_at && (
                        <Action
                          action={async () => {
                            await api(
                              "/tracking/notifications/" + item.id + "/read",
                              "POST",
                            );
                            query.refresh();
                            notice("Notification marked read.");
                          }}
                        >
                          Mark read
                        </Action>
                      )}
                    </article>
                  ))
                ) : (
                  <Empty title="You’re all caught up">
                    Download and monitoring updates will appear here.
                  </Empty>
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
          );
        }}
      </Load>
      <Confirm
        open={!!stop}
        setOpen={() => setStop(null)}
        title="Stop this player?"
        description="Its stream access will close. Downloaded media and saved history are preserved."
        action={async () => {
          await api("/web/playback/" + stop.id, "DELETE");
          query.refresh();
        }}
      />
    </>
  );
}

export function MonitorPage() {
  const { id } = useParams(),
    { profile } = useHousehold();
  const title = useQuery(`/acquisition/profiles/${profile!.id}/titles/${id}`),
    watches = useQuery(`/acquisition/profiles/${profile!.id}/watches`);
  const [feed, setFeed] = useState(""),
    [mode, setMode] = useState("existing_and_future"),
    [automatic, setAutomatic] = useState(false),
    [notifications, setNotifications] = useState(true),
    [review, setReview] = useState<any>(null);
  return (
    <>
      <Heading
        title="Title monitoring"
        description="Watch for releases without silently enabling downloads."
      />
      <Load query={title}>
        {(data) => (
          <div className="panel stack">
            <h2>{data.name}</h2>
            <p>
              Notifications, monitoring scope and automatic acquisition are
              separate choices.
            </p>
            <Load query={watches}>
              {(rows) => (
                <>
                  {rows
                    .filter((row: any) => row.title_id === id)
                    .map((row: any) => (
                      <div className="panel" key={row.id}>
                        <Facts
                          data={{
                            enabled: row.enabled,
                            scope: row.monitoring_mode,
                            automatic_downloads: row.automatic,
                            notifications: row.notifications,
                          }}
                        />
                        <Button
                          variant="outline"
                          onClick={() => setReview({ type: "toggle", row })}
                        >
                          {row.enabled
                            ? "Disable monitoring"
                            : "Enable monitoring"}
                        </Button>
                      </div>
                    ))}
                </>
              )}
            </Load>
            {data.feeds.length ? (
              <>
                <Label htmlFor="monitor-source">Reviewed source</Label>
                <select
                  id="monitor-source"
                  value={feed}
                  onChange={(e) => setFeed(e.target.value)}
                >
                  <option value="">Choose a source</option>
                  {data.feeds.map((source: any) => (
                    <option key={source.id} value={source.id}>
                      {source.provider} ·{" "}
                      {source.enabled ? "enabled" : "disabled"}
                    </option>
                  ))}
                </select>
                <Label htmlFor="monitor-mode">Monitor</Label>
                <select
                  id="monitor-mode"
                  value={mode}
                  onChange={(e) => setMode(e.target.value)}
                >
                  <option value="existing_and_future">
                    Existing & future episodes
                  </option>
                  <option value="existing_only">Existing episodes only</option>
                  <option value="future_only">Future episodes only</option>
                </select>
                <label className="toggle-row">
                  <span>Receive in-app notices</span>
                  <Switch
                    checked={notifications}
                    onCheckedChange={setNotifications}
                  />
                </label>
                <label className="toggle-row">
                  <span>Automatically acquire matching releases</span>
                  <Switch checked={automatic} onCheckedChange={setAutomatic} />
                </label>
                <p>
                  Automatic acquisition also needs profile policy opt-in, a
                  permitted source and a currently eligible release.
                </p>
                <Button
                  disabled={!feed}
                  onClick={() =>
                    setReview({
                      type: "save",
                      row: watches.data?.find((w: any) => w.feed_id === feed),
                    })
                  }
                >
                  Review monitoring changes
                </Button>
              </>
            ) : (
              <Empty title="No current reviewed source">
                Provider enrollment and confirmed title mapping are needed
                before monitoring.
              </Empty>
            )}
          </div>
        )}
      </Load>
      <Confirm
        open={!!review}
        setOpen={() => setReview(null)}
        title="Apply monitoring changes?"
        description={
          review?.type === "toggle"
            ? "Only the enabled state changes. Existing downloads and media are preserved."
            : `Monitor ${label(mode)}. Automatic acquisition: ${automatic ? "enabled" : "disabled"}. In-app notifications: ${notifications ? "on" : "off"}.`
        }
        action={async () => {
          if (review.type === "toggle")
            await api(
              `/acquisition/profiles/${profile!.id}/watches/${review.row.id}`,
              "PATCH",
              { version: review.row.version, enabled: !review.row.enabled },
            );
          else
            await api(`/acquisition/profiles/${profile!.id}/watches`, "PUT", {
              feed_id: feed,
              title_id: id,
              version: review.row?.version ?? 0,
              enabled: true,
              automatic,
              notifications,
              monitoring_mode: mode,
            });
          watches.refresh();
        }}
      />
    </>
  );
}

export function AssistantPage() {
  const { profile, notice } = useHousehold();
  const [message, setMessage] = useState(""),
    [turn, setTurn] = useState<any>(null),
    [busy, setBusy] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      setTurn(
        await api(
          `/assistant/profiles/${profile!.id}/proposals`,
          "POST",
          { message },
          crypto.randomUUID(),
        ),
      );
      setMessage("");
    } catch (err) {
      notice((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const action = turn?.proposal?.action,
    query = turn?.proposal?.query;
  const destination =
    action === "show_downloads"
      ? "/downloads"
      : action === "show_calendar" || action === "show_upcoming"
        ? "/calendar"
        : action === "show_watches" || action === "manage_watch"
          ? "/watchlist"
          : action === "manage_preferences"
            ? "/settings/audio"
            : action === "show_health"
              ? "/admin/system"
              : action === "show_storage" || action === "show_largest"
                ? "/admin/storage"
                : "/search" + (query ? "?q=" + encodeURIComponent(query) : "");
  return (
    <>
      <Heading
        title="A little help finding your next story"
        description="Optional assistance. Every download still goes through your review."
      />
      <div className="assistant-shell">
        <div className="empty">
          <Sparkles size={32} />
          <h2>What are you in the mood for?</h2>
          <p>
            Search, browse and download controls work without a model. Gemini
            remains unavailable until you configure it on your server.
          </p>
          <div className="row">
            <Button variant="outline" asChild>
              <Link to="/search">Search titles</Link>
            </Button>
            <Button variant="outline" asChild>
              <Link to="/downloads">Open downloads</Link>
            </Button>
          </div>
        </div>
        {turn && (
          <article className="panel">
            <Status value={turn.state} />
            <p className="preserve-text">
              {turn.answer ??
                turn.proposal?.summary ??
                turn.proposal?.query ??
                label(
                  turn.error_code ?? "Choose a title or episode to continue.",
                )}
            </p>
            {turn.state === "proposed" && (
              <Button variant="outline" asChild>
                <Link to={destination}>Review suggested next step</Link>
              </Button>
            )}
          </article>
        )}
        <form className="assistant-composer" onSubmit={submit}>
          <Input
            aria-label="Ask the assistant"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="Find a thoughtful science-fiction anime…"
            minLength={2}
            maxLength={1000}
            required
          />
          <Button type="submit" disabled={busy}>
            {busy ? "Thinking…" : "Ask"}
          </Button>
        </form>
        <small>
          No model is connected automatically. Requests use your configured
          connection only.
        </small>
      </div>
    </>
  );
}
