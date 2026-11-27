import { useEffect, useState, type FormEvent } from "react";
import {
  BrowserRouter,
  Link,
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  Bell,
  Bookmark,
  CalendarDays,
  Download,
  Film,
  History,
  Home,
  Menu,
  MonitorPlay,
  Search,
  Settings,
  Sparkles,
  Tv,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { TooltipProvider } from "@/components/ui/tooltip";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { HouseholdContext, type Session, useHousehold } from "@/lib/context";
import { api, type Profile, useQuery } from "@/lib/api";
import { Empty, Failure, Heading, Loading } from "@/components/common";
import { Browse, HomePage, TitlePage, SourcePreview } from "@/pages/catalogue";
import { AnimeGroup } from "@/pages/anime-group";
import {
  BatchPage,
  DownloadReview,
  DownloadsPage,
  TransferPage,
} from "@/pages/downloads";
import {
  PersonalPage,
  ProfilesPage,
  SettingsPage,
  ProfileSettings,
  AudioSettings,
  AccountSettings,
  AssistantPage,
  MonitorPage,
} from "@/pages/personal";
import { AdminPage, ProviderSetup, MetadataPage } from "@/pages/admin";

const navigation = [
  ["/", "Home", Home],
  ["/anime", "Anime", Film],
  ["/movies", "Movies", Film],
  ["/tv", "TV shows", Tv],
  ["/watchlist", "Watchlist", Bookmark],
  ["/downloads", "Downloads", Download],
  ["/calendar", "Calendar", CalendarDays],
  ["/history", "History", History],
  ["/assistant", "Assistant", Sparkles],
] as const;

function Login({ signedIn }: { signedIn: (session: Session) => void }) {
  const [error, setError] = useState<Error | null>(null),
    [busy, setBusy] = useState(false);
  const setup = useQuery("/web/setup");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      signedIn(
        await api("/web/login", "POST", {
          username: form.get("username"),
          password: form.get("password"),
        }),
      );
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="access-page">
      <div className="access-intro">
        <Link className="brand" to="/">
          <span className="brand-mark">
            <MonitorPlay size={20} />
          </span>
          Mediahouse
        </Link>
        <div>
          <span className="eyebrow">YOUR HOME. YOUR COLLECTION.</span>
          <h1>
            Something good
            <br />
            to come home to.
          </h1>
          <p>
            Anime, films and series.
            <br />
            Together in one private place.
          </p>
        </div>
        <small>Hosted on your server · Default theme</small>
      </div>
      <div className="access-form">
        <span className="eyebrow">WELCOME BACK</span>
        <h2>Make yourself at home</h2>
        <p>Sign in to your household media server.</p>
        {setup.data?.initialized === false && (
          <div className="callout">
            Create your first administrator on the server with{" "}
            <code>media-platform bootstrap-admin</code>, then sign in here.
          </div>
        )}
        <form onSubmit={submit} className="stack">
          <div className="field">
            <Label htmlFor="username">Username</Label>
            <Input
              id="username"
              name="username"
              autoComplete="username"
              required
              minLength={3}
              maxLength={64}
            />
          </div>
          <div className="field">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              maxLength={256}
            />
          </div>
          {error && <Failure error={error} />}
          <Button type="submit" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </Button>
        </form>
        <p className="muted small">
          Accounts are managed by your household administrator.
        </p>
      </div>
    </main>
  );
}

