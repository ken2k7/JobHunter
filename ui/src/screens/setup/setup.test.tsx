import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import type { Schema } from "../../api/client";
import { copy } from "../../copy";
import { expectAccessible, openApp, problem, session, settings } from "../../test-tools";
import { noProfile, profile, request } from "../sample-answers";

const imported = { ...request, state: "imported", active: false } as const;

const version = (number: number, data = profile) => ({
  version: number,
  data,
  approved_at: null as string | null,
});
const approvedInfo = {
  ...noProfile,
  request: imported,
  approved: { ...version(1), approved_at: "2026-12-25T11:00:00Z" },
};
const newUser = { ...session, setup_complete: false };
const heading = (name: string) => screen.findByRole("heading", { level: 1, name });
const saveSettings = { "PUT /api/settings": () => settings };

test("Dad can go from the first start to an approved profile", async () => {
  const resume = { file_name: "Sam CV.docx", added_at: "2026-12-25T10:00:00Z" };
  const details = { full_name: "Sam Rivera", email: "sam@example.com", other_links: [] };
  let info: Schema["ProfileInfo"] = noProfile;
  const { server, router, user } = openApp("/", {
    ...saveSettings,
    "GET /api/session": newUser,
    "GET /api/profile": () => info,
    "POST /api/profile/upload": () => (info = { ...info, resume }),
    "GET /api/contact": { details, confirmed: false, name_found: true },
    "PUT /api/contact": { details, confirmed: true, name_found: true },
    "POST /api/profile/preview": { text: "[NAME]\nPlanned routes", sha256: "a".repeat(64) },
    "POST /api/profile/extract": () => {
      info = { ...info, request };
      return request;
    },
    "POST /api/profile/approve": () => (info = approvedInfo),
    "GET /api/preferences": { preferences: null },
  });
  await heading(copy.setup.welcome.title);
  expect(router.state.location.pathname).toBe("/setup");
  expect(screen.queryByRole("navigation")).toBeNull();
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: copy.setup.next }));

  await heading(copy.setup.folder.title);
  expect(document.activeElement).toBe(await heading(copy.setup.folder.title));
  await user.click(await screen.findByRole("button", { name: copy.setup.next }));

  await heading(copy.setup.resume.title);
  const next = await screen.findByRole("button", { name: copy.setup.next });
  expect(next.getAttribute("aria-disabled")).toBe("true");
  await user.upload(screen.getByLabelText(copy.resume.choose), new File(["x"], "Sam CV.docx"));
  await screen.findByText(copy.resume.chosen("Sam CV.docx"));
  await user.click(screen.getByRole("button", { name: copy.setup.next }));

  await heading(copy.setup.contact.title);
  await screen.findByText(copy.contact.found);
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: copy.setup.next }));

  await heading(copy.setup.preview.title);
  const text = await screen.findByRole("region", { name: copy.preview.label });
  expect(text.textContent).toBe("[NAME]\nPlanned routes");
  await expectAccessible();
  expect(server.sent("POST /api/profile/extract")).toEqual([]);
  await user.click(screen.getByRole("button", { name: copy.preview.send }));
  expect(server.sent("POST /api/profile/extract")).toEqual([{ confirmed_sha256: "a".repeat(64) }]);

  await heading(copy.setup.profile.title);
  await screen.findByRole("heading", { name: copy.profile.readingTitle });
  await screen.findByRole("button", { name: copy.setup.doLater });
  info = { ...info, request: imported, draft: version(1), questions: ["Is 2019 right?"] };
  server.publish({ topic: "profile", path: null });
  await screen.findByText("Is 2019 right?");
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: copy.profile.approve }));

  await heading(copy.setup.lookingFor.title);
  const steps = server.sent("PUT /api/settings").map((body) => body as { setup_step: string });
  expect(steps.map((step) => step.setup_step)).toEqual([
    "folder",
    "resume",
    "contact",
    "preview",
    "profile",
    "looking_for",
  ]);
});

test("setup opens at the saved step, and can be finished later", async () => {
  const { user } = openApp("/", {
    ...saveSettings,
    "GET /api/session": { ...newUser, setup_step: "ready" },
    "GET /api/profile": noProfile,
  });
  await heading(copy.setup.ready.title);
  await screen.findByText(copy.setup.ready.noProfile);
  await user.click(screen.getByRole("button", { name: copy.setup.later }));
  await heading(copy.jobs.title);
  await user.click(screen.getByRole("button", { name: copy.setup.continue }));
  await heading(copy.setup.ready.title);
});

test("the last button ends the setup", async () => {
  const { server, user } = openApp("/setup", {
    ...saveSettings,
    "GET /api/session": { ...newUser, setup_step: "ready" },
    "GET /api/profile": approvedInfo,
  });
  await screen.findByText(copy.setup.ready.text);
  await user.click(screen.getByRole("button", { name: copy.setup.ready.finish }));
  await heading(copy.jobs.title);
  expect(server.sent("PUT /api/settings")).toEqual([{ setup_complete: true }]);
});

