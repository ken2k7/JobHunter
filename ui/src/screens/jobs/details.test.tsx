/** Job details and history (SPEC.md Section 17.5). */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { copy } from "../../copy";
import { expectAccessible, openApp, session } from "../../test-tools";
import { jobs as samples } from "../sample-answers";
import { PretendJobs } from "./pretend-jobs";

const words = copy.job;
const supervisor = "Operations Supervisor, Example Logistics";
const NOT_READY = "The files for this job have not been made yet.";
const CONTACT = {
  full_name: "Sam Rivera",
  email: "sam@example.com",
  phone: "+974 5555 0100",
  city_country: "Doha, Qatar",
  address: null,
  linkedin_url: "https://linkedin.com/in/sam-example",
  other_links: ["https://example.com/sam"],
};

const panel = () => within(screen.getByRole("complementary", { name: words.tabs }));
const press = (name: string) => panel().getByRole("button", { name });
const field = (name: string) => panel().getByLabelText<HTMLInputElement>(name);
const later = (name: string) => screen.findByRole("button", { name });

async function openJob(jobs = new PretendJobs(), path = "/jobs/1", more: object = {}) {
  const app = openApp(path, {
    ...jobs.replies(),
    "GET /api/contact": { details: CONTACT, confirmed: true, name_found: true },
    ...more,
  });
  await screen.findByRole("heading", { level: 2 });
  await screen.findByRole("table");
  return { ...app, jobs };
}

/** Dad looks at another window and comes back. */
function leaveAndComeBack() {
  act(() => {
    window.dispatchEvent(new Event("blur"));
  });
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
}

afterEach(() => {
  vi.useRealTimers();
});

// --- The panel ---

test("a job has its own address and shows what Dad needs", async () => {
  await openJob();
  const heading = panel().getByRole("heading", { level: 2 });
  expect(heading.textContent).toBe("Operations Supervisor");
  expect(document.activeElement).toBe(heading);
  expect(panel().getByText("Example Logistics, Doha, Qatar")).toBeTruthy();
  expect(panel().getByText(/^Checked open today at \d{1,2}:\d\d [AP]M$/)).toBeTruthy();
  expect(panel().queryByText(copy.jobs.checkOpen)).toBeNull();
  for (const text of [
    "Runs warehouses in Doha.",
    "Leads one shift.",
    "You led a team of 18",
    "No fleet software named",
    "Ask if weekend shifts are needed",
  ]) {
    expect(panel().getByText(text)).toBeTruthy();
  }
  const source = panel().getByRole("link", { name: "Company website" });
  expect(source.getAttribute("href")).toBe("https://example.com/about");
  await expectAccessible();
});

test("a job that is not confirmed as open has a warning at the button", async () => {
  const jobs = new PretendJobs([{ ...samples.supervisor, is_verified: false }]);
  await openJob(jobs);
  const row = press(words.apply).parentElement as HTMLElement;
  expect(within(row).getByText(copy.jobs.checkOpen)).toBeTruthy();
  expect(panel().queryByText(/Checked open/)).toBeNull();
  await expectAccessible();
});

test.each([
  ["Back to jobs", (name: string) => press(name)],
  ["Close", (name: string) => press(name)],
  ["Escape", () => null],
])("%s returns to the same row and keeps the filters", async (name, find) => {
  const { user, router } = openApp("/jobs?status=to_apply", new PretendJobs().replies());
  const open = await later(copy.jobs.openName(supervisor));
  await user.click(open);
  await screen.findByRole("heading", { level: 2 });
  const button = find(name);
  await (button ? user.click(button) : user.keyboard("{Escape}"));
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/jobs");
  });
  expect(router.state.location.search).toBe("?status=to_apply");
  expect(document.activeElement).toBe(open);
});

test("a job that doesn't exist says so, and Dad can go back", async () => {
  const jobs = new PretendJobs();
  const { user, router } = openApp("/jobs/99", {
    ...jobs.replies(),
    "GET /api/jobs/99": [
      404,
      {
        error: { code: "not_found", message: "This job doesn't exist any more.", retryable: false },
      },
    ],
  });
  await screen.findByText("This job doesn't exist any more.");
  await user.click(press(words.back));
  expect(router.state.location.pathname).toBe("/jobs");
});

test("typing in the list's search does not move the focus to the open job", async () => {
  const { user } = await openJob();
  const search = screen.getByLabelText(copy.jobs.search);
  await user.type(search, "warehouse");
  await screen.findByText("Showing 1 of 3 jobs");
  expect(document.activeElement).toBe(search);
});