function Navigation({ close }: { close?: () => void }) {
  const { session } = useHousehold();
  return (
    <>
      <Link className="brand" to="/" onClick={close}>
        <span className="brand-mark">
          <MonitorPlay size={20} />
        </span>
        Mediahouse
      </Link>
      <div className="nav-label">Your collection</div>
      <nav aria-label="Main navigation">
        {navigation.map(([path, name, Icon]) => (
          <NavLink
            key={path}
            to={path}
            end={path === "/"}
            className={({ isActive }) =>
              "nav-link " + (isActive ? "active" : "")
            }
            onClick={close}
          >
            <Icon size={18} />
            {name}
          </NavLink>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <NavLink to="/settings" className="nav-link" onClick={close}>
          <Settings size={18} />
          Settings
        </NavLink>
        <Link to="/help" className="nav-link" onClick={close}>
          Help & playback
        </Link>
        <div className="server-mini">
          Private household server
          <br />
          <span>
            {session.user.role === "admin"
              ? "Administrator"
              : "Household member"}
          </span>
        </div>
      </div>
    </>
  );
}

function Shell({ logout }: { logout: () => Promise<void> }) {
  const { profile, session, profiles, selectProfile } = useHousehold();
  const [menu, setMenu] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
    document.title =
      "Mediahouse · " + (location.pathname.split("/")[1] || "Home");
  }, [location.pathname]);
  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <aside className="sidebar">
        <Navigation />
      </aside>
      <div className="shell">
        <header className="topbar">
          <Sheet open={menu} onOpenChange={setMenu}>
            <SheetTrigger asChild>
              <Button
                variant="ghost"
                className="mobile-nav"
                aria-label="Open navigation"
              >
                <Menu />
              </Button>
            </SheetTrigger>
            <SheetContent side="left" className="mobile-sheet">
              <SheetTitle className="sr-only">Navigation</SheetTitle>
              <Navigation close={() => setMenu(false)} />
            </SheetContent>
          </Sheet>
          <form
            className="global-search"
            onSubmit={(e) => {
              e.preventDefault();
              navigate(
                "/search?q=" +
                  encodeURIComponent(
                    String(new FormData(e.currentTarget).get("query") ?? ""),
                  ),
              );
            }}
          >
            <Search size={18} />
            <input
              name="query"
              aria-label="Search all titles"
              placeholder="Find something to watch…"
              maxLength={160}
            />
          </form>
          <div className="top-actions">
            <Link to="/notifications" aria-label="Notifications">
              <Bell size={19} />
            </Link>
            <select
              aria-label="Active profile"
              value={profile?.id ?? ""}
              onChange={(e) => selectProfile(e.target.value)}
            >
              {!profile && <option value="">Choose profile</option>}
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <Link
              to="/profiles"
              className="avatar"
              aria-label="Manage profiles"
            >
              {(profile?.name ?? session.user.username)
                .slice(0, 1)
                .toUpperCase()}
            </Link>
            <Button variant="ghost" size="sm" onClick={() => void logout()}>
              Sign out
            </Button>
          </div>
        </header>
        <main id="main" className="content" tabIndex={-1}>
          <Routes>
            <Route path="/profiles" element={<ProfilesPage />} />
            <Route path="/setup" element={<SetupPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/settings/account" element={<AccountSettings />} />
            <Route path="/devices" element={<PersonalPage page="devices" />} />
            <Route path="/help" element={<HelpPage />} />
            <Route
              path="/admin/:page"
              element={
                session.user.role === "admin" ? (
                  <AdminPage />
                ) : (
                  <Empty title="Administrator access required">
                    Your account can browse and manage its own profiles.
                  </Empty>
                )
              }
            />
            <Route
              path="/admin/providers/new"
              element={
                session.user.role === "admin" ? (
                  <ProviderSetup />
                ) : (
                  <Navigate to="/" />
                )
              }
            />
            <Route
              path="/admin/metadata/review"
              element={
                session.user.role === "admin" ? (
                  <MetadataPage />
                ) : (
                  <Navigate to="/" />
                )
              }
            />
            {profile ? (
              <>
                <Route path="/" element={<HomePage />} />
                <Route path="/anime" element={<Browse kind="anime" />} />
                <Route
                  path="/anime/groups/:snapshot/:group"
                  element={<AnimeGroup />}
                />
                <Route path="/movies" element={<Browse kind="movie" />} />
                <Route path="/tv" element={<Browse kind="tv" />} />
                <Route path="/search" element={<Browse />} />
                <Route path="/titles/:id" element={<TitlePage />} />
                <Route path="/sources/:id" element={<SourcePreview />} />
                <Route path="/downloads" element={<DownloadsPage />} />
                <Route
                  path="/downloads/review/:id"
                  element={<DownloadReview />}
                />
                <Route
                  path="/downloads/transfers/:id"
                  element={<TransferPage />}
                />
                <Route path="/downloads/batches/:id" element={<BatchPage />} />
                <Route
                  path="/watchlist"
                  element={<PersonalPage page="watchlist" />}
                />
                <Route path="/watchlist/:id" element={<MonitorPage />} />
                <Route
                  path="/calendar"
                  element={<PersonalPage page="calendar" />}
                />
                <Route
                  path="/notifications"
                  element={<PersonalPage page="notifications" />}
                />
                <Route
                  path="/history"
                  element={<PersonalPage page="history" />}
                />
                <Route path="/assistant" element={<AssistantPage />} />
                <Route path="/settings/profile" element={<ProfileSettings />} />
                <Route path="/settings/audio" element={<AudioSettings />} />
                <Route
                  path="/settings/notifications"
                  element={<PersonalPage page="notification-settings" />}
                />
              </>
            ) : (
              <Route path="*" element={<ProfilesPage />} />
            )}
            <Route path="/login" element={<Navigate to="/" replace />} />
            <Route
              path="*"
              element={
                <Empty
                  title="This page isn’t here"
                  action={
                    <Button asChild>
                      <Link to="/">Back home</Link>
                    </Button>
                  }
                >
                  The address may have changed.
                </Empty>
              }
            />
          </Routes>
        </main>
        <footer className="footer">
          Mediahouse <span>Your collection, at home.</span>
        </footer>
      </div>
    </>
  );
}

function SetupPage() {
  return (
    <>
      <Heading
        title="Welcome to Mediahouse"
        description="A few essentials before your first evening in."
      />
      <div className="two-col">
        <div className="panel stack">
          <h2>Make it yours</h2>
          <Link to="/profiles">1. Create a viewing profile →</Link>
          <Link to="/settings/profile">2. Choose your languages →</Link>
          <Link to="/settings/audio">3. Set DUB and quality preferences →</Link>
          <Link to="/anime">4. Open your catalogue →</Link>
        </div>
        <div className="panel">
          <h2>Server setup</h2>
          <p>
            Account bootstrap, storage enrollment and private connection
            credentials are configured by your server administrator. Downloads
            need a permitted provider and an explicit review.
          </p>
          <Link to="/help">Open setup help →</Link>
        </div>
      </div>
    </>
  );
}
function HelpPage() {
  return (
    <>
      <Heading
        title="A little help"
        description="Your media stays on your server. Your viewing history stays with your profile."
      />
      <div className="help-grid">
        {[
          [
            "Watching",
            "Open a title, choose its season and episode, then choose a downloaded audio version. Compatible MP4 and WebM files play directly. MKV with H.264 or AV1 video can be prepared as a browser copy, preserving the selected audio or converting that audio to AAC. Preparation may take a moment; originals stay unchanged. Use Subtitles to choose an available text track. Image subtitles and other video codecs need a compatible native player. Subtitle styling may differ from the original.",
          ],
          [
            "Your catalogue",
            "Anime includes local and not-yet-downloaded titles together. Downloaded means a verified local copy exists. Watched records viewing completion even when a file is later removed. Provider search results require identity review before download.",
          ],
          [
            "Downloads in order",
            "Review a title or season batch before confirming. Episodes queue from the earliest unfinished episode. The next waits for verified import. A failed, paused or cancelled predecessor holds the queue until you explicitly skip it.",
          ],
          [
            "Profiles and history",
            "Profile owners save progress and choose preferences. Shared members can watch a profile’s files without changing its history. A second player must explicitly take over progress for the same episode.",
          ],
          [
            "Installing and connecting",
            "The server runs natively on Ubuntu. Use media-platform bootstrap-admin for the first account and storage-init for new empty private storage roots. Credentials belong in private server configuration. Use HTTPS through your local reverse proxy when accessing from another device.",
          ],
          [
            "Backups and optional services",
            "Metadata backups include history and settings, but not media. Restore into a separate database and review storage and permissions before activation. Telegram, Gemini and additional providers are optional; nothing connects until configured.",
          ],
        ].map(([title, text]) => (
          <article className="panel" key={title}>
            <h2>{title}</h2>
            <p>{text}</p>
          </article>
        ))}
      </div>
    </>
  );
}

function Application() {
  const [session, setSession] = useState<Session | null>(null),
    [starting, setStarting] = useState(true),
    [initialError, setInitialError] = useState<Error | null>(null);
  const [selected, setSelected] = useState(
      () => localStorage.getItem("media.profile") ?? "",
    ),
    [message, setMessage] = useState("");
  const profilesQuery = useQuery<Profile[]>(
    session ? "/profiles?limit=100" : null,
  );
  const profiles = profilesQuery.data ?? [];
  const profile =
    profiles.find((p) => p.id === selected) ?? profiles[0] ?? null;
  useEffect(() => {
    let active = true;
    api<Session>("/web/session")
      .then((value) => {
        if (active) setSession(value);
      })
      .catch((e) => {
        if (active && e.status !== 401) setInitialError(e);
      })
      .finally(() => {
        if (active) setStarting(false);
      });
    const expired = () => setSession(null);
    window.addEventListener("media:unauthorized", expired);
    return () => {
      active = false;
      window.removeEventListener("media:unauthorized", expired);
    };
  }, []);
  const selectProfile = (id: string) => {
    setSelected(id);
    localStorage.setItem("media.profile", id);
  };
  if (starting)
    return (
      <main className="access-loading">
        <Loading />
      </main>
    );
  if (initialError)
    return (
      <main className="access-loading">
        <Failure error={initialError} retry={() => window.location.reload()} />
      </main>
    );
  if (!session) return <Login signedIn={(value) => setSession(value)} />;
  if (profilesQuery.loading)
    return (
      <main className="access-loading">
        <Loading />
      </main>
    );
  if (profilesQuery.error)
    return (
      <main className="access-loading">
        <Failure error={profilesQuery.error} retry={profilesQuery.refresh} />
      </main>
    );
  return (
    <HouseholdContext.Provider
      value={{
        session,
        profiles,
        profile,
        selectProfile,
        reloadProfiles: profilesQuery.refresh,
        notice: setMessage,
      }}
    >
      <Shell
        key={profile?.id ?? "no-profile"}
        logout={async () => {
          try {
            await api("/web/logout", "POST");
            setSession(null);
          } catch (e) {
            setMessage((e as Error).message);
          }
        }}
      />
      {message && (
        <div className="toast" role="alert">
          <span>{message}</span>
          <Button
            size="icon"
            variant="ghost"
            aria-label="Dismiss message"
            onClick={() => setMessage("")}
          >
            <X />
          </Button>
        </div>
      )}
    </HouseholdContext.Provider>
  );
}
export default function Website() {
  return (
    <BrowserRouter>
      <TooltipProvider>
        <Application />
      </TooltipProvider>
    </BrowserRouter>
  );
}
