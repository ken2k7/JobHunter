import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import type { Schema } from "../../api/client";
import { copy } from "../../copy";
import { expectAccessible, openApp, problem } from "../../test-tools";
import { noProfile, profile, request } from "../sample-answers";

const words = copy.lookingFor;
const companies = copy.companies;
const SAVE = "PUT /api/preferences";

const preferences: Schema["Preferences"] = {
  target_roles: ["Operations Supervisor"],
  locations: [{ country: "Qatar", cities: ["Doha", "Al Wakrah"] }],
  open_to_relocation: false,
  work_types: ["full_time"],
  remote: "any",
  minimum_salary: { amount: null, currency: "QAR", period: "month" },
  work_authorization: "",
  avoid_companies: [],
  avoid_keywords: [],
  must_have: [],
  posted_within_days: 30,
  batch_size: 10,
};
const logistics: Schema["Employer"] = {
  id: "emp_1",
  name: "Example Logistics",
  website: "https://example.com",
  careers_url: "https://example.com/careers",
  country: "Qatar",
  why: "Runs warehouses in Doha",
  source: "ai",
  adapter: null,
  adapter_config: {},
  enabled: true,
  last_checked_at: null,
  last_result: null,
};
const approved = {
  ...noProfile,
  approved: { version: 1, data: profile, approved_at: "2026-12-25T11:00:00Z" },
};
const list = (...employers: Schema["Employer"][]): Schema["EmployersInfo"] => ({
  employers,
  request: null,
});

// --- What Dad is looking for ---

test("nothing is saved until there is a job title and a country", async () => {
  const { server, user } = openApp("/profile/looking-for", {
    "GET /api/preferences": { preferences: null },
    [SAVE]: ({ body }: { body: unknown }) => ({ preferences: body }),
  });
  await screen.findByText(words.needed);
  await expectAccessible();
  await user.type(screen.getByLabelText(words.role), "Operations Supervisor{Enter}");
  expect(document.activeElement).toBe(screen.getByLabelText(words.role));
  await user.type(screen.getByLabelText(words.cities), "Doha, Al Wakrah,");
  expect(server.sent(SAVE)).toEqual([]);
  await user.type(screen.getByLabelText(words.country), "Qatar");
  expect(screen.queryByText(words.needed)).toBeNull();
  await screen.findByText(copy.saved, {}, { timeout: 3000 });
  expect(server.sent(SAVE)).toEqual([preferences]);
});

test("saved choices are shown, and each kind of control changes them", async () => {
  const { server, user } = openApp("/profile/looking-for", {
    "GET /api/preferences": { preferences },
    [SAVE]: ({ body }: { body: unknown }) => ({ preferences: body }),
  });
  const cities = await screen.findByLabelText<HTMLInputElement>(words.cities);
  expect(cities.value).toBe("Doha, Al Wakrah");
  await user.click(screen.getByLabelText(words.relocation));
  await user.click(screen.getByLabelText(words.workTypeNames.contract));
  await user.click(screen.getByLabelText(words.remoteNames.hybrid));
  await user.type(screen.getByLabelText(words.amount), "9000");
  await user.selectOptions(screen.getByLabelText(words.period), words.periods.year);
  await user.type(screen.getByLabelText(words.company), "Old Company");
  await user.click(screen.getByRole("button", { name: words.addCompany }));
  await user.click(screen.getByText(words.more));
  await user.click(screen.getByLabelText(words.jobs(5)));
  await waitFor(
    () => {
      expect(server.sent(SAVE).at(-1)).toEqual({
        ...preferences,
        open_to_relocation: true,
        work_types: ["full_time", "contract"],
        remote: "hybrid",
        minimum_salary: { amount: 9000, currency: "QAR", period: "year" },
        avoid_companies: ["Old Company"],
        batch_size: 5,
      });
    },
    { timeout: 3000 },
  );
  await expectAccessible();
});

test("the same word is added once, and removing the last job title stops saving", async () => {
  const { server, user } = openApp("/profile/looking-for", {
    "GET /api/preferences": { preferences },
    [SAVE]: ({ body }: { body: unknown }) => ({ preferences: body }),
  });
  const role = await screen.findByLabelText<HTMLInputElement>(words.role);
  await user.type(role, "operations supervisor{Enter}");
  expect(role.value).toBe("");
  const remove = copy.profile.remove("Operations Supervisor");
  await user.click(screen.getByRole("button", { name: remove }));
  await screen.findByText(words.needed);
  expect(document.activeElement).toBe(role);
  await user.click(screen.getByRole("link", { name: copy.profile.contact }));
  expect(server.sent(SAVE)).toEqual([]);
});

test("a detail that must stay private is marked beside its field", async () => {
  const { user } = openApp("/profile/looking-for", {
    "GET /api/preferences": { preferences },
    [SAVE]: [
      422,
      problem("contact_details_found", "Please check the marked details.", [
        { path: "work_authorization", problem: "phone" },
      ]),
    ],
  });
  const field = await screen.findByLabelText(words.authorization);
  await user.type(field, "Call me");
  await screen.findByText(copy.problems.phone ?? "", {}, { timeout: 3000 });
  expect(field.getAttribute("aria-invalid")).toBe("true");
});

// --- Companies to check ---