// --- Every action from the panel and from the menu ---

type Place = "panel" | "menu";
const places: Place[] = ["panel", "menu"];

async function choose(app: Awaited<ReturnType<typeof openJob>>, place: Place, name: string) {
  if (place === "panel") {
    await app.user.click(press(name === copy.jobs.openPosting ? words.apply : name));
  } else {
    await app.user.click(await later(copy.jobs.moreFor(supervisor)));
    await app.user.click(await screen.findByRole("menuitem", { name }));
  }
}

test.each(places)("open the posting from the %s", async (place) => {
  const app = await openJob();
  await choose(app, place, copy.jobs.openPosting);
  await waitFor(() => {
    expect(app.server.sent("POST /api/jobs/1/open")).toEqual([{ what: "posting" }]);
  });
  await waitFor(() => {
    expect(field(copy.jobs.status).value).toBe("applying");
  });
});

test.each(places)("ask, open the resume and show the folder from the %s", async (place) => {
  const app = await openJob(undefined, "/jobs/1", {
    "GET /api/session": { ...session, helper_name: "Alex" },
  });
  await choose(app, place, copy.jobs.ask);
  await screen.findByText("Chat isn't connected. Ask Alex to check Settings.");
  await choose(app, place, copy.jobs.openResume);
  await screen.findByText(NOT_READY);
  await choose(app, place, copy.jobs.showFolder);
  await waitFor(() => {
    expect(app.server.sent("POST /api/jobs/1/open")).toEqual([
      { what: "resume" },
      { what: "folder" },
    ]);
  });
});

test("ask opens the chat window, or a window of the browser", async () => {
  const opened = vi.fn();
  vi.stubGlobal("open", opened);
  let hasWindow = true;
  const { server, user } = await openJob(undefined, "/jobs/1", {
    "GET /api/session": { ...session, chat_ready: true },
    "POST /api/windows/chat": () => ({ opened: hasWindow }),
  });
  await user.click(await panel().findByRole("button", { name: copy.jobs.ask }));
  await waitFor(() => {
    expect(server.sent("POST /api/windows/chat")).toEqual([{ job_id: 1 }]);
  });
  expect(opened).not.toHaveBeenCalled();
  hasWindow = false;
  await user.click(panel().getByRole("button", { name: copy.jobs.ask }));
  await waitFor(() => {
    expect(opened).toHaveBeenCalledWith("/windows/chat/1", "chat-1", expect.any(String));
  });
});

test.each(places)("change the status from the %s, with Undo", async (place) => {
  const app = await openJob();
  if (place === "panel") {
    await app.user.selectOptions(field(copy.jobs.status), "Applied");
  } else {
    await app.user.click(await later(copy.jobs.moreFor(supervisor)));
    await app.user.click(await screen.findByRole("menuitem", { name: copy.jobs.changeStatus }));
    // Without a layout, the pretend mouse can't travel from one menu to the other.
    fireEvent.click(await screen.findByRole("menuitemradio", { name: "Applied" }));
  }
  await waitFor(() => {
    expect(field(words.appliedOn).value).toBe("2026-12-26");
  });
  await app.user.click(await later(copy.jobs.undo));
  await waitFor(() => {
    expect(field(words.appliedOn).value).toBe("");
  });
  expect(app.jobs.job(1).status_id).toBe("to_apply");
});

test.each(places)("write a note from the %s", async (place) => {
  const app = await openJob(undefined, place === "menu" ? "/jobs/2" : "/jobs/1");
  if (place === "menu") {
    await choose(app, place, copy.jobs.addNote);
    await panel().findByRole("heading", { level: 2, name: "Operations Supervisor" });
    await waitFor(() => {
      expect(document.activeElement).toBe(field(words.notes));
    });
    await app.user.keyboard("Call Omar");
  } else {
    await app.user.type(field(words.notes), "Call Omar");
  }
  expect(await panel().findByText(copy.saved)).toBeTruthy();
  expect(app.jobs.job(1).note).toBe("Call Omar");
});

test("Add note works again for the job that is already open", async () => {
  const app = await openJob();
  for (let time = 0; time < 2; time += 1) {
    press(words.back).focus();
    await choose(app, "menu", copy.jobs.addNote);
    await waitFor(() => {
      expect(document.activeElement).toBe(field(words.notes));
    });
  }
});

// --- Notes and dates ---

