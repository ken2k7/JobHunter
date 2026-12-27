/** Answers like the real server: it keeps the jobs, their versions and their history. */
import type { Schema } from "../../api/client";
import { problem } from "../../test-tools";
import { batch, jobs as samples } from "../sample-answers";

type Row = Schema["JobRow"];
type Details = Schema["JobDetails"];
type Event = Schema["JobEvent"];
type Call = { method: string; path: string; body: unknown };

export class PretendJobs {
  readonly all = new Map<number, Details>();
  /** Every question about the list, as the part after "?". */
  readonly asked: URLSearchParams[] = [];
  pageSize = Infinity;

  constructor(rows: Row[] = Object.values(samples)) {
    for (const row of rows) {
      this.all.set(row.id, {
        ...row,
        note: "",
        posting_url: `https://example.com/jobs/${String(row.id)}`,
        source: "indeed",
        posted_on: "2026-12-20",
        closes_on: null,
        salary_text: null,
        posting_text: "Lead a shift team.\n\nForklift licence needed.",
        verification: {
          state: row.is_verified ? "confirmed_open" : "unverified",
          checked_at: new Date().toISOString(),
          evidence: "An apply button is on the page",
        },
        fit: {
          score: 80,
          label: row.fit_label,
          reasons: ["You led a team of 18"],
          gaps: ["No fleet software named"],
          check_first: ["Ask if weekend shifts are needed"],
        },
        notes: {
          company: "Runs warehouses in Doha.",
          position: "Leads one shift.",
          sources: [{ title: "Company website", url: "https://example.com/about" }],
        },
        resume_changes: [
          {
            kind: "moved",
            what: "Moved this to the top of your summary",
            before: [],
            after: ["Experienced in leading shift teams."],
            why: "The posting puts shift leadership first.",
            requirement: "Five years with shift teams",
          },
          {
            kind: "reworded",
            what: "Reworded a point in Operations Supervisor at Example Freight Co",
            before: ["Supervised a team of 18 across two shifts."],
            after: ["Supervised 18 staff across two shifts."],
            why: null,
            requirement: null,
          },
        ],
        are_changes_known: true,
        has_left_out_lines: false,
        cover_letter: "Dear Hiring Manager,\n\nI led a team of 18.",
        files_state: "pending",
        resume_path: null,
        cover_letter_path: null,
        found_at: "2026-12-26T08:00:00Z",
        events: [this.event("created", null, "to_apply")],
      });
    }
  }

  private event(kind: Event["kind"], old_value: string | null, new_value: string | null): Event {
    return { kind, old_value, new_value, origin: "app", created_at: "2026-12-26T08:00:00Z" };
  }

  job(id: number): Details {
    const job = this.all.get(id);
    if (!job) {
      throw new Error(`There is no job ${String(id)}`);
    }
    return job;
  }

  counts(): Record<string, number> {
    const counts: Record<string, number> = {};
    for (const job of this.all.values()) {
      counts[job.status_id] = (counts[job.status_id] ?? 0) + 1;
    }
    return counts;
  }

  /** A change from this app, or from Excel when ``seen`` is left out. */
  change(id: number, fields: Partial<Details>, seen?: string): object | [number, object] {
    const job = this.job(id);
    if (seen !== undefined && seen !== job.updated_at) {
      const error = problem("changed", "This job was changed somewhere else.").error;
      return [409, { error: { ...error, latest: job } }];
    }
    const next = { ...job, ...fields, updated_at: `${job.updated_at}+` };
    if (fields.status_id && fields.status_id !== job.status_id) {
      if (fields.status_id === "applied" && !next.applied_on) {
        next.applied_on = "2026-12-26";
      }
      next.events = [this.event("status", job.status_id, fields.status_id), ...job.events];
    }
    this.all.set(id, next);
    return { job: next, counts: this.counts() };
  }

  /** The server has made the files. */
  makeFiles(id: number): void {
    const resume_path = "C:\\Job Helper\\Resume - Sam Rivera - Example Logistics.docx";
    this.all.set(id, { ...this.job(id), files_state: "ready", resume_path });
  }

  private opened(id: number, what: string): object | [number, object] {
    const job = this.job(id);
    if (job.files_state !== "ready") {
      return [409, problem("files_not_ready", "The files for this job have not been made yet.")];
    }
    if (what === "resume") {
      this.all.set(id, {
        ...job,
        events: [this.event("opened_resume", null, null), ...job.events],
      });
    }
    return { job: this.job(id), counts: this.counts() };
  }

  private list(path: string): Schema["JobList"] {
    const query = new URLSearchParams(path.split("?")[1]);
    this.asked.push(query);
    const fits = (job: Row) =>
      `${job.title} ${job.company}`
        .toLowerCase()
        .includes((query.get("search") ?? "").toLowerCase()) &&
      [query.get("status"), job.status_id].includes(query.get("status") ? job.status_id : null) &&
      (!query.get("status") || query.get("status") === job.status_id) &&
      (!query.get("match") || query.get("match") === job.fit_label);
    const found = [...this.all.values()].filter(fits);
    const start = Number(query.get("offset"));
    const end = Math.min(start + this.pageSize, found.length);
    return {
      jobs: found.slice(start, end),
      matching: found.length,
      next_offset: end < found.length ? end : null,
      counts: this.counts(),
    };
  }

  replies() {
    const answers: Record<string, object | ((call: Call) => object | [number, object])> = {
      "GET /api/batches": {
        batches: [{ ...batch, outcome: "ready", job_count: this.all.size }],
        seen_batch: 1,
      },
      "GET /api/jobs": (call: Call) => this.list(call.path),
    };
    for (const id of this.all.keys()) {
      const address = `/api/jobs/${String(id)}`;
      answers[`GET ${address}`] = () => this.job(id);
      answers[`PATCH ${address}`] = ({ body }: Call) => {
        const { updated_at, ...fields } = body as Partial<Details> & { updated_at: string };
        return this.change(id, fields, updated_at);
      };
      answers[`POST ${address}/open`] = ({ body }: Call) => {
        const { what } = body as { what: string };
        if (what === "posting") {
          const isNew = this.job(id).status_id === "to_apply";
          return this.change(id, isNew ? { status_id: "applying" } : {});
        }
        return this.opened(id, what);
      };
      answers[`POST ${address}/pdf`] = ({ body }: Call) =>
        this.opened(id, (body as { what: string }).what);
      answers[`POST ${address}/put-back`] = () =>
        this.change(id, { resume_changes: [], has_left_out_lines: false });
    }
    return answers;
  }
}
