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

/** A pretend chat of job 1. Each question gets the next answer, one piece at a time. */
class PretendChat {
  messages: Message[] = [];
  is_connected = true;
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
      is_answering: false,
      messages: this.messages,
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
