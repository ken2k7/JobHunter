import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Schema } from "../api/client";
import { copy } from "../copy";
import { expectAccessible, openApp, problem, session } from "../test-tools";

const words = copy.chat;
type Message = Schema["ChatMessage"];
type Piece = Schema["ChatPiece"];

const SEND = "POST /api/chats/1/messages";
const connected = { ...session, chat_ready: true };

const CHANGE: Schema["ChatChange"] = {
  job_id: 1,
  title: "Operations Supervisor",
  company: "Example Logistics",
  kind: "resume",
  state: "done",
  version: 2,
  changes: [
    {
      kind: "added",
      what: "Added a line to Operations Supervisor at Example Freight Co",
      before: [],
      after: ["Trained 14 new drivers."],
      why: "You asked to add this.",
      requirement: null,
    },
  ],
  file_name: "Resume - Sam Rivera - Example Logistics v2.docx",
  was_edited: false,
  put_back: false,
  is_new: false,
  not_done: [],
  problem: null,
  undone: false,
  can_undo: true,
};

/** A pretend chat of job 1. Each question gets the next answer, one piece at a time. */
class PretendChat {
  messages: Message[] = [];
  is_connected = true;
  is_answering = false;
  has_letter = true;
  private stream: ReadableStreamDefaultController<Uint8Array> | null = null;
  private question = "";
  private words = "";

  get info(): Schema["ChatInfo"] {
    return {
      job_id: 1,
      company: "Example Logistics",
      title: "Operations Supervisor",
      posting_url: "https://example.com/jobs/1",
      is_connected: this.is_connected,
      has_letter: this.has_letter,
      is_answering: this.is_answering,
      messages: this.messages,
      chosen: [],
    };
  }

  add(role: Message["role"], text: string, more: Partial<Message> = {}): void {
    this.messages = [
      ...this.messages,
      {
        id: this.messages.length + 1,
        role,
        text,
        had_image: false,
        state: "complete",
        created_at: "2026-12-26T09:00:00Z",
        ...more,
      },
    ];
  }

  ask = ({ body }: { body: unknown }): Response => {
    const { text, image, again } = body as Schema["NewMessage"];
    if (again) {
      this.messages = this.messages.slice(0, -1);
    } else {
      this.question = text ?? "";
      this.add("user", this.question, { had_image: Boolean(image) });
    }
    this.words = "";
    return new Response(
      new ReadableStream<Uint8Array>({
        start: (controller) => {
          this.stream = controller;
        },
      }),
    );
  };

  say(text: string): void {
    this.words += text;
    this.send({ kind: "text", text });
  }

  end(state: Message["state"] = "complete", code: Piece["code"] = null): void {
    this.add("assistant", this.words, { state });
    this.send({ kind: code ? "failed" : "done", text: "", code });
    this.stream?.close();
  }

  /** The answer is saved, and its files are changed one after the other. */
  startChanging(...changes: Schema["ChatChange"][]): void {
    this.add("assistant", this.words, { changes });
    this.is_answering = true;
    this.send({ kind: "changing", text: "", code: null });
  }

  finishChanging(...changes: Schema["ChatChange"][]): void {
    this.show(...changes);
    this.is_answering = false;
    this.send({ kind: "done", text: "", code: null });
    this.stream?.close();
  }

  show(...changes: Schema["ChatChange"][]): void {
    this.messages = this.messages.map((message, index) =>
      index === this.messages.length - 1 ? { ...message, changes } : message,
    );
  }

  /** Only the files, without a new answer. */
  again = (): Response => {
    const response = new Response(
      new ReadableStream<Uint8Array>({
        start: (controller) => {
          this.stream = controller;
        },
      }),
    );
    this.is_answering = true;
    this.send({ kind: "changing", text: "", code: null });
    return response;
  };

