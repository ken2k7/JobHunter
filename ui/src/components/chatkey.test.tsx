import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { copy } from "../copy";
import { expectAccessible, openApp, session, settings } from "../test-tools";

const words = copy.chatKey;
const TEST = "POST /api/settings/test-connections";
const withKey = (key_saved: boolean) => ({ ...settings, chat: { ...settings.chat, key_saved } });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("a key is saved, tested and never shown", async () => {
  const { server, user } = openApp("/settings", {
    "GET /api/settings": withKey(false),
    "POST /api/settings/gemini-key": withKey(true),
    [TEST]: { exchange: null, chat: { ready: true, code: null, model_missing: false, models: [] } },
  });
  const field = await screen.findByLabelText<HTMLInputElement>(words.key);
  expect(field.type).toBe("password");
  expect(screen.getByText(/people may read them/)).toBeTruthy();
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: words.save }));
  expect(server.sent("POST /api/settings/gemini-key")).toEqual([]);
  await user.type(field, "  pretend-key-0123456789  ");
  await user.click(screen.getByRole("button", { name: words.save }));
  expect(await screen.findByText(words.works)).toBeTruthy();
  expect(server.sent("POST /api/settings/gemini-key")).toEqual([{ key: "pretend-key-0123456789" }]);
  expect(screen.queryByLabelText(words.key)).toBeNull();
  expect(document.body.innerHTML).not.toContain("pretend-key");
  await expectAccessible();
});

test.each([
  [{ code: "not_signed_in" }, words.problems.not_signed_in],
  [{ code: "network" }, words.problems.network],
  [{ code: "unknown" }, words.problems.other],
  [
    { code: "unknown", model_missing: true, models: ["gemini-3.5-flash-lite"] },
    words.model(["gemini-3.5-flash-lite"]),
  ],
  [{ code: "unknown", model_missing: true, models: [] }, words.model([])],
])("each problem says what to do: %o", async (chat, text) => {
  const { user } = openApp("/settings", {
    [TEST]: { exchange: null, chat: { ready: false, ...chat } },
  });
  await user.click(await screen.findByRole("button", { name: words.test }));
  expect(await screen.findByText(String(text))).toBeTruthy();
});

test("changing or removing the key asks first", async () => {
  const { server, user } = openApp("/settings", {
    "DELETE /api/settings/gemini-key": withKey(false),
  });
  await user.click(await screen.findByRole("button", { name: words.change }));
  await user.click(
    within(await screen.findByRole("dialog")).getByRole("button", { name: words.change }),
  );
  expect(await screen.findByLabelText(words.key)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: words.keep }));
  await user.click(screen.getByRole("button", { name: words.remove }));
  const dialog = await screen.findByRole("dialog");
  expect(server.sent("DELETE /api/settings/gemini-key")).toEqual([]);
  await user.click(within(dialog).getByRole("button", { name: words.remove }));
  await waitFor(() => {
    expect(server.sent("DELETE /api/settings/gemini-key")).toHaveLength(1);
  });
  expect(await screen.findByLabelText(words.key)).toBeTruthy();
});

test("sample data needs no key", async () => {
  openApp("/settings", { "GET /api/session": { ...session, sample_data: true } });
  expect(await screen.findByText(words.sample)).toBeTruthy();
  expect(screen.queryByLabelText(words.key)).toBeNull();
});

test("the setup step can be skipped until the chat is connected", async () => {
  const atChat = { ...session, setup_complete: false, setup_step: "chat" as const };
  openApp("/setup", { "GET /api/session": atChat, "GET /api/settings": withKey(false) });
  expect(await screen.findByRole("button", { name: copy.setup.chat.skip })).toBeTruthy();
  expect(await screen.findByLabelText(words.key)).toBeTruthy();
  await expectAccessible();
  cleanup();
  openApp("/setup", { "GET /api/session": { ...atChat, chat_ready: true } });
  expect(await screen.findByRole("button", { name: copy.setup.next })).toBeTruthy();
});
