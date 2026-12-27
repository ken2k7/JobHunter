/** Answers of the pretend server that several tests share. */
import type { Schema } from "../api/client";

export const profile: Schema["Profile"] = {
  schema_version: 1,
  headline: "Operations supervisor",
  summary_facts: [{ id: "S1", text: "12 years in warehouse operations" }],
  experience: [
    {
      id: "E1",
      employer: "Example Freight Co",
      title: "Operations Supervisor",
      location: "Doha, Qatar",
      start: "2019-03",
      end: null,
      bullets: [
        { id: "E1B1", text: "Supervised a team of 18" },
        { id: "E1B2", text: "Reduced late dispatches by 22%" },
      ],
    },
  ],
  education: [],
  skills: [{ id: "K1", name: "Inventory management", aliases: ["stock control", "stores"] }],
  certifications: [],
  languages: [{ id: "L1", name: "English", level: "Fluent" }],
};

export const request: Schema["RequestInfo"] = {
  id: "11111111-1111-4111-8111-111111111111",
  type: "profile",
  state: "queued",
  active: true,
  message: "",
  stage_number: null,
  stage_count: null,
  counts: { found: 0, unique: 0, open: 0, selected: 0 },
  warnings: [],
  error_code: null,
  error_message: null,
  created_at: "2026-12-25T10:00:00Z",
  started_at: null,
  finished_at: null,
};

export const noProfile: Schema["ProfileInfo"] = {
  resume: null,
  draft: null,
  approved: null,
  questions: [],
  request: null,
  layout: null,
};

export const batch: Schema["BatchInfo"] = {
  id: 1,
  local_date: "2026-12-25",
  day_number: 1,
  created_at: "2026-12-25T10:00:00Z",
  instructions: "",
  outcome: "running",
  job_count: 0,
  websites_failed: false,
  request: { ...request, type: "batch" },
};

const [supervisor, manager, coordinator] = [
  ["Operations Supervisor", "Example Logistics", "strong"],
  ["Warehouse Manager", "Sample Stores", "good"],
  ["Fleet Coordinator", "Demo Delivery Co", "stretch"],
].map(([title, company, fit_label], index): Schema["JobRow"] => ({
  id: index + 1,
  batch_id: 1,
  title: title ?? "",
  company: company ?? "",
  location: "Doha, Qatar",
  fit_label: fit_label as "strong",
  is_verified: true,
  status_id: "to_apply",
  applied_on: null,
  follow_up_on: null,
  updated_at: "2026-12-26T09:00:00Z",
})) as [Schema["JobRow"], Schema["JobRow"], Schema["JobRow"]];

export const jobs = { supervisor, manager, coordinator };
