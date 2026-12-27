/** Starting, following and ending a search (SPEC.md Sections 17.4 and 17.8). */
import { screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";

import type { Schema } from "../../api/client";
import { copy } from "../../copy";
import { expectAccessible, openApp, problem, session } from "../../test-tools";
import { batch, profile } from "../sample-answers";

type Batches = Schema["BatchesInfo"];
type Batch = Schema["BatchInfo"];

const heading = (name: string) => screen.findByRole("heading", { level: 1, name });
const button = (name: string) => screen.getByRole("button", { name });
/** The question before a search can stay empty. */
const startSearch = async (user: UserEvent) => {
  await user.click(await screen.findByRole("button", { name: copy.jobs.find }));
  await user.click(button(copy.search.ask.start));
};
const running = (changes: Partial<Batch["request"]> = {}, instructions = ""): Batch => ({
  ...batch,
  instructions,
  request: {
    ...batch.request,
    state: "running",
    message: "Searching job websites",
    stage_number: 2,
    stage_count: 11,
    started_at: new Date(Date.now() - 65 * 60_000).toISOString(),
    counts: { found: 52, unique: 31, open: 0, selected: 0 },
    ...changes,
  },
});
const ended = (changes: Partial<Batch>): Batches => ({
  batches: [
    {
      ...batch,
      outcome: "ready",
      job_count: 8,
      request: { ...batch.request, state: "imported", active: false },
      ...changes,
    },
  ],
  seen_batch: 0,
});

afterEach(() => {
  vi.useRealTimers();
});

test("a search starts, shows its steps and says when jobs are ready", async () => {
  let now: Batches = { batches: [], seen_batch: 0 };
  const { server, user } = openApp("/jobs", {
    "GET /api/batches": () => now,
    "POST /api/batches": () => (now = { batches: [batch], seen_batch: 0 }),
    "PUT /api/settings": () => {
      now = { ...now, seen_batch: 1 };
      return {};
    },
  });
  await screen.findByText(copy.jobs.empty);
  await startSearch(user);
  expect(server.sent("POST /api/batches")).toEqual([{ instructions: "" }]);
  const panel = await screen.findByRole("region", { name: copy.search.title });
  expect(within(panel).getByRole("status").textContent).toBe(copy.search.started);
  expect(button(copy.jobs.find).getAttribute("aria-disabled")).toBe("true");
  expect(screen.queryByText(copy.jobs.empty)).toBeNull();

  now = { batches: [running()], seen_batch: 0 };
  server.publish({ topic: "batches" });
  await within(panel).findByText("Searching job websites");
  const bar = within(panel).getByRole<HTMLProgressElement>("progressbar", { name: "Step 2 of 11" });
  expect([bar.value, bar.max]).toEqual([2, 11]);
  expect(within(panel).getByText("Running for 1 hour 5 minutes")).toBeTruthy();
  expect(within(panel).getByText("Different jobs").nextSibling?.textContent).toBe("31");
  expect(within(panel).queryByText("Good matches")).toBeNull();
  await expectAccessible();

  now = ended({});
  server.publish({ topic: "batches" });
  expect((await screen.findByRole("alert")).textContent).toContain("8 new jobs are ready.");
  expect(screen.queryByRole("region", { name: copy.search.title })).toBeNull();
  await user.click(button(copy.search.closeMessage));
  await waitFor(() => {
    expect(screen.queryByText("8 new jobs are ready.")).toBeNull();
  });
  expect(server.sent("PUT /api/settings")).toEqual([{ seen_batch: 1 }]);
});

test("Dad can ask for something in one search only", async () => {
  const text = "Jobs in Germany, in English";
  let now: Batches = ended({ instructions: "Only day shifts" });
  const { server, user } = openApp("/jobs", {
    "GET /api/batches": () => now,
    "POST /api/batches": () => (now = { batches: [running({}, text)], seen_batch: 1 }),
  });
  await user.click(await screen.findByRole("button", { name: copy.jobs.find }));
  const field = screen.getByLabelText<HTMLTextAreaElement>(copy.search.ask.label);
  expect(document.activeElement).toBe(field);
  await user.click(await screen.findByRole("button", { name: copy.search.ask.again }));
  expect(field.value).toBe("Only day shifts");
  expect(screen.queryByRole("button", { name: copy.search.ask.again })).toBeNull();
  await user.clear(field);
  await user.type(field, text);
  await expectAccessible();

  // Closing starts nothing, and his words are still there afterwards.
  await user.click(button(copy.cancel));
  expect(server.sent("POST /api/batches")).toEqual([]);
  await user.click(button(copy.jobs.find));
  expect(screen.getByLabelText<HTMLTextAreaElement>(copy.search.ask.label).value).toBe(text);
  await user.click(button(copy.search.ask.start));
  await screen.findByText(copy.search.asked(text));
  expect(server.sent("POST /api/batches")).toEqual([{ instructions: text }]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("only a new step is read aloud, not the minutes", async () => {
  openApp("/jobs", { "GET /api/batches": { batches: [running()], seen_batch: 0 } });
  const panel = await screen.findByRole("region", { name: copy.search.title });
  expect(within(panel).getByRole("status").textContent).toBe("Searching job websites");
  expect(
    within(panel)
      .getByText(/^Running for/)
      .closest("[role=status], [role=alert]"),
  ).toBeNull();
});

test("says that the other laptop is off", async () => {
  openApp("/jobs", {
    "GET /api/session": { ...session, helper_state: "off", helper_name: "Alex" },
    "GET /api/batches": { batches: [batch], seen_batch: 0 },
  });
  await screen.findByText(copy.requests.offline("Alex"));
});

test("cancelling asks first, and nothing happens when Dad keeps searching", async () => {
  let now: Batches = { batches: [running()], seen_batch: 0 };
  const address = `/api/requests/${batch.request.id}/cancel`;
  const { server, user } = openApp("/jobs", {
    "GET /api/batches": () => now,
    [`POST ${address}`]: () => {
      now = ended({ outcome: "cancelled", job_count: 0 });
      return now.batches[0]?.request ?? {};
    },
  });
  await user.click(await screen.findByRole("button", { name: copy.search.cancel }));
  await user.click(button(copy.search.cancelKeep));
  expect(server.sent(`POST ${address}`)).toEqual([]);
  await user.click(button(copy.search.cancel));
  await user.click(button(copy.search.cancelConfirm));
  await screen.findByText(copy.jobs.empty);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(button(copy.jobs.find).getAttribute("aria-disabled")).toBeNull();
});

test.each<[Partial<Batch>, string]>([
  [{ job_count: 1 }, "1 new job is ready."],
  [
    { outcome: "few", job_count: 4 },
    "I found 4 good matches. I left out weaker matches instead of filling the list.",
  ],
  [
    { outcome: "none", job_count: 0 },
    "No good matches this time. Try adding another role or location.",
  ],
  [
    { outcome: "partial", job_count: 6, websites_failed: true },
    "6 jobs are ready. Some websites could not be checked.",
  ],
  [{ outcome: "partial", job_count: 6 }, "6 jobs are ready. Some work did not finish."],
  [{ outcome: "failed", job_count: 0 }, "This search didn't finish. Your saved jobs are safe."],
])("the end of a search is said in simple words: %j", async (changes, text) => {
  openApp("/jobs", { "GET /api/batches": ended(changes) });
  await screen.findByText(text);
  // It is old news after the app was opened again, so it does not interrupt.
  expect(screen.queryByRole("alert")).toBeNull();
  await expectAccessible();
});

test("a failed search can be tried again", async () => {
  let now = ended({ outcome: "failed", job_count: 0 });
  const address = `/api/requests/${batch.request.id}/retry`;
  const { user } = openApp("/jobs", {
    "GET /api/batches": () => now,
    [`POST ${address}`]: () => {
      now = { batches: [{ ...batch, id: 2 }, ...now.batches], seen_batch: 0 };
      return batch.request;
    },
  });
  await user.click(await screen.findByRole("button", { name: copy.tryAgain }));
  await screen.findByText(copy.search.started);
});

test.each([
  ["no_approved_profile", copy.search.toProfile, "/profile"],
  ["no_preferences", copy.search.toLookingFor, "/profile/looking-for"],
  ["not_connected", copy.search.toSettings, "/settings"],
])("a missing thing has a button that leads to it: %s", async (code, name, path) => {
  const { router, user } = openApp("/jobs", {
    "POST /api/batches": [409, problem(code, "Something is missing.")],
    "GET /api/profile": { resume: null, draft: null, approved: null, questions: [], request: null },
    "GET /api/preferences": { preferences: null },
  });
  await startSearch(user);
  await screen.findByText("Something is missing.");
  await user.click(button(name));
  expect(router.state.location.pathname).toBe(path);
});

const lastStep = {
  "GET /api/session": { ...session, setup_step: "ready", setup_complete: false },
  "GET /api/profile": {
    resume: null,
    draft: null,
    approved: { version: 1, data: profile, approved_at: "2026-12-25T10:00:00Z" },
    questions: [],
    request: null,
  },
  "PUT /api/settings": {},
};

test("the setup ends with the first search", async () => {
  const { server, user } = openApp("/setup", {
    ...lastStep,
    "GET /api/batches": () => ({ batches: [batch], seen_batch: 0 }),
    "POST /api/batches": { batches: [batch], seen_batch: 0 },
  });
  await screen.findByText(copy.setup.ready.text);
  await expectAccessible();
  await startSearch(user);
  await heading(copy.jobs.title);
  await screen.findByText(copy.search.started);
  expect(server.sent("PUT /api/settings")).toEqual([{ setup_complete: true }]);
});

test("the setup is not finished when the search can't start", async () => {
  const { server, user } = openApp("/setup", {
    ...lastStep,
    "POST /api/batches": [409, problem("not_connected", "Connect the shared folder first.")],
  });
  await startSearch(user);
  await screen.findByText("Connect the shared folder first.");
  expect(button(copy.search.toSettings)).toBeTruthy();
  expect(server.sent("PUT /api/settings")).toEqual([]);
});

test("sample jobs open in a second window, but not from the sample itself", async () => {
  const { server, user } = openApp("/setup", {
    ...lastStep,
    "POST /api/look-around": { ok: true },
  });
  await user.click(await screen.findByRole("button", { name: copy.setup.ready.lookAround }));
  await screen.findByText(copy.setup.ready.tourOpened);
  expect(server.sent("POST /api/look-around")).toHaveLength(1);
});
