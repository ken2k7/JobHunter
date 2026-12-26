import { cleanup, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import type { Schema } from "../api/client";
import { copy } from "../copy";
import { expectAccessible, openApp, problem } from "../test-tools";

const words = copy.excel;
const excel = (changes: Partial<Schema["ExcelInfo"]>): Schema["ExcelInfo"] => ({
  state: "ready",
  new_statuses: [],
  kept_copy: null,
  ...changes,
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("the jobs screen says when Excel is open, and when it is closed again", async () => {
  let state: "open" | "ready" = "open";
  const { server } = openApp("/jobs", { "GET /api/excel": () => excel({ state }) });
  expect(
    await screen.findByText("Excel is open. I'll update the file when you close it."),
  ).toBeTruthy();
  await expectAccessible();
  state = "ready";
  server.publish({ topic: "excel" });
  await waitFor(() => {
    expect(screen.queryByText(words.open)).toBeNull();
  });
});

test.each([
  [words.add, true],
  [words.refuse, false],
])("a new status from Excel: %s", async (button, add) => {
  const { server, user } = openApp("/jobs", {
    "GET /api/excel": excel({ new_statuses: ["Waiting"] }),
    "POST /api/excel/statuses": excel({}),
  });
  expect(await screen.findByText(words.newStatus("Waiting"))).toBeTruthy();
  await user.click(screen.getByRole("button", { name: button }));
  await waitFor(() => {
    expect(screen.queryByText(words.newStatus("Waiting"))).toBeNull();
  });
  expect(server.sent("POST /api/excel/statuses")).toEqual([{ label: "Waiting", add }]);
});

test("a status that can't be added explains why", async () => {
  const { user } = openApp("/jobs", {
    "GET /api/excel": excel({ new_statuses: ["Waiting"] }),
    "POST /api/excel/statuses": [409, problem("too_many", "There are enough statuses already.")],
  });
  await user.click(await screen.findByRole("button", { name: words.add }));
  expect(await screen.findByText("There are enough statuses already.")).toBeTruthy();
});

test("the tracker opens from Batches and files", async () => {
  const { server, user } = openApp("/batches", {
    "GET /api/files/tree": {
      batches: [{ batch_id: 1, name: "2026-12-26 Batch 01", files: [], jobs: [] }],
    },
    "GET /api/batches/1": [500, problem("unexpected", "Not now.")],
    "GET /api/excel": excel({ kept_copy: "Job Tracker (damaged 2026-12-26 0900).xlsx" }),
    "POST /api/excel/open": excel({}),
  });
  await user.click(await screen.findByRole("button", { name: words.openTracker }));
  expect(server.sent("POST /api/excel/open")).toHaveLength(1);
  expect(screen.getByText(/Job Tracker \(damaged/)).toBeTruthy();
});
