/** Dad connects his Claude plan with one button (docs/decisions.md). */
import { cleanup, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import type { Schema } from "../api/client";
import { copy } from "../copy";
import { expectAccessible, openApp, session, settings } from "../test-tools";

type Claude = Schema["ClaudeInfo"];
const CONNECT = "POST /api/settings/claude";
const here = {
  ...session,
  helper_here: true,
  helper_state: "needs_help" as const,
  claude: { state: "not_connected", problem: null } satisfies Claude,
};
const newUser = { ...here, setup_complete: false, setup_step: "claude" as const };
const heading = (name: string) => screen.findByRole("heading", { level: 1, name });
const saveSettings = { "PUT /api/settings": settings };

test("the setup connects Claude first, and then there is no key to add", async () => {
  let claude: Claude = { state: "not_connected", problem: null };
  const { server, user } = openApp("/setup", {
    ...saveSettings,
    "GET /api/session": () => ({ ...newUser, claude }),
    [CONNECT]: () => (claude = { state: "installing", problem: null }),
  });
  await heading(copy.setup.claude.title);
  expect(document.body.textContent).toContain(copy.setup.claude.text);
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: copy.claude.connect }));
  await screen.findByText(copy.claude.states.installing);
  await user.click(screen.getByRole("button", { name: copy.claude.connect }));
  expect(server.sent(CONNECT)).toHaveLength(1); // The button waits while something runs.

  claude = { state: "signing_in", problem: null };
  server.publish({ topic: "session" });
  await screen.findByText(copy.claude.states.signing_in);
  await user.click(screen.getByRole("button", { name: copy.claude.again }));
  expect(server.sent(CONNECT)).toHaveLength(2);

  claude = { state: "connected", problem: null };
  server.publish({ topic: "session" });
  await screen.findByText(copy.claude.states.connected);
  expect(document.body.textContent).not.toContain(copy.setup.claude.text);
  await user.click(screen.getByRole("button", { name: copy.setup.next }));
  await heading(copy.setup.resume.title);
});

test("without Claude the setup goes on, and the last step is not the chat key", async () => {
  const { user } = openApp("/setup", {
    ...saveSettings,
    "GET /api/session": newUser,
  });
  await heading(copy.setup.claude.title);
  await user.click(screen.getByRole("button", { name: copy.setup.doLater }));
  await heading(copy.setup.resume.title);
  expect(screen.getByText(copy.setup.step(3, 9))).toBeTruthy();
});

test.each(Object.keys(copy.claude.problems) as (keyof typeof copy.claude.problems)[])(
  "says what to do about: %s",
  async (problem) => {
    openApp("/jobs", {
      "GET /api/session": { ...here, claude: { state: "not_connected", problem } },
    });
    await screen.findByText(copy.claude.problems[problem]);
    screen.getByText(copy.claude.needed);
    screen.getByRole("button", { name: copy.claude.connect });
  },
);

test("Settings shows Claude in place of the key, only once", async () => {
  openApp("/settings", { "GET /api/session": here });
  await screen.findByRole("heading", { name: copy.claude.title });
  expect(screen.getAllByRole("button", { name: copy.claude.connect })).toHaveLength(1);
  expect(document.body.textContent).not.toContain(copy.spend.title);
  // Opening the app again does not help here, so nothing says so.
  expect(document.body.textContent).not.toContain(copy.settings.checkHere);
  await expectAccessible();
});

test("nothing asks for Claude while it is connected or still looked for", async () => {
  for (const state of ["connected", "checking"] as const) {
    openApp("/jobs", {
      "GET /api/session": { ...here, helper_state: "ready", claude: { state, problem: null } },
    });
    await heading(copy.jobs.title);
    expect(document.body.textContent).not.toContain(copy.claude.needed);
    cleanup();
  }
});

test("a search at the limit of the plan says that it goes on by itself", async () => {
  openApp("/jobs", {
    "GET /api/session": {
      ...here,
      helper_state: "resting",
      claude: { state: "connected", problem: null },
    },
  });
  await screen.findByText(copy.helper.resting);
});
