/** Renders the real app against a pretend server. */
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { createMemoryRouter } from "react-router";
import { expect, vi } from "vitest";

import type { AppEvent, Schema } from "./api/client";
import { App, routes } from "./App";
import { newQueryClient } from "./app/data";

export const session: Schema["SessionInfo"] = {
  version: "0.1.0",
  mode: "dad",
  sample_data: false,
  text_size: "large",
  helper_name: "",
  helper_state: "ready",
  helper_here: false,
  can_make_pdf: false,
  chat_ready: false,
  claude: null,
  has_window: true,
  setup_step: "welcome",
  setup_complete: true,
  space_needed_mb: 0,
  restored_from: null,
  update: null,
};

export const dataInfo: Schema["DataInfo"] = {
  files_folder: "C:\\Users\\Sam\\Documents\\Job Helper",
  last_backup_at: "2026-12-20T08:00:00+03:00",
  jobs: 12,
  chats: 2,
  questions: 5,
  files: 40,
  shared_files: 3,
  shared_folder_found: true,
};

export const settings: Schema["SettingsInfo"] = {
  text_size: "large",
  helper_name: "",
  files_folder: "C:\\Users\\Sam\\Documents\\Job Helper",
  connection: {
    state: "ready",
    folder: "D:\\Shared",
    folder_works: true,
    folder_known: true,
    can_change: true,
  },
  chat: {
    model: "gemini-4-hydrogen",
    models: ["gemini-4-hydrogen", "gemini-3.5-flash-lite"],
    key_saved: true,
  },
};

export const spend: Schema["SpendInfo"] = {
  state: "ok",
  is_free: false,
  used_qar: 1.25,
  warning_qar: 15,
  stop_qar: 20,
  questions: 9,
  input_tokens: 21000,
  output_tokens: 3000,
  starts_again_on: "2027-01-01",
};

export const statuses: Schema["Status"][] = (
  [
    ["to_apply", "To apply", "blue"],
    ["applying", "Applying", "amber"],
    ["applied", "Applied", "teal"],
    ["interview", "Interview", "purple"],
    ["closed", "Closed", "grey"],
  ] as const
).map(([id, label, color]) => ({
  id,
  label,
  color,
  is_builtin: true,
  is_archived: false,
  job_count: 0,
}));

export const problem = (
  code: string,
  message: string,
  fields: Schema["FieldProblem"][] = [],
  retryable = false,
) => ({ error: { code, message, retryable, fields } });

type Call = { method: string; path: string; body: unknown };
/** An answer, or a function that makes one. ``[status, body]`` gives a failure. */
type Reply = object | [number, object] | ((call: Call) => object | [number, object]);

export class PretendServer {
  readonly calls: Call[] = [];
  private stream: ReadableStreamDefaultController<Uint8Array> | null = null;

  constructor(readonly replies: Record<string, Reply>) {
    vi.stubGlobal("fetch", (path: string, init: RequestInit) => this.answer(path, init));
  }

  sent(address: string): unknown[] {
    return this.calls.filter((c) => `${c.method} ${c.path}` === address).map((c) => c.body);
  }

  publish(event: AppEvent): void {
    this.stream?.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
  }

  private answer(path: string, init: RequestInit): Promise<Response> {
    if (path === "/api/events") {
      const body = new ReadableStream<Uint8Array>({
        start: (controller) => {
          this.stream = controller;
        },
      });
      return Promise.resolve(new Response(body));
    }
    const text = typeof init.body === "string" ? init.body : null;
    const call = {
      method: init.method ?? "GET",
      path,
      body: text && (JSON.parse(text) as unknown),
    };
    this.calls.push(call);
    const reply = this.replies[`${call.method} ${path.replace(/\?.*/, "")}`];
    if (!reply) {
      throw new Error(`The test has no answer for ${call.method} ${path}`);
    }
    const made = typeof reply === "function" ? (reply as (c: Call) => object)(call) : reply;
    if (made instanceof Response) {
      return Promise.resolve(made);
    }
    const [status, body] = Array.isArray(made) ? (made as [number, object]) : [200, made];
    return Promise.resolve(new Response(JSON.stringify(body), { status }));
  }
}

export function openApp(path: string, replies: Record<string, Reply> = {}) {
  const server = new PretendServer({
    "GET /api/session": session,
    "GET /api/settings": settings,
    "GET /api/batches": { batches: [], seen_batch: 0 },
    "GET /api/jobs": { jobs: [], matching: 0, next_offset: null, counts: {} },
    "GET /api/statuses": { statuses },
    "GET /api/spend": spend,
    "GET /api/data": dataInfo,
    "GET /api/excel": { state: "ready", new_statuses: [], kept_copy: null },
    ...replies,
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(<App router={router} client={newQueryClient()} />);
  return { server, router, user: userEvent.setup() };
}

/** Labels, roles and headings. Colours are checked in tokens.test.ts. */
export async function expectAccessible(): Promise<void> {
  const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false } } });
  expect(result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(" ")}`)).toEqual(
    [],
  );
}
