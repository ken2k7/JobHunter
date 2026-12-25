import { BriefcaseBusiness, FolderOpen, Menu, Settings, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";

import { ApiError, type Schema } from "../api/client";
import { Button } from "../components/Button";
import { Banner, ErrorBanner } from "../components/Messages";
import { copy } from "../copy";
import { useLiveEvents, useSession } from "./data";
import { HelperState } from "./HelperState";

const SCREENS = [
  { to: "/jobs", label: copy.nav.jobs, Icon: BriefcaseBusiness },
  { to: "/batches", label: copy.nav.batches, Icon: FolderOpen },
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
      <HelperState state={session.helper_state} name={session.helper_name} />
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
export function Layout() {
  const session = useSession();
  useLiveEvents();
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
      <div className="app-frame">
        <Navigation session={session.data} />
        <main className="main" id="content" tabIndex={-1}>
          <div className="stack">
            {session.data.sample_data && <Banner>{copy.sampleData}</Banner>}
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
