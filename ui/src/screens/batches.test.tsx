import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import type { Schema } from "../api/client";
import { copy } from "../copy";
import { expectAccessible, openApp, problem } from "../test-tools";
import { batch } from "./sample-answers";

const words = copy.batches;
const FIRST = "01 - Example Logistics - Operations Supervisor";
const RESUME = "Resume - Sam Rivera - Example Logistics.docx";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function tree(resumeExists = true): Schema["FileTree"] {
  return {
    batches: [
      {
        batch_id: 2,
        name: "2026-12-26 Batch 01",
        files: [{ id: 9, kind: "batch_summary", name: "Batch summary.docx", exists: true }],
        jobs: [
          {
            job_id: 1,
            title: "Operations Supervisor",
            company: "Example Logistics",
            name: FIRST,
            files: [
              { id: 1, kind: "resume", name: RESUME, exists: resumeExists },
              { id: 2, kind: "notes", name: "Notes.docx", exists: true },
            ],
          },
        ],
      },
      { batch_id: 1, name: "2026-12-25 Batch 01", files: [], jobs: [] },
    ],
  };
}

const details: Schema["BatchDetails"] = {
  batch: { ...batch, id: 2, outcome: "few", job_count: 1, instructions: "Only day shifts" },
  jobs: [
    {
      id: 1,
      title: "Operations Supervisor",
      company: "Example Logistics",
      fit_label: "strong",
      reason: "You led a team of 18",
      is_verified: false,
    },
  ],
  wanted: 10,
  summary: "I found 1 job for you. I left out jobs that didn't fit well enough.",
  counts: { found: 5, unique: 4, open: 3, selected: 1, removed: { weak_match: 2 } },
  searches: ["Operations Supervisor in Doha"],
  failed_sources: [{ source: "Indeed", reason: "The website did not answer" }],
  warnings: ["The resume for Example Logistics keeps your own words in 2 lines."],
};

const folder = (name: string) => screen.findByRole("link", { name });

test("the newest batch opens with its summary", async () => {
  openApp("/batches", { "GET /api/files/tree": tree(), "GET /api/batches/2": details });
  const page = within(await screen.findByRole("region", { name: "2026-12-26 Batch 01" }));
  expect(await page.findByText(details.summary)).toBeTruthy();
  expect(page.getByText(copy.search.asked("Only day shifts"))).toBeTruthy();
  expect(page.getByText("Indeed: The website did not answer")).toBeTruthy();
  expect(page.getByText(details.warnings[0] ?? "")).toBeTruthy();
  expect(page.getByText(words.searches(1))).toBeTruthy();
  const job = page.getByRole("link", { name: "Operations Supervisor, Example Logistics" });
  expect(job.closest("li")?.textContent).toContain("You led a team of 18");
  expect(job.closest("li")?.textContent).toContain(copy.jobs.checkOpen);
  await expectAccessible();
});

test("the files of a job open, or show in their folder", async () => {
  const { server, user } = openApp("/batches", {
    "GET /api/files/tree": tree(),
    "GET /api/batches/2": details,
    "POST /api/files/1/open": tree(),
  });
  await user.click(await folder(FIRST));
  await user.click(screen.getByRole("button", { name: words.named(words.open, RESUME) }));
  await user.click(screen.getByRole("button", { name: words.named(words.showInFolder, RESUME) }));
  await waitFor(() => {
    expect(server.sent("POST /api/files/1/open")).toEqual([{ what: "file" }, { what: "folder" }]);
  });
  await expectAccessible();
});

test("a missing file can be made again", async () => {
  const { user } = openApp("/batches/2/1", {
    "GET /api/files/tree": tree(false),
    "GET /api/batches/2": details,
    "POST /api/files/1/create": tree(),
  });
  expect(await screen.findByText(words.missing)).toBeTruthy();
  expect(screen.queryByRole("button", { name: words.named(words.open, RESUME) })).toBeNull();
  await user.click(screen.getByRole("button", { name: words.named(words.create, RESUME) }));
  expect(await screen.findByText(words.created)).toBeTruthy();
  expect(screen.queryByText(words.missing)).toBeNull();
});

test("a file that has just gone is marked", async () => {
  let isThere = true;
  const { user } = openApp("/batches/2/1", {
    "GET /api/files/tree": () => tree(isThere),
    "GET /api/batches/2": details,
    "POST /api/files/1/open": [404, problem("file_missing", words.missing)],
  });
  const open = await screen.findByRole("button", { name: words.named(words.open, RESUME) });
  isThere = false;
  await user.click(open);
  expect(
    await screen.findByRole("button", { name: words.named(words.create, RESUME) }),
  ).toBeTruthy();
});

test("a search without jobs says what happened", async () => {
  openApp("/batches/1", {
    "GET /api/files/tree": tree(),
    "GET /api/batches/1": {
      ...details,
      batch: { ...batch, outcome: "failed" },
      jobs: [],
      summary: "",
      searches: [],
      failed_sources: [],
      warnings: [],
    },
  });
  expect(await screen.findByText(copy.search.failed)).toBeTruthy();
});

test("before the first search the screen explains itself", async () => {
  openApp("/batches", { "GET /api/files/tree": { batches: [] } });
  expect(await screen.findByText(words.empty)).toBeTruthy();
});