test("leaving right after typing keeps the last words", async () => {
  const { user, jobs } = await openJob();
  await user.type(field(words.notes), "Ask about shifts");
  await user.click(press(words.back));
  await waitFor(() => {
    expect(jobs.job(1).note).toBe("Ask about shifts");
  });
});

test("a status changed in Excel does not stop a note", async () => {
  const { user, jobs } = await openJob();
  jobs.change(1, { status_id: "interview" });
  await user.type(field(words.notes), "Bring papers");
  await panel().findByText(copy.saved);
  expect(jobs.job(1)).toMatchObject({ note: "Bring papers", status_id: "interview" });
  expect(field(copy.jobs.status).value).toBe("interview");
});

test("two different notes: Dad chooses, and nothing is lost before that", async () => {
  const { user, jobs } = await openJob();
  jobs.change(1, { note: "From Excel" });
  await user.type(field(words.notes), "Mine");
  await panel().findByText(/From Excel/);
  expect(jobs.job(1).note).toBe("From Excel");
  expect(field(words.notes).value).toBe("Mine");
  await expectAccessible();
  await user.click(press(words.keepMine));
  await waitFor(() => {
    expect(jobs.job(1).note).toBe("Mine");
  });

  jobs.change(1, { note: "Excel again" });
  await user.type(field(words.notes), " too");
  await user.click(await later(words.useOther));
  expect(field(words.notes).value).toBe("Excel again");
  expect(jobs.job(1).note).toBe("Excel again");
  expect(panel().queryByRole("button", { name: words.keepMine })).toBeNull();
});

test("a note that changes in Excel appears when Dad isn't typing", async () => {
  const { server, jobs } = await openJob();
  jobs.change(1, { note: "From Excel" });
  act(() => {
    server.publish({ topic: "jobs" });
  });
  await waitFor(() => {
    expect(field(words.notes).value).toBe("From Excel");
  });
});

test("dates save themselves and can be removed", async () => {
  const { server, jobs } = await openJob();
  const date = field(words.followUpOn);
  // The year "0202" is only half typed.
  fireEvent.change(date, { target: { value: "0202-01-03" } });
  fireEvent.blur(date);
  expect(date.value).toBe("");
  fireEvent.change(date, { target: { value: "2027-01-03" } });
  fireEvent.blur(date);
  await screen.findByText("Follow up 3 Jan 2027");
  fireEvent.change(date, { target: { value: "" } });
  fireEvent.blur(date);
  await waitFor(() => {
    expect(jobs.job(1).follow_up_on).toBeNull();
  });
  expect(server.sent("PATCH /api/jobs/1")).toMatchObject([
    { follow_up_on: "2027-01-03" },
    { follow_up_on: null },
  ]);
});

// --- Tabs ---

test("the history explains a status that differed in Excel", async () => {
  const jobs = new PretendJobs();
  const at = "2026-12-26T09:00:00Z";
  jobs.change(1, { status_id: "applied" });
  jobs.change(1, {
    events: [
      { kind: "status", old_value: "Hmm", new_value: "applied", origin: "system", created_at: at },
      { kind: "status", old_value: "applied", new_value: "Hmm", origin: "excel", created_at: at },
    ],
  });
  const { user } = await openJob(jobs);
  await user.click(panel().getByRole("tab", { name: words.history }));
  const texts = panel()
    .getAllByRole("listitem")
    .map((item) => item.textContent);
  expect(texts.some((text) => text.includes(words.events.keptStatus("Applied")))).toBe(true);
  expect(texts.some((text) => text.includes(words.events.status("Applied", "Hmm")))).toBe(true);
});

test("a resume without changes says so", async () => {
  const jobs = new PretendJobs();
  jobs.change(1, { resume_changes: [] });
  const { user } = await openJob(jobs);
  await user.click(panel().getByRole("tab", { name: words.changes }));
  expect(panel().getByText(words.noChanges)).toBeTruthy();
});

