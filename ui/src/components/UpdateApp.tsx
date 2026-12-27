/** A new version of this app with one button. Nothing is downloaded before Dad presses it. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLocation } from "react-router";

import { api, type Schema } from "../api/client";
import { keys } from "../app/data";
import { copy } from "../copy";
import { Button } from "./Button";
import { Banner, ErrorBanner } from "./Messages";

const words = copy.update;
type Session = Schema["SessionInfo"];
type Update = Schema["UpdateInfo"];

function useUpdate(send: () => Promise<Update>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSuccess: () => client.invalidateQueries({ queryKey: keys.session }),
  });
}

/** What happens now, and the button that starts it. */
function InstallUpdate({ session, update }: { session: Session; update: Update }) {
  const install = useUpdate(() => api("post", "/api/settings/update"));
  const page = useUpdate(() => api("post", "/api/settings/update/page"));
  const { state, problem } = update;
  const isReady = state === "ready";
  return (
    <div className="stack">
      {/* Always on the page, so that a screen reader says each new step. */}
      <p role="status">
        {state === "closing"
          ? words.closing
          : state === "downloading"
            ? words.downloading(update.percent)
            : words.ready}
      </p>
      {isReady && (
        <p>
          {words.closes} {words.keeps}
          {session.helper_state === "working" && ` ${words.search}`}
        </p>
      )}
      {problem && (
        <Banner kind="warning" announce>
          {words.problems[problem]}
        </Banner>
      )}
      {state !== "closing" && (
        <div className="row">
          <Button
            kind="primary"
            busy={!isReady || install.isPending}
            onClick={() => {
              install.mutate();
            }}
          >
            {words.install}
          </Button>
          {problem && (
            <Button
              busy={page.isPending}
              onClick={() => {
                page.mutate();
              }}
            >
              {words.openPage}
            </Button>
          )}
        </div>
      )}
      {page.isSuccess && problem && <p role="status">{words.pageOpened}</p>}
      {install.error && <ErrorBanner error={install.error} />}
      {page.error && <ErrorBanner error={page.error} />}
    </div>
  );
}

/** On every screen except Settings, which has the same button in its own place. */
export function UpdateNote({ session }: { session: Session }) {
  const { pathname } = useLocation();
  const { update } = session;
  return !update || update.state === "none" || pathname === "/settings" ? null : (
    <section className="panel" aria-label={words.title}>
      <InstallUpdate session={session} update={update} />
    </section>
  );
}

/** In Settings, below the version that Dad has. */
export function LookForUpdate({ session, update }: { session: Session; update: Update }) {
  const look = useUpdate(() => api("post", "/api/settings/update/look"));
  if (update.state !== "none") {
    return <InstallUpdate session={session} update={update} />;
  }
  return (
    <div className="stack">
      <div className="row">
        <Button
          busy={look.isPending}
          onClick={() => {
            look.mutate();
          }}
        >
          {words.look}
        </Button>
        <p role="status">{look.data?.state === "none" && !look.isPending && words.newest}</p>
      </div>
      {look.error && <ErrorBanner error={look.error} />}
    </div>
  );
}
