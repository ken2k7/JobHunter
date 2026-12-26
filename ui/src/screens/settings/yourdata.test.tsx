import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { copy } from "../../copy";
import { dataInfo, expectAccessible, openApp, problem, session } from "../../test-tools";

const words = copy.data;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("everything that goes is listed, and a tick is needed", async () => {
  const { server, user } = openApp("/settings", { "POST /api/data/delete-all": { ok: true } });
  await user.click(await screen.findByRole("button", { name: words.all.button }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText(words.all.records(12))).toBeTruthy();
  expect(within(dialog).getByText(/40 files in C:/)).toBeTruthy();
  expect(within(dialog).getByText(words.all.key)).toBeTruthy();
  expect(within(dialog).getByText(words.all.shared(3))).toBeTruthy();
  expect(within(dialog).getByText(words.all.ai)).toBeTruthy();
  await expectAccessible();
  const remove = within(dialog).getByRole("button", { name: words.all.button });
  await user.click(remove);
  expect(server.sent("POST /api/data/delete-all")).toEqual([]);
  await user.click(within(dialog).getByRole("checkbox", { name: words.all.confirm }));
  await user.click(remove);
  expect(await screen.findByText(words.all.closing)).toBeTruthy();
  expect(server.sent("POST /api/data/delete-all")).toEqual([{ delete_everything: true }]);
});

test("a shared folder that is away is said", async () => {
  const { user } = openApp("/settings", {
    "GET /api/data": { ...dataInfo, shared_folder_found: false, shared_files: 0 },
  });
  await user.click(await screen.findByRole("button", { name: words.all.button }));
  expect(await screen.findByText(words.all.sharedMissing)).toBeTruthy();
});

test("chats are deleted after a question", async () => {
  let info = dataInfo;
  const { server, user } = openApp("/settings", {
    "GET /api/data": () => info,
    "DELETE /api/chats": () => (info = { ...dataInfo, chats: 0, questions: 0 }),
  });
  expect(await screen.findByText("5 questions about 2 jobs")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: words.chats.button }));
  const dialog = await screen.findByRole("dialog");
  expect(server.sent("DELETE /api/chats")).toEqual([]);
  await user.click(within(dialog).getByRole("button", { name: words.chats.button }));
  expect(await screen.findByText(words.chats.done)).toBeTruthy();
});

test("the problem report can be read before it is sent", async () => {
  const { user } = openApp("/settings", {
    "POST /api/support/report": { name: "Problem report.txt", text: "Version: 0.1.0" },
  });
  await user.click(await screen.findByRole("button", { name: words.report.make }));
  expect(await screen.findByText(words.report.made("Problem report.txt"))).toBeTruthy();
  await user.click(screen.getByText(words.report.show));
  expect(screen.getByText("Version: 0.1.0")).toBeTruthy();
  await expectAccessible();
});

test("backups are shown and their folder opens", async () => {
  const { server, user } = openApp("/settings", { "POST /api/data/open": { ok: true } });
  expect(await screen.findByText(/^Last backup: 20 Dec/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: words.openBackups }));
  await waitFor(() => {
    expect(server.sent("POST /api/data/open")).toEqual([{ what: "backups" }]);
  });
});

test("a repair and a full laptop are explained on every screen", async () => {
  let now = {
    ...session,
    space_needed_mb: 380,
    restored_from: "2026-12-20T08:30:00+03:00" as string | null,
  };
  const { server, user } = openApp("/jobs", {
    "GET /api/session": () => now,
    "PUT /api/settings": () => {
      now = { ...now, restored_from: null };
      return {};
    },
  });
  expect(await screen.findByText(words.space(380))).toBeTruthy();
  expect(screen.getByText(/I used the backup from 20 Dec/)).toBeTruthy();
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: words.ok }));
  await waitFor(() => {
    expect(screen.queryByText(/I used the backup/)).toBeNull();
  });
  expect(server.sent("PUT /api/settings")).toEqual([{ restored_from: "" }]);
});

test("an error leaves everything as it was", async () => {
  const { user } = openApp("/settings", {
    "POST /api/data/delete-all": [409, problem("key_not_deleted", "The key could not be removed.")],
  });
  await user.click(await screen.findByRole("button", { name: words.all.button }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("checkbox", { name: words.all.confirm }));
  await user.click(within(dialog).getByRole("button", { name: words.all.button }));
  expect(await screen.findByText("The key could not be removed.")).toBeTruthy();
});