test("a wrong contact detail is marked and nothing moves on", async () => {
  const { user } = openApp("/setup", {
    "GET /api/session": { ...newUser, setup_step: "contact" },
    "GET /api/contact": {
      details: { full_name: "Name not found", email: "sam", other_links: [] },
      confirmed: false,
      name_found: false,
    },
    "PUT /api/contact": [
      422,
      problem("invalid_input", "Please check the marked details.", [
        { path: "email", problem: "not_an_email" },
        { path: "full_name", problem: "string_too_short" },
      ]),
    ],
  });
  const name = await screen.findByLabelText<HTMLInputElement>(copy.contact.fullName);
  expect(name.value).toBe(""); // Never "Name not found".
  await user.click(screen.getByRole("button", { name: copy.setup.next }));
  await screen.findByText(copy.problems.not_an_email ?? "");
  const email = screen.getByLabelText(copy.contact.email);
  expect(email.getAttribute("aria-invalid")).toBe("true");
  expect(name.getAttribute("aria-describedby")).toBeTruthy();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(copy.setup.contact.title);
});

test("with everything on one laptop there is no folder and no other laptop", async () => {
  const { user } = openApp("/", {
    ...saveSettings,
    "GET /api/session": { ...newUser, helper_here: true },
    "GET /api/profile": noProfile,
  });
  await heading(copy.setup.welcome.title);
  expect(document.body.textContent).toContain(copy.setup.welcome.leaves(null)[0]);
  expect(document.body.textContent).not.toMatch(/Helper's laptop|shared folder/i);
  await user.click(screen.getByRole("button", { name: copy.setup.next }));
  await heading(copy.setup.resume.title);
});

test("a queued request explains that the Helper's laptop is off, and can be stopped", async () => {
  const cancel = `POST /api/requests/${request.id}/cancel`;
  let info: Schema["ProfileInfo"] = { ...noProfile, request };
  const { server, user } = openApp("/profile", {
    "GET /api/session": { ...session, helper_state: "off", helper_name: "Alex" },
    "GET /api/profile": () => info,
    [cancel]: () => {
      info = { ...noProfile, request: { ...request, state: "cancelled", active: false } };
      return info.request ?? {};
    },
  });
  await screen.findByText(copy.requests.offline("Alex"));
  await user.click(screen.getByRole("button", { name: copy.requests.cancel }));
  await screen.findByText(copy.profile.stopped);
  expect(server.sent(cancel)).toHaveLength(1);
});

// --- Editing ---

const openEditor = (
  info: Schema["ProfileInfo"],
  put: (body: Schema["Profile"]) => object | [number, object] = (data) => ({
    ...info,
    draft: version(2, data),
  }),
  more = {},
) =>
  openApp("/profile", {
    "GET /api/profile": info,
    "PUT /api/profile/draft": ({ body }) => put(body as Schema["Profile"]),
    ...more,
  });

test("Dad reads whether new resumes keep the look of his own file", async () => {
  const layout = {
    is_own: true,
    problems: [],
    not_found: ["Cold storage"],
    not_in_profile: ["Built a small racing drone"],
  };
  openEditor({ ...approvedInfo, layout });
  await screen.findByText(copy.layout.own);
  await screen.findByText(copy.layout.notFound(["Cold storage"]));
  await screen.findByText("Built a small racing drone");
  await expectAccessible();
});

test("Dad reads what to correct when his own look can't be kept", async () => {
  const name = "Operations Supervisor, Example Freight Co";
  const problems: Schema["LayoutProblem"][] = [
    { kind: "dates", name },
    { kind: "phone", name: "" },
  ];
  openEditor({
    ...approvedInfo,
    layout: { is_own: false, problems, not_found: [], not_in_profile: [] },
  });
  await screen.findByText(copy.layout.standard);
  await screen.findByText(copy.layout.why.dates(name));
  await screen.findByText(copy.layout.why.phone());
  await screen.findByText(copy.layout.correct);
  await expectAccessible();
});

test("after adding a PDF, Dad hears at once that a Word file is better", async () => {
  const resume = { file_name: "Sam CV.pdf", added_at: "2026-12-25T10:00:00Z" };
  const problems: Schema["LayoutProblem"][] = [{ kind: "not_word", name: "" }];
  const layout = { is_own: false, problems, not_found: [], not_in_profile: [] };
  const { user } = openApp("/profile/resume", {
    "GET /api/profile": noProfile,
    "POST /api/profile/upload": { ...noProfile, resume, layout },
  });
  await screen.findByText(copy.resume.hint);
  expect(screen.queryByText(copy.layout.standard)).toBeNull();
  await user.upload(screen.getByLabelText(copy.resume.choose), new File(["x"], "Sam CV.pdf"));
  await screen.findByText(copy.layout.why.not_word());
  expect(screen.queryByText(copy.layout.correct)).toBeNull();
});

test("changes are saved by themselves, and an approved profile gets a new version", async () => {
  const { server, user } = openEditor(approvedInfo);
  await screen.findByText(copy.profile.approved);
  await expectAccessible();
  expect(screen.queryByRole("button", { name: copy.profile.approve })).toBeNull();
  const field = screen.getByLabelText<HTMLInputElement>(copy.profile.headline);
  await user.type(field, " and planner");
  await screen.findByText(copy.saved, undefined, { timeout: 2000 });
  const sent = server.sent("PUT /api/profile/draft") as Schema["Profile"][];
  expect(sent.at(-1)?.headline).toBe("Operations supervisor and planner");
  expect(sent.length).toBeLessThan(4); // Not once for each letter.
  await screen.findByText(copy.profile.changed);
  expect(document.activeElement).toBe(field);
  expect(screen.getByRole("button", { name: copy.profile.approve })).toBeTruthy();
});

test("a new row gets the focus and a new ID, and empty rows are not saved", async () => {
  const { server, user } = openEditor(approvedInfo);
  const job = await screen.findByRole("group", { name: /Operations Supervisor, Example/ });
  await user.click(within(job).getByRole("button", { name: copy.profile.addPoint }));
  await waitFor(() => {
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Point 3");
  });
  await user.keyboard("Trained new staff");
  await user.click(within(job).getByRole("button", { name: copy.profile.addPoint }));
  await screen.findByText(copy.saved, undefined, { timeout: 2000 });
  const sent = server.sent("PUT /api/profile/draft").at(-1) as Schema["Profile"];
  expect(sent.experience[0]?.bullets.map((bullet) => bullet.id)).toEqual(["E1B1", "E1B2", "E1B3"]);
  expect(within(job).getAllByRole("textbox", { name: /^Point/ })).toHaveLength(4);
});

test("removing can be undone", async () => {
  const { user } = openEditor(approvedInfo);
  await user.click(await screen.findByRole("button", { name: "Remove Point 1" }));
  expect(screen.queryByDisplayValue("Supervised a team of 18")).toBeNull();
  await user.click(screen.getByRole("button", { name: copy.profile.undo }));
  expect(screen.getByDisplayValue("Supervised a team of 18")).toBeTruthy();
  expect(screen.queryByRole("button", { name: copy.profile.undo })).toBeNull();
});

test("dates keep what is known and never invent the rest", async () => {
  const { server, user } = openEditor(approvedInfo);
  const from = await screen.findByRole("group", { name: copy.profile.from });
  const year = within(from).getByRole<HTMLInputElement>("textbox", { name: "Year" });
  expect(year.value).toBe("2019");
  await user.selectOptions(within(from).getByRole("combobox"), copy.profile.noMonth);
  await user.click(screen.getByRole("checkbox", { name: copy.profile.current }));
  await screen.findByRole("group", { name: copy.profile.to });
  await screen.findByText(copy.saved, undefined, { timeout: 2000 });
  const sent = server.sent("PUT /api/profile/draft").at(-1) as Schema["Profile"];
  expect(sent.experience[0]).toMatchObject({ start: "2019", end: "unknown" });
});

test("a refused approval goes to the field that needs a correction", async () => {
  const { user } = openEditor({ ...noProfile, request: imported, draft: version(1) }, undefined, {
    "POST /api/profile/approve": [
      422,
      problem("contact_details_found", "Remove", [
        { path: "experience.0.bullets.1.text", problem: "phone" },
      ]),
    ],
  });
  await user.click(await screen.findByRole("button", { name: copy.profile.approve }));
  await screen.findByText(copy.problems.phone ?? "");
  await waitFor(() => {
    expect((document.activeElement as HTMLTextAreaElement).value).toContain("22%");
  });
});

test("a change that cannot be saved stops the approval", async () => {
  const refuse = (): [number, object] => [
    422,
    problem("invalid_input", "Check", [{ path: "headline", problem: "string_too_short" }]),
  ];
  const { server, user } = openEditor(
    { ...noProfile, request: imported, draft: version(1) },
    refuse,
  );
  await user.clear(await screen.findByLabelText(copy.profile.headline));
  await user.click(screen.getByRole("button", { name: copy.profile.approve }));
  await screen.findByText(copy.profile.notSaved);
  expect(server.sent("POST /api/profile/approve")).toEqual([]);
});

test("the last words are saved when Dad leaves at once", async () => {
  const { server, user } = openEditor(approvedInfo);
  await user.type(await screen.findByLabelText(copy.profile.headline), "!");
  await user.click(screen.getByRole("link", { name: copy.nav.jobs }));
  await heading(copy.jobs.title);
  expect(server.sent("PUT /api/profile/draft")).toHaveLength(1);
});

test("all changes can be undone after a question", async () => {
  const info = { ...approvedInfo, draft: version(2, { ...profile, headline: "Changed" }) };
  const { user } = openEditor(info, undefined, { "DELETE /api/profile/draft": approvedInfo });
  await user.click(await screen.findByRole("button", { name: copy.profile.discard }));
  const dialog = await screen.findByRole("dialog", { name: copy.profile.discardTitle });
  await user.click(within(dialog).getByRole("button", { name: copy.profile.discard }));
  await screen.findByDisplayValue(profile.headline);
  expect(screen.queryByRole("dialog")).toBeNull();
});