test("the tabs work with the arrow keys", async () => {
  const jobs = new PretendJobs();
  jobs.change(1, { status_id: "applied" });
  const { user } = await openJob(jobs);
  const tab = (name: string) => panel().getByRole("tab", { name });
  await user.click(tab(words.overview));
  await user.keyboard("{ArrowRight}");
  expect(tab(words.changes).getAttribute("aria-selected")).toBe("true");
  const [moved, reworded] = panel().getAllByRole("listitem");
  expect(moved?.textContent).toContain("Moved this to the top of your summary");
  expect(moved?.textContent).toContain(`${words.why}: The posting puts shift leadership first.`);
  expect(moved?.textContent).not.toContain(words.before);
  // Only the wording has a before and an after, and words say which is which.
  expect(reworded?.textContent).toContain(
    `${words.before}Supervised a team of 18 across two shifts.${words.after}Supervised 18 staff`,
  );
  expect(reworded?.textContent).not.toContain(words.why);
  await expectAccessible();
  await user.keyboard("{ArrowRight}");
  expect(document.activeElement).toBe(tab(words.letter));
  expect(panel().getByRole("tabpanel").textContent).toContain("I led a team of 18.");
  await expectAccessible();
  await user.keyboard("{ArrowRight}");
  expect(document.activeElement).toBe(tab(words.posting));
  expect(panel().getByRole("tabpanel").textContent).toContain(
    "Lead a shift team.\n\nForklift licence needed.",
  );
  expect(panel().getByText("20 Dec")).toBeTruthy();
  await expectAccessible();
  await user.keyboard("{End}");
  const history = panel().getAllByRole("listitem");
  expect(history[0]?.textContent).toContain('Status changed from "To apply" to "Applied".');
  expect(history[1]?.textContent).toContain(words.events.created);
  await expectAccessible();
  await user.keyboard("{ArrowRight}");
  expect(tab(words.overview).getAttribute("aria-selected")).toBe("true");
});

test("the link to the original posting is recorded like the main button", async () => {
  const { server, user } = await openJob();
  await user.click(panel().getByRole("tab", { name: words.posting }));
  await user.click(panel().getByRole("link", { name: /example.com\/jobs\/1/ }));
  await waitFor(() => {
    expect(server.sent("POST /api/jobs/1/open")).toEqual([{ what: "posting" }]);
  });
});

// --- Application details ---

test("each contact detail can be copied, and nothing is sent", async () => {
  const { server, user } = await openJob();
  await user.click(press(words.details));
  const drawer = within(await screen.findByRole("dialog", { name: words.details }));
  const before = server.calls.length;
  expect(drawer.getAllByRole("term").map((term) => term.textContent)).toEqual([
    "Name",
    "Email",
    "Phone",
    "City and country",
    "LinkedIn",
    "Link 1",
  ]);
  await user.click(drawer.getByRole("button", { name: "Copy phone" }));
  await drawer.findByRole("button", { name: words.copied });
  expect(await navigator.clipboard.readText()).toBe("+974 5555 0100");
  expect(server.calls).toHaveLength(before);
  const resume = drawer.getByRole("button", { name: words.copyResume });
  expect(resume.getAttribute("aria-disabled")).toBe("true");
  expect(drawer.getByText(words.noResume)).toBeTruthy();
  await expectAccessible();

  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("blocked"));
  await user.click(drawer.getByRole("button", { name: "Copy email" }));
  await drawer.findByText(words.notCopied);
  // Escape closes only the drawer, and not the job behind it.
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(press(words.details));
});

// --- The files of a job ---

test("the resume can be used as soon as its file is there", async () => {
  const { server, user, jobs } = await openJob();
  jobs.makeFiles(1);
  act(() => {
    server.publish({ topic: "jobs" });
  });
  await user.click(press(words.details));
  const drawer = within(await screen.findByRole("dialog", { name: words.details }));
  await waitFor(() => {
    expect(drawer.getByText(words.useLocation)).toBeTruthy();
  });
  await user.click(drawer.getByRole("button", { name: words.copyResume }));
  await drawer.findByRole("button", { name: words.copied });
  expect(await navigator.clipboard.readText()).toBe(
    "C:\\Job Helper\\Resume - Sam Rivera - Example Logistics.docx",
  );
  await expectAccessible();
  await user.keyboard("{Escape}");

  await user.click(press(copy.jobs.openResume));
  await user.click(panel().getByRole("tab", { name: words.history }));
  await panel().findByText(words.events.opened_resume);
  expect(screen.queryByText(NOT_READY)).toBeNull();
});

test.each([
  ["failed", words.resumeFailed],
  ["ready", words.resumeGone],
] as const)("a resume that is not there is explained (%s)", async (files_state, text) => {
  const jobs = new PretendJobs();
  jobs.change(1, { files_state });
  const { user } = await openJob(jobs);
  await user.click(press(words.details));
  const drawer = within(await screen.findByRole("dialog", { name: words.details }));
  expect(drawer.getByText(text)).toBeTruthy();
  const button = drawer.getByRole("button", { name: words.copyResume });
  expect(button.getAttribute("aria-disabled")).toBe("true");
});

