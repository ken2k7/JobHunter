/** A new version of the app with one button (SPEC.md Section 20.1). */
import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";

import type { Schema } from "../api/client";
import { copy } from "../copy";
import { expectAccessible, openApp, problem, session } from "../test-tools";

type Update = Schema["UpdateInfo"];
const INSTALL = "POST /api/settings/update";
const LOOK = "POST /api/settings/update/look";
const none: Update = { state: "none", version: null, percent: 0, problem: null };
const ready: Update = { ...none, state: "ready", version: "0.11.0" };
const words = copy.update;
const button = (name: string) => screen.findByRole("button", { name });

test("a notice with one button installs the new version", async () => {
  let update = ready;
  const { server, user } = openApp("/jobs", {
    "GET /api/session": () => ({ ...session, update }),
    [INSTALL]: () => (update = { ...ready, state: "downloading" }),
  });
  await screen.findByText(words.ready);
  expect(document.body.textContent).toContain(words.keeps);
  expect(document.body.textContent).not.toContain(words.search);
  await expectAccessible();
  expect(server.sent(INSTALL)).toHaveLength(0);
  await user.click(await button(words.install));
  await screen.findByText(words.downloading(0));
  await user.click(await button(words.install));
  expect(server.sent(INSTALL)).toHaveLength(1); // The button waits while it works.

  update = { ...ready, state: "downloading", percent: 45 };
  server.publish({ topic: "session" });
  await screen.findByText(words.downloading(45));
  update = { ...ready, state: "closing", percent: 100 };
  server.publish({ topic: "session" });
  await screen.findByText(words.closing);
  expect(screen.queryByRole("button", { name: words.install })).toBeNull();
});

test("it says that a running search goes on afterwards", async () => {
  openApp("/jobs", {
    "GET /api/session": { ...session, helper_state: "working", update: ready },
  });
  await screen.findByText(words.ready);
  expect(document.body.textContent).toContain(words.search);
});

test.each([
  ["where the app cannot replace itself", { update: null }],
  ["without a new version", { update: none }],
  ["before the setup is finished", { update: ready, setup_complete: false }],
])("there is no notice %s", async (_, change) => {
  openApp("/jobs", { "GET /api/session": { ...session, ...change } });
  await screen.findByRole("heading", { level: 1 });
  expect(document.body.textContent).not.toContain(words.ready);
});

test.each(Object.keys(words.problems) as (keyof typeof words.problems)[])(
  "says what to do about: %s",
  async (code) => {
    const update = { ...ready, problem: code };
    const { server, user } = openApp("/jobs", {
      "GET /api/session": { ...session, update },
      "POST /api/settings/update/page": update,
    });
    await screen.findByText(words.problems[code]);
    await button(words.install); // He can try again.
    await expectAccessible();
    await user.click(await button(words.openPage));
    await screen.findByText(words.pageOpened);
    expect(server.sent("POST /api/settings/update/page")).toHaveLength(1);
  },
);

test("Settings looks for a new version when Dad asks for it", async () => {
  let update = none;
  const { user } = openApp("/settings", {
    "GET /api/session": () => ({ ...session, update }),
    [LOOK]: () => update,
  });
  await user.click(await button(words.look));
  await screen.findByText(words.newest);
  await expectAccessible();
  update = ready;
  await user.click(await button(words.look));
  await button(words.install);
  expect(screen.getAllByText(words.ready)).toHaveLength(1); // Not in a notice, too.
});

test("Settings says it when nobody answers", async () => {
  const { user } = openApp("/settings", {
    "GET /api/session": { ...session, update: none },
    [LOOK]: [503, problem("no_answer", "Check the internet and try again.", [], true)],
  });
  await user.click(await button(words.look));
  await screen.findByText("Check the internet and try again.");
  expect(document.body.textContent).not.toContain(words.newest);
});

test("Settings has no such button where it could not work", async () => {
  openApp("/settings");
  await screen.findByText(copy.settings.version(session.version));
  await waitFor(() => {
    expect(screen.queryByRole("button", { name: words.look })).toBeNull();
  });
});
