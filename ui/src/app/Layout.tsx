import { BriefcaseBusiness, FilePen, FolderOpen, Menu, Settings, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { Navigate, NavLink, Outlet, useLocation, useMatch, useNavigate } from "react-router";

import { ApiError, type Schema } from "../api/client";
import { Button } from "../components/Button";
import { ConnectClaude } from "../components/ConnectClaude";
import { DataNotes } from "../components/DataNotes";
import { Banner, ErrorBanner } from "../components/Messages";
import { UpdateNote } from "../components/UpdateApp";
import { helperOf, needsClaude } from "./helper";
import { copy } from "../copy";
import { useLiveEvents, useSession } from "./data";
import { HelperState } from "./HelperState";

const SCREENS = [
  { to: "/jobs", label: copy.nav.jobs, Icon: BriefcaseBusiness },
  { to: "/batches", label: copy.nav.batches, Icon: FolderOpen },
  { to: "/together", label: copy.nav.together, Icon: FilePen },
  { to: "/profile", label: copy.nav.profile, Icon: UserRound },
  { to: "/settings", label: copy.nav.settings, Icon: Settings },
];

function Navigation({ session }: { session: Schema["SessionInfo"] }) {
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  const [shownFor, setShownFor] = useState(pathname);
  if (shownFor !== pathname) {
    // A choice was made, so the menu closes. It only opens and closes in narrow windows.
    setShownFor(pathname);
    setOpen(false);
  }
  return (
    <nav
      className="nav"
      aria-label={copy.nav.label}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          setOpen(false);
        }
      }}
    >
      <p className="nav-name">{copy.appName}</p>
      <Button
        className="nav-menu-button"
        icon={<Menu size="1.25em" aria-hidden="true" />}
        aria-expanded={open}
        aria-controls="main-menu"
        onClick={() => {
          setOpen(!open);
        }}
      >
        {copy.nav.menu}
      </Button>
      <ul className="nav-links" id="main-menu" data-open={open}>
        {SCREENS.map(({ to, label, Icon }) => (
          <li key={to}>
            <NavLink className="nav-link" to={to}>
              <Icon size="1.25em" aria-hidden="true" />
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
      <HelperState state={session.helper_state} name={helperOf(session)} />
    </nav>
  );
}

function StartMessage({ title, text }: { title: string; text: string }) {
  return (
    <main className="start-message">
      <h1>{title}</h1>
      <p>{text}</p>
    </main>
  );
}

/** Waits for the session, because the text size and the first screen depend on it. */
export function Gate() {
  const session = useSession();
  // A browser keeps only six connections to one address, so the small windows use none.
  useLiveEvents(!useMatch("/windows/*"));
  const textSize = session.data?.text_size;
  useEffect(() => {
    if (textSize) {
      document.documentElement.dataset.textSize = textSize;
    }
  }, [textSize]);

  if (session.error instanceof ApiError && session.error.code === "not_signed_in") {
    return <StartMessage title={copy.start.signedOutTitle} text={copy.start.signedOut} />;
  }
  if (!session.data) {
    return session.error ? (
      <main className="start-message">
        <h1>{copy.start.problemTitle}</h1>
        <ErrorBanner
          error={session.error}
          onRetry={() => {
            void session.refetch();
          }}
        />
      </main>
    ) : (
      <main className="start-message" role="status">
        <p>{copy.start.opening}</p>
      </main>
    );
  }
  return (
    <div className="app">
      <a className="button button-primary skip-link" href="#content">
        {copy.skipToContent}
      </a>
      <Outlet />
    </div>
  );
}

/** Where the app opens: the jobs, or the setup until it is finished. */
export function FirstScreen() {
  const session = useSession();
  return <Navigate to={session.data?.setup_complete ? "/jobs" : "/setup"} replace />;
}

/** Settings has the same button in its own place. */
function ClaudeNote({ claude }: { claude: Schema["ClaudeInfo"] }) {
  return useLocation().pathname === "/settings" ? null : (
    <section className="panel stack" aria-label={copy.claude.title}>
      <p>{copy.claude.needed}</p>
      <ConnectClaude claude={claude} />
    </section>
  );
}

/** The menu beside every screen except the setup. */
export function Layout() {
  const { data: session } = useSession();
  const navigate = useNavigate();
  if (!session) {
    return null;
  }
  return (
    <div className="app-frame">
      <Navigation session={session} />
      <main className="main" id="content" tabIndex={-1}>
        <div className="stack">
          {session.sample_data && <Banner>{copy.sampleData}</Banner>}
          <DataNotes session={session} />
          {session.setup_complete && <UpdateNote session={session} />}
          {session.setup_complete &&
            session.claude &&
            session.claude.state !== "checking" &&
            needsClaude(session) && <ClaudeNote claude={session.claude} />}
          {!session.setup_complete && (
            <Banner
              action={
                <Button
                  onClick={() => {
                    void navigate("/setup");
                  }}
                >
                  {copy.setup.continue}
                </Button>
              }
            >
              {copy.setup.notFinished}
            </Banner>
          )}
          <Outlet />
        </div>
      </main>
    </div>
  );
}
