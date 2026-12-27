import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Schema } from "../../api/client";
import { copy } from "../../copy";
import { expectAccessible, openApp, session } from "../../test-tools";
import { PretendJobs } from "../jobs/pretend-jobs";

const words = copy.together;
const changes = copy.chat.changes;
const SEND = "POST /api/chats/0/messages";
const UNDO = "POST /api/chats/0/messages/2/undo";

let chat: Schema["ChatInfo"];
let jobs: PretendJobs;

const change = (
  job: Schema["JobRow"],
  more: Partial<Schema["ChatChange"]> = {},
): Schema["ChatChange"] => ({
  job_id: job.id,
  title: job.title,
  company: job.company,
  kind: "resume",
  state: "done",
  version: 2,
  changes: [
    {
      kind: "added",
      what: "Added a line",
      before: [],
      after: [`Trained 14 new drivers. (${job.company})`],
      why: "You asked to add this.",
      requirement: null,
    },
  ],
  can_undo: true,
  ...more,
});

function open(replies: Parameters<typeof openApp>[1] = {}) {
  return openApp("/together", {
    "GET /api/session": { ...session, chat_ready: true },
    ...jobs.replies(),
    "GET /api/chats/0": () => chat,
    ...replies,
  });
}

function row(index: number): Schema["JobRow"] {
  const job = [...jobs.all.values()][index];
  if (!job) {
    throw new Error(`There is no job at place ${String(index)}`);
  }
  return job;
}

const box = (job: Schema["JobRow"]) =>
  screen.findByRole<HTMLInputElement>("checkbox", { name: `${job.title}, ${job.company}` });
const send = () => screen.getByRole("button", { name: copy.chat.send });

beforeEach(() => {
  jobs = new PretendJobs();
  chat = {
    job_id: 0,
    company: "",
    title: "",
    posting_url: "",
    has_letter: false,
    is_connected: true,
    is_answering: false,
    messages: [],
    chosen: [],
  };
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("one wish goes to every chosen resume, and each shows its own change", async () => {
  const [first, second] = [row(0), row(1)];
  const { server, user } = open({
    [SEND]: () => {
      const about = [first, second].map(({ id, title, company }) => ({
        job_id: id,
        title,
        company,
      }));
      const shared = { had_image: false, state: "complete", created_at: "2026-12-27T09:00:00Z" };
      chat = {
        ...chat,
        messages: [
          { ...shared, id: 1, role: "user", text: "Add the drivers", jobs: about },
          {
            ...shared,
            id: 2,
            role: "assistant",
            text: "I will add that.",
            changes: [change(first), change(second)],
          },
        ] as Schema["ChatMessage"][],
      };
      return new Response('data: {"kind":"changing"}\n\ndata: {"kind":"done"}\n\n');
    },
    [UNDO]: () => {
      const [, answer] = chat.messages;
      const undone = answer?.changes?.map((one) => ({ ...one, undone: true, can_undo: false }));
      chat = {
        ...chat,
        messages: chat.messages.map((m) => (m.id === 2 ? { ...m, changes: undone ?? [] } : m)),
      };
      return chat;
    },
  });
  await user.type(
    await screen.findByRole("textbox", { name: copy.chat.question }),
    "Add the drivers",
  );
  expect(send().getAttribute("aria-disabled")).toBe("true");
  expect(screen.getByText(words.chooseFirst)).toBeTruthy();
  await user.click(await box(first));
  await user.click(await box(second));
  await screen.findByText(words.chosen(2));
  expect(screen.queryByText(words.chooseFirst)).toBeNull();
  await expectAccessible();
  await user.click(send());
  await screen.findByText(`Trained 14 new drivers. (${second.company})`);
  expect(server.sent(SEND)).toMatchObject([
    { text: "Add the drivers", jobs: [first.id, second.id] },
  ]);
  expect(screen.getByText(/^For: /).textContent).toContain(first.company);
  await expectAccessible();

  const name = `${second.title}, ${second.company}`;
  await user.click(screen.getByRole("button", { name: changes.undoName(name) }));
  await waitFor(() => {
    expect(server.sent(UNDO)).toEqual([{ job_id: second.id, kind: "resume" }]);
  });
  await screen.findAllByText(changes.undone);
});

test("everything can be taken back at once, and failed ones are tried again", async () => {
  const [first, second, third] = [row(0), row(1), row(2)];
  chat = {
    ...chat,
    messages: [
      {
        id: 2,
        role: "assistant",
        text: "Yes.",
        had_image: false,
        state: "complete",
        created_at: "2026-12-27T09:00:00Z",
        changes: [
          change(first),
          change(second),
          change(third, { state: "failed", problem: "usage_exhausted", can_undo: false }),
        ],
      },
    ],
  };
  const { server, user } = open({
    [UNDO]: () => chat,
    "POST /api/chats/0/messages/2/again": () => new Response('data: {"kind":"done"}\n\n'),
  });
  await user.click(await screen.findByRole("button", { name: changes.undoAll }));
  await waitFor(() => {
    expect(server.sent(UNDO)).toEqual([{}]);
  });
  await user.click(await screen.findByRole("button", { name: changes.tryFailed }));
  await waitFor(() => {
    expect(server.sent("POST /api/chats/0/messages/2/again")).toHaveLength(1);
  });
});

test("all shown resumes can be chosen, and the last choice is there again", async () => {
  const all = [...jobs.all.values()];
  const first = row(0);
  chat.chosen = [{ job_id: first.id, title: first.title, company: first.company }];
  const { user } = open();
  expect((await box(first)).checked).toBe(true);
  await screen.findByText(words.chosen(1));
  await user.click(screen.getByRole("button", { name: words.chooseShown }));
  await screen.findByText(words.chosen(all.length));
  await user.click(screen.getByRole("button", { name: words.chooseNone }));
  await screen.findByText(words.chosen(0));
});

test("the screen is in the main menu and explains when there is nothing yet", async () => {
  jobs = new PretendJobs([]);
  open();
  await screen.findByText(words.noJobs);
  const menu = within(screen.getByRole("navigation"));
  expect(menu.getByRole("link", { name: copy.nav.together })).toBeTruthy();
});