  private send(piece: Piece): void {
    this.stream?.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(piece)}\n\n`));
  }
}

let chat: PretendChat;

function openChat(replies: Parameters<typeof openApp>[1] = {}) {
  const app = openApp("/windows/chat/1", {
    "GET /api/session": connected,
    "GET /api/chats/1": () => chat.info,
    [SEND]: (call: { body: unknown }) => chat.ask(call),
    ...replies,
  });
  return app;
}

const field = () => screen.findByRole<HTMLTextAreaElement>("textbox", { name: words.question });
const button = (name: string) => screen.getByRole("button", { name });
const picture = () => new File(["dots"], "form.png", { type: "image/png" });

beforeEach(() => {
  chat = new PretendChat();
  Element.prototype.scrollIntoView = vi.fn();
  URL.createObjectURL = vi.fn(() => "blob:picture");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("Enter sends, and the answer appears while it arrives", async () => {
  const { server, user } = openChat();
  await user.type(await field(), "What is{Shift>}{Enter}{/Shift}notice period?{Enter}");
  await screen.findByText(words.writing);
  expect((await field()).value).toBe("");
  chat.say("It means ");
  await screen.findByText("It means");
  expect(button(words.stop)).toBeTruthy();
  await expectAccessible();
  chat.say("**how long** you must work.");
  chat.end();
  await screen.findByText(words.ready);
  expect(screen.getByText("how long").tagName).toBe("STRONG");
  expect(server.sent(SEND)).toEqual([
    { text: "What is\nnotice period?", is_checked: false, again: false, image: null },
  ]);
  expect(document.title).toBe("Ask about: Operations Supervisor at Example Logistics");
  await expectAccessible();
});

test("an idea can be asked with one press", async () => {
  const { server, user } = openChat();
  await user.click(await screen.findByRole("button", { name: "Do I meet the requirements?" }));
  await screen.findByText(words.writing);
  expect(server.sent(SEND)).toMatchObject([{ text: "Do I meet the requirements?" }]);
  expect(screen.queryByRole("button", { name: "Explain this question" })).toBeNull();
});

test("Stop tells the server, and the first words stay", async () => {
  const { server, user } = openChat({
    "POST /api/chats/1/stop": () => {
      chat.end("stopped");
      return { opened: true };
    },
  });
  await user.type(await field(), "Why?{Enter}");
  await screen.findByText(words.writing);
  chat.say("Because");
  await screen.findByText("Because");
  await user.click(button(words.stop));
  await screen.findByText(words.stopped);
  expect(screen.getByText("Because")).toBeTruthy();
  expect(server.sent("POST /api/chats/1/stop")).toHaveLength(1);
});

test("a failure keeps the question, and Try again answers it", async () => {
  const { server, user } = openChat();
  await user.type(await field(), "Why?{Enter}");
  await screen.findByText(words.writing);
  chat.end("failed", "network");
  await screen.findByText(words.problems.network);
  expect(screen.getByText("Why?")).toBeTruthy();
  await user.click(button(copy.tryAgain));
  await screen.findByText(words.writing);
  expect(screen.getAllByText("Why?")).toHaveLength(1);
  chat.say("Now it works.");
  chat.end();
  await screen.findByText("Now it works.");
  expect(screen.queryByText(words.problems.network)).toBeNull();
  expect(server.sent(SEND)[1]).toMatchObject({ text: "", again: true });
});

test("the monthly limit is explained", async () => {
  const { user } = openChat();
  await user.type(await field(), "Why?{Enter}");
  await screen.findByText(words.writing);
  chat.end("failed", "usage_exhausted");
  await screen.findByText("AI chat has reached its monthly limit. It starts again on the 1st.");
});

test("text that looks private is not sent until Dad has looked at it", async () => {
  let isChecked = false;
  const { server, user } = openChat({
    [SEND]: (call: { body: unknown }) => {
      isChecked = (call.body as Schema["NewMessage"]).is_checked ?? false;
      return isChecked
        ? chat.ask(call)
        : [422, problem("looks_private", "Check it.", [{ path: "text", problem: "card" }])];
    },
  });
  await user.type(await field(), "4111 1111 1111 1111{Enter}");
  let dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain(words.secrets.card);
  await expectAccessible();
  await user.click(within(dialog).getByRole("button", { name: words.change }));
  expect((await field()).value).toBe("4111 1111 1111 1111");
  await user.type(await field(), "{Enter}");
  dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: words.sendAnyway }));
  await screen.findByText(words.writing);
  expect(server.sent(SEND).map((body) => (body as Schema["NewMessage"]).is_checked)).toEqual([
    false,
    false,
    true,
  ]);
  expect((await field()).value).toBe("");
});

test("a picture can be pasted, checked, removed and sent", async () => {
  const { server, user } = openChat();
  await user.click(await field());
  await user.paste({ files: [picture()], getData: () => "" } as unknown as DataTransfer);
  await screen.findByText(words.checkPicture);
  await expectAccessible();
  await user.click(button(words.removePicture));
  expect(screen.queryByText(words.checkPicture)).toBeNull();
  await user.upload(screen.getByLabelText(words.addPicture), picture());
  await screen.findByText(words.checkPicture);
  await user.click(button(words.send));
  await screen.findByText(words.writing);
  expect(server.sent(SEND)).toMatchObject([{ text: "", image: btoa("dots") }]);
  expect(screen.queryByText(words.checkPicture)).toBeNull();
  expect(screen.getByText(words.withPicture)).toBeTruthy();
  // The picture is still in memory, so the same question can be answered again.
  chat.end("failed", "timeout");
  await user.click(await screen.findByRole("button", { name: copy.tryAgain }));
  await waitFor(() => {
    expect(server.sent(SEND)[1]).toMatchObject({ again: true, image: btoa("dots") });
  });
});

test.each([
  [new File(["x"], "a.gif", { type: "image/gif" }), words.wrongPicture],
  [
    new File([new Uint8Array(8 * 1024 * 1024 + 1)], "a.png", { type: "image/png" }),
    words.largePicture,
  ],
])("a picture that can't be used is explained", async (file, text) => {
  openChat();
  await field();
  const input = screen.getByLabelText<HTMLInputElement>(words.addPicture);
  const { fireEvent } = await import("@testing-library/react");
  fireEvent.change(input, { target: { files: [file] } });
  await screen.findByText(text);
});

test("nothing in an answer can run, load or open by itself", async () => {
  const trick =
    "<img src=x onerror=alert(1)> ![p](https://evil.example/p.png) " +
    "[your bank](https://evil.example/login) [run](javascript:alert(1)) <script>alert(1)</script>";
  chat.add("user", "Hello");
  chat.add("assistant", trick);
  const { user } = openChat();
  const link = await screen.findByRole("button", { name: "your bank" });
  expect(document.querySelectorAll(".chat img, .chat script, .chat a")).toHaveLength(0);
  expect(screen.queryByRole("button", { name: "run" })).toBeNull();
  await user.click(link);
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain("https://evil.example/login");
  const open = within(dialog).getByRole("link", { name: words.openLink });
  expect(open.getAttribute("href")).toBe("https://evil.example/login");
  expect(open.getAttribute("rel")).toBe("noreferrer");
});

test("copy takes the whole answer", async () => {
  chat.add("user", "Hello");
  chat.add("assistant", "Write **this**.");
  const { user } = openChat();
  await user.click(await screen.findByRole("button", { name: words.copy }));
  await screen.findByText(words.copied);
  expect(await navigator.clipboard.readText()).toBe("Write **this**.");
});

test("clearing the chat asks first", async () => {
  chat.add("user", "Hello");
  chat.add("assistant", "Hi.");
  const { server, user } = openChat({
    "DELETE /api/chats/1": () => {
      chat.messages = [];
      return chat.info;
    },
  });
  await user.click(await screen.findByRole("button", { name: words.clear }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: words.clear }));
  await waitFor(() => {
    expect(screen.queryByText("Hi.")).toBeNull();
  });
  expect(server.sent("DELETE /api/chats/1")).toHaveLength(1);
});

test("the window can stay on top, and opens the posting", async () => {
  const { server, user } = openChat({
    "POST /api/windows/chat/on-top": { opened: true },
    "POST /api/jobs/1/open": {},
  });
  const keep = await screen.findByRole<HTMLInputElement>("switch", { name: words.keepOnTop });
  expect(keep.checked).toBe(false);
  await user.click(keep);
  await waitFor(() => {
    expect(keep.checked).toBe(true);
  });
  expect(server.sent("POST /api/windows/chat/on-top")).toEqual([{ job_id: 1, on: true }]);
  await user.click(button(words.openPosting));
  expect(server.sent("POST /api/jobs/1/open")).toEqual([{ what: "posting" }]);
});

test("without a connection the old answers can still be read", async () => {
  chat.is_connected = false;
  chat.add("user", "Hello");
  chat.add("assistant", "Hi.");
  const { server, user } = openChat({ "GET /api/session": { ...session, helper_name: "Alex" } });
  await screen.findByText("Chat isn't connected. Ask Alex to check Settings.");
  expect(screen.getByText("Hi.")).toBeTruthy();
  await user.type(await field(), "And now?{Enter}");
  expect(server.sent(SEND)).toEqual([]);
  expect((await field()).value).toBe("And now?");
});

test("a wish changes the resume, and the exact change is shown with its reason", async () => {
  const { server, user } = openChat({
    "POST /api/jobs/1/open": {},
    "POST /api/chats/1/messages/2/undo": () => {
      chat.show({ ...CHANGE, undone: true, can_undo: false });
      return chat.info;
    },
  });
  await user.type(await field(), "Add that I trained 14 drivers{Enter}");
  await screen.findByText(words.writing);
  chat.say("I will add that.");
  chat.startChanging({ ...CHANGE, state: "working", changes: [], can_undo: false });
  await screen.findByText(words.changing);
  expect(screen.getByText(words.changes.working)).toBeTruthy();
  expect(screen.getAllByText("I will add that.")).toHaveLength(1);
  expect(button(words.stop)).toBeTruthy();
  await expectAccessible();

  chat.finishChanging(CHANGE);
  await screen.findByText(words.changes.done.resume);
  expect(screen.getByText("Trained 14 new drivers.")).toBeTruthy();
  expect(screen.getByText("You asked to add this.")).toBeTruthy();
  expect(screen.getByText(words.changes.savedAs(CHANGE.file_name ?? ""))).toBeTruthy();
  // A second answer would change the file a second time.
  expect(screen.queryByRole("button", { name: copy.tryAgain })).toBeNull();
  await expectAccessible();

  const card = within(screen.getByText(words.changes.done.resume).closest("li") as HTMLElement);
  await user.click(card.getByRole("button", { name: words.openResume }));
  expect(server.sent("POST /api/jobs/1/open")).toEqual([{ what: "resume" }]);
  await user.click(button(words.changes.undo));
  await screen.findByText(words.changes.undone);
  expect(server.sent("POST /api/chats/1/messages/2/undo")).toEqual([{ job_id: 1, kind: "resume" }]);
  expect(screen.queryByText("Trained 14 new drivers.")).toBeNull();
  expect(screen.queryByRole("button", { name: words.changes.undo })).toBeNull();
});

test("a change that did not work can be tried again without a new answer", async () => {
  chat.add("user", "Add that I trained 14 drivers");
  chat.add("assistant", "I will add that.", {
    changes: [
      { ...CHANGE, state: "failed", problem: "usage_exhausted", changes: [], can_undo: false },
    ],
  });
  const { server, user } = openChat({ "POST /api/chats/1/messages/2/again": () => chat.again() });
  await screen.findByText(words.changes.problems.usage_exhausted);
  await user.click(button(copy.tryAgain));
  await screen.findByText(words.changing);
  chat.finishChanging(CHANGE);
  await screen.findByText("Trained 14 new drivers.");
  expect(server.sent(SEND)).toEqual([]);
  expect(screen.queryByText(words.changes.problems.usage_exhausted)).toBeNull();
});

test("the card says what was not done and why the file is different", async () => {
  chat.add("user", "Say that I led 90 people");
  chat.add("assistant", "I will do that.", {
    changes: [
      {
        ...CHANGE,
        kind: "cover_letter",
        state: "nothing",
        changes: [],
        can_undo: false,
        not_done: ["The number 90 is not in your profile."],
      },
      { ...CHANGE, was_edited: true, put_back: true },
    ],
  });
  openChat();
  await screen.findByText(words.changes.nothing.cover_letter);
  expect(screen.getByText("The number 90 is not in your profile.")).toBeTruthy();
  expect(screen.getByText(words.changes.wasEdited)).toBeTruthy();
  expect(screen.getByText(words.changes.putBack)).toBeTruthy();
  await expectAccessible();
});

test("a first letter can be written, and a wish can be started with one press", async () => {
  chat.has_letter = false;
  const { server, user } = openChat();
  await screen.findByRole("button", { name: words.openResume });
  expect(screen.queryByRole("button", { name: words.openLetter })).toBeNull();
  await user.click(button("Add to my resume that ..."));
  expect((await field()).value).toBe("Add to my resume that ");
  expect(document.activeElement).toBe(await field());
  await user.click(button(words.writeLetter));
  await screen.findByText(words.writing);
  expect(server.sent(SEND)).toMatchObject([{ text: "Write a cover letter" }]);
});

test("a window that was closed in the middle shows how the change goes on", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  chat.add("user", "Add that I trained 14 drivers");
  chat.add("assistant", "I will add that.", {
    changes: [{ ...CHANGE, state: "working", changes: [], can_undo: false }],
  });
  chat.is_answering = true;
  openChat();
  await screen.findByText(words.changing);
  chat.show(CHANGE);
  chat.is_answering = false;
  await vi.advanceTimersByTimeAsync(2100);
  await screen.findByText("Trained 14 new drivers.");
  expect(screen.queryByText(words.changing)).toBeNull();
  vi.useRealTimers();
});