test("companies can be added, turned off, corrected and removed", async () => {
  const address = "/api/employers/emp_1";
  let info = list(logistics);
  const { server, user } = openApp("/profile/companies", {
    "GET /api/profile": approved,
    "GET /api/preferences": { preferences },
    "GET /api/employers": () => info,
    "POST /api/employers": () =>
      (info = list(logistics, { ...logistics, id: "emp_2", name: "Sample Stores" })),
    [`PATCH ${address}`]: ({ body }: { body: unknown }) =>
      (info = list({ ...logistics, ...(body as object) })),
    [`DELETE ${address}`]: () => (info = list()),
  });
  await screen.findByText(companies.count(1, 1));
  await expectAccessible();

  await user.click(screen.getByRole("button", { name: companies.add }));
  expect(document.activeElement).toBe(screen.getByLabelText(companies.name));
  await user.type(screen.getByLabelText(companies.name), "Sample Stores");
  await user.type(screen.getByLabelText(companies.careers), "stores.example/jobs{Enter}");
  await screen.findByText(companies.count(2, 2));
  expect(server.sent("POST /api/employers")).toEqual([
    { name: "Sample Stores", careers_url: "stores.example/jobs" },
  ]);
  expect(document.activeElement).toBe(screen.getByRole("button", { name: companies.add }));

  await user.click(screen.getByRole("checkbox", { name: companies.checkName(logistics.name) }));
  await screen.findByText(companies.count(0, 1));

  await user.click(screen.getByRole("button", { name: companies.editName(logistics.name) }));
  const name = screen.getByLabelText<HTMLInputElement>(companies.name);
  await user.clear(name);
  await user.type(name, "Example Group");
  await user.click(screen.getByRole("button", { name: companies.save }));
  const edit = await screen.findByRole("button", { name: companies.editName("Example Group") });
  expect(document.activeElement).toBe(edit);

  await user.click(screen.getByRole("button", { name: copy.profile.remove("Example Group") }));
  const dialog = await screen.findByRole("dialog", {
    name: companies.removeTitle("Example Group"),
  });
  expect(server.sent(`DELETE ${address}`)).toEqual([]);
  await user.click(within(dialog).getByRole("button", { name: companies.remove }));
  const empty = await screen.findByText(companies.empty);
  await waitFor(() => {
    expect(document.activeElement).toBe(empty);
  });
});

test("a wrong web address keeps the form open with the problem beside it", async () => {
  const { user } = openApp("/profile/companies", {
    "GET /api/profile": approved,
    "GET /api/preferences": { preferences },
    "GET /api/employers": list(),
    "POST /api/employers": [
      422,
      problem("invalid_input", "This web address doesn't look right.", [
        { path: "careers_url", problem: "not_a_link" },
      ]),
    ],
  });
  await user.click(await screen.findByRole("button", { name: companies.add }));
  await user.type(screen.getByLabelText(companies.name), "Sample Stores");
  await user.type(screen.getByLabelText(companies.careers), "no address{Enter}");
  await screen.findByText(copy.problems.not_a_link ?? "");
  expect(screen.getByLabelText(companies.careers).getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByLabelText<HTMLInputElement>(companies.name).value).toBe("Sample Stores");
});

test("a website that needs Dad is marked, and its link opens outside the app", async () => {
  openApp("/profile/companies", {
    "GET /api/profile": approved,
    "GET /api/preferences": { preferences },
    "GET /api/employers": list(
      { ...logistics, last_result: "needs_manual_check" },
      { ...logistics, id: "emp_2", name: "Sample Stores", careers_url: null },
    ),
  });
  await screen.findByText(companies.manual);
  const link = screen.getByRole("link", { name: companies.openName(logistics.name) });
  expect(link.getAttribute("href")).toBe("https://example.com/careers");
  expect(link.getAttribute("target")).toBe("_blank");
  const site = screen.getByRole("link", { name: companies.openSiteName("Sample Stores") });
  expect(site.getAttribute("href")).toBe("https://example.com");
});

test("companies are found with the profile, and the list appears by itself", async () => {
  let info = list();
  const { server, user } = openApp("/profile/companies", {
    "GET /api/profile": approved,
    "GET /api/preferences": { preferences },
    "GET /api/employers": () => info,
    "POST /api/employers/find": () =>
      (info = { employers: [], request: { ...request, type: "employer_list" } }),
  });
  await user.click(await screen.findByRole("button", { name: companies.find }));
  await screen.findByRole("heading", { name: companies.findingTitle });
  expect(screen.queryByRole("button", { name: companies.find })).toBeNull();
  await expectAccessible();
  info = list(logistics);
  server.publish({ topic: "employers", path: null });
  await screen.findByRole("heading", { name: logistics.name });
  await screen.findByRole("button", { name: companies.findMore });
});

test("finding companies says what is missing first", async () => {
  const { server, user } = openApp("/profile/companies", {
    "GET /api/profile": noProfile,
    "GET /api/preferences": { preferences: null },
    "GET /api/employers": list(),
  });
  await screen.findByText(companies.needsProfile);
  const find = screen.getByRole("button", { name: companies.find });
  expect(find.getAttribute("aria-disabled")).toBe("true");
  await user.click(find);
  expect(server.sent("POST /api/employers/find")).toEqual([]);
});