test("a PDF is offered only when this laptop can make one", async () => {
  await openJob();
  expect(panel().queryByRole("button", { name: copy.jobs.openPdf })).toBeNull();
});

test("a PDF opens, and a problem is explained", async () => {
  const jobs = new PretendJobs();
  jobs.makeFiles(1);
  const { server, user } = await openJob(jobs, "/jobs/1", {
    "GET /api/session": { ...session, can_make_pdf: true },
  });
  await user.click(press(copy.jobs.openPdf));
  await waitFor(() => {
    expect(server.sent("POST /api/jobs/1/pdf")).toHaveLength(1);
  });
  await waitFor(() => {
    expect(jobs.job(1).events[0]?.kind).toBe("opened_resume");
  });
  jobs.change(1, { files_state: "pending" });
  await user.click(press(copy.jobs.openPdf));
  await screen.findByText(NOT_READY);
});

// --- Did you finish? ---

test("the question comes once, when Dad is back", async () => {
  const { user, jobs } = await openJob();
  leaveAndComeBack();
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(press(words.apply));
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("applying");
  });
  leaveAndComeBack();
  const question = await screen.findByRole("dialog", { name: words.finished });
  expect(within(question).getByText(supervisor)).toBeTruthy();
  await expectAccessible();
  await user.click(within(question).getByRole("button", { name: words.notYet }));
  leaveAndComeBack();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(jobs.job(1).status_id).toBe("applying");
});

test.each([
  [words.yes, "applied", "2026-12-26"],
  [words.closed, "closed", null],
])('"%s" changes the status, and Undo works', async (answer, status, day) => {
  const { user, jobs } = await openJob();
  await user.click(press(words.apply));
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("applying");
  });
  leaveAndComeBack();
  await user.click(await later(answer));
  await waitFor(() => {
    expect(jobs.job(1)).toMatchObject({ status_id: status, applied_on: day });
  });
  await user.click(await later(copy.jobs.undo));
  await waitFor(() => {
    expect(jobs.job(1)).toMatchObject({ status_id: "applying", applied_on: null });
  });
});

test("reading the posting of an old application asks nothing", async () => {
  const jobs = new PretendJobs();
  jobs.change(1, { status_id: "interview" });
  const { server, user } = await openJob(jobs);
  await user.click(press(words.apply));
  await waitFor(() => {
    expect(server.sent("POST /api/jobs/1/open")).toHaveLength(1);
  });
  leaveAndComeBack();
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("lines that an older version left out can be put back", async () => {
  const jobs = new PretendJobs();
  const lost = "Built a small racing drone";
  jobs.change(1, {
    has_left_out_lines: true,
    resume_changes: [
      {
        kind: "left_out",
        what: "Left out a line of your projects",
        before: [lost],
        after: [],
        why: null,
        requirement: null,
      },
    ],
  });
  const { user, server } = await openJob(jobs);
  await user.click(panel().getByRole("tab", { name: words.changes }));
  expect(panel().getByText(lost)).toBeTruthy();
  await user.click(press(words.putBack));
  await panel().findByText(words.noChanges);
  expect(server.sent("POST /api/jobs/1/put-back")).toHaveLength(1);
});

test("the list of changes of an older job is not empty by mistake", async () => {
  const jobs = new PretendJobs();
  jobs.change(1, { resume_changes: [], are_changes_known: false });
  const { user } = await openJob(jobs);
  await user.click(panel().getByRole("tab", { name: words.changes }));
  expect(panel().getByText(words.changesWaiting)).toBeTruthy();
});

test("the cover letter opens in Word, and a job without one says what to do", async () => {
  const jobs = new PretendJobs();
  jobs.makeFiles(1);
  const { user, server } = await openJob(jobs);
  await user.click(await panel().findByRole("button", { name: copy.jobs.openLetter }));
  await waitFor(() => {
    expect(server.sent("POST /api/jobs/1/open")).toEqual([{ what: "cover_letter" }]);
  });
  jobs.change(1, { cover_letter: null });
  act(() => {
    server.publish({ topic: "jobs" });
  });
  await user.click(panel().getByRole("tab", { name: words.letter }));
  await panel().findByText(words.noLetter);
  expect(panel().queryByRole("button", { name: copy.jobs.openLetter })).toBeNull();
});
