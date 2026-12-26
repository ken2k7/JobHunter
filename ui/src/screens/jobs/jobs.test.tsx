/** The job table: edit, undo, filter and keyboard (SPEC.md Section 17.4). */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { copy } from "../../copy";
import { expectAccessible, openApp } from "../../test-tools";
import { jobs as samples } from "../sample-answers";
import { PretendJobs } from "./pretend-jobs";

const supervisor = "Operations Supervisor, Example Logistics";
const manager = "Warehouse Manager, Sample Stores";

const button = (name: string) => screen.getByRole("button", { name });
const rows = () => screen.getAllByRole("row").slice(1);
const status = (job: string) =>
  screen.getByRole<HTMLSelectElement>("combobox", { name: copy.jobs.statusOf(job) });
const focused = () => document.activeElement?.getAttribute("aria-label");

async function openJobs(server = new PretendJobs(), path = "/jobs") {
  const app = openApp(path, server.replies());
  await screen.findByRole("table", { name: copy.jobs.list });
  return { ...app, jobs: server };
}

afterEach(() => {
  vi.useRealTimers();
});

test("shows each job with its match and status", async () => {
  await openJobs();
  expect(screen.getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
    "Company and role",
    "Match",
    "Status",
    "Actions",
  ]);
  expect(rows()).toHaveLength(3);
  const [first] = rows();
  expect(first?.textContent).toContain("Operations SupervisorExample Logistics, Doha, Qatar");
  expect(first?.textContent).toContain("Strong match");
  expect(status(supervisor).value).toBe("to_apply");
  expect(screen.getByText("3 jobs")).toBeTruthy();
  expect(screen.queryByText(copy.jobs.empty)).toBeNull();
  await expectAccessible();
});

// --- Edit and undo ---

test("a new status is saved at once, and Undo puts everything back", async () => {
  const { server, user, jobs } = await openJobs();
  await user.selectOptions(status(supervisor), "Applied");
  await screen.findByText(`${supervisor} is now "Applied".`);
  expect(server.sent("PATCH /api/jobs/1")).toEqual([
    { status_id: "applied", updated_at: samples.supervisor.updated_at },
  ]);
  expect(status(supervisor).value).toBe("applied");
  expect(screen.getByText("Applied 26 Dec")).toBeTruthy();
  expect(button("1 applied")).toBeTruthy();
  // The row stays where Dad is looking.
  expect(rows()[0]?.textContent).toContain("Operations Supervisor");
  await expectAccessible();

  await user.click(button(copy.jobs.undo));
  await waitFor(() => {
    expect(status(supervisor).value).toBe("to_apply");
  });
  expect(jobs.job(1)).toMatchObject({ status_id: "to_apply", applied_on: null });
  expect(screen.queryByText("Applied 26 Dec")).toBeNull();
  expect(screen.queryByRole("button", { name: copy.jobs.undo })).toBeNull();
});

test("Undo stays for eight seconds, and longer while Dad points at it", async () => {
  const { user } = await openJobs();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  await user.selectOptions(status(supervisor), "Applied");
  const undo = await screen.findByRole("button", { name: copy.jobs.undo });
  const wait = (seconds: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(seconds * 1000);
    });
  await wait(7);
  expect(undo.isConnected).toBe(true);
  fireEvent.pointerEnter(undo);
  await wait(60);
  expect(undo.isConnected).toBe(true);
  fireEvent.pointerLeave(undo);
  await wait(9);
  expect(undo.isConnected).toBe(false);
  expect(status(supervisor).value).toBe("applied");
});

test("Ctrl+Z takes back the last change, but not while Dad is typing", async () => {
  const { user, jobs } = await openJobs();
  await user.selectOptions(status(manager), "Closed");
  await screen.findByRole("button", { name: copy.jobs.undo });
  await user.click(screen.getByLabelText(copy.jobs.search));
  await user.keyboard("{Control>}z{/Control}");
  expect(jobs.job(2).status_id).toBe("closed");
  status(manager).focus();
  await user.keyboard("{Control>}z{/Control}");
  await waitFor(() => {
    expect(jobs.job(2).status_id).toBe("to_apply");
  });
});

test("two quick changes are saved one after the other", async () => {
  const { user, jobs } = await openJobs();
  void user.selectOptions(status(supervisor), "Applying");
  await user.selectOptions(status(supervisor), "Interview");
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("interview");
  });
  expect(screen.queryByText(/changed somewhere else/)).toBeNull();
});

test("a change from Excel is not lost: Dad sees it first", async () => {
  const { user, jobs } = await openJobs();
  jobs.change(1, { status_id: "interview" });
  await user.selectOptions(status(supervisor), "Closed");
  await screen.findByText("This job was changed somewhere else.");
  expect(jobs.job(1).status_id).toBe("interview");
  await waitFor(() => {
    expect(status(supervisor).value).toBe("interview");
  });
  await user.selectOptions(status(supervisor), "Closed");
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("closed");
  });
});

// --- Filters ---

test("filters work together, are shown, and can be cleared", async () => {
  const jobs = new PretendJobs();
  jobs.change(2, { status_id: "applied" });
  const { user, router } = await openJobs(jobs);
  await user.click(button("2 to apply"));
  await screen.findByText("Showing 2 of 3 jobs");
  expect(button("2 to apply").getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByLabelText<HTMLSelectElement>(copy.jobs.status).value).toBe("to_apply");
  await user.type(screen.getByLabelText(copy.jobs.search), "demo");
  await screen.findByText("Showing 1 of 3 jobs");
  expect(router.state.location.search).toBe("?status=to_apply&search=demo");
  await user.selectOptions(screen.getByLabelText(copy.jobs.match), copy.jobs.matches.strong);
  await screen.findByText(copy.jobs.noMatch);
  await expectAccessible();

  await user.click(button(copy.jobs.clear));
  await screen.findByText("3 jobs");
  expect(router.state.location.search).toBe("");
  expect(screen.getByLabelText<HTMLInputElement>(copy.jobs.search).value).toBe("");
  expect(screen.queryByRole("button", { name: copy.jobs.clear })).toBeNull();
});

test("a second press on a count shows all jobs again", async () => {
  const { user } = await openJobs();
  await user.click(button("3 to apply"));
  await user.click(button("3 to apply"));
  expect(button("3 to apply").getAttribute("aria-pressed")).toBe("false");
});

test("typing asks the server once and not for every letter", async () => {
  const { user, jobs } = await openJobs();
  await user.type(screen.getByLabelText(copy.jobs.search), "warehouse");
  await screen.findByText("Showing 1 of 3 jobs");
  expect(jobs.asked.map((query) => query.get("search"))).toEqual([null, "warehouse"]);
});

test("a heading sorts one way, then the other way, then not at all", async () => {
  const { user, jobs } = await openJobs();
  const header = screen.getByRole("columnheader", { name: copy.jobs.company });
  const sort = button(copy.jobs.company);
  const states = [];
  for (let press = 0; press < 3; press += 1) {
    await user.click(sort);
    states.push(header.getAttribute("aria-sort"));
  }
  expect(states).toEqual(["ascending", "descending", null]);
  await waitFor(() => {
    expect(jobs.asked.map((query) => query.get("sort"))).toEqual(["best", "company", "-company"]);
  });
});

// --- Opening and the menu ---

test("a click on a row opens it, and a double-click does nothing more", async () => {
  const { user, router } = await openJobs(undefined, "/jobs?status=to_apply");
  await user.dblClick(screen.getByText("Warehouse Manager"));
  expect(router.state.location.pathname).toBe("/jobs/2");
  expect(router.state.location.search).toBe("?status=to_apply");
  await act(() => router.navigate(-1));
  expect(router.state.location.pathname).toBe("/jobs");
});

test("choosing a status does not open the job", async () => {
  const { user, router } = await openJobs();
  await user.click(status(supervisor));
  await user.selectOptions(status(supervisor), "Closed");
  expect(router.state.location.pathname).toBe("/jobs");
});

const MENU = [
  copy.jobs.ask,
  copy.jobs.openPosting,
  copy.jobs.openResume,
  copy.jobs.showFolder,
  copy.jobs.changeStatus,
  copy.jobs.addNote,
];

test("a right-click, the button and Shift+F10 open the same menu", async () => {
  const { user } = await openJobs();
  const ways = [
    () => user.pointer({ keys: "[MouseRight]", target: screen.getByText("Warehouse Manager") }),
    () => user.click(button(copy.jobs.moreFor(manager))),
    async () => {
      button(copy.jobs.openName(manager)).focus();
      await user.keyboard("{Shift>}{F10}{/Shift}");
    },
    async () => {
      status(manager).focus();
      await user.keyboard("{ContextMenu}");
    },
  ];
  for (const open of ways) {
    await open();
    const menu = await screen.findByRole("menu", { name: manager });
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((item) => item.textContent),
    ).toEqual(MENU);
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("menu")).toBeNull();
    });
  }
  expect(document.activeElement).toBe(status(manager));
});

test("the menu changes the status with the keyboard alone, and Undo works", async () => {
  const { user, jobs } = await openJobs();
  button(copy.jobs.moreFor(supervisor)).focus();
  await user.keyboard("{Enter}");
  await screen.findByRole("menu", { name: supervisor });
  await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}");
  expect(document.activeElement?.textContent).toBe(copy.jobs.changeStatus);
  await user.keyboard("{ArrowRight}");
  const applied = await screen.findByRole("menuitemradio", { name: "Applied" });
  expect(screen.getByRole("menuitemradio", { checked: true }).textContent).toBe("To apply");
  await user.keyboard("{ArrowDown}{ArrowDown}");
  expect(document.activeElement).toBe(applied);
  await user.keyboard("{Enter}");
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("applied");
  });
  await user.click(await screen.findByRole("button", { name: copy.jobs.undo }));
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("to_apply");
  });
});

test("each menu item does its work or says why it can't", async () => {
  const { server, user, jobs, router } = await openJobs();
  const choose = async (name: string) => {
    await user.click(button(copy.jobs.moreFor(supervisor)));
    await user.click(await screen.findByRole("menuitem", { name }));
  };
  await choose(copy.jobs.ask);
  await screen.findByText(copy.jobs.noChat(""));
  await choose(copy.jobs.openResume);
  await screen.findByText("The files for this job have not been made yet.");
  await choose(copy.jobs.showFolder);
  await waitFor(() => {
    expect(server.sent("POST /api/jobs/1/open")).toEqual([{ what: "resume" }, { what: "folder" }]);
  });
  await user.click(button(copy.close));
  await choose(copy.jobs.openPosting);
  await waitFor(() => {
    expect(jobs.job(1).status_id).toBe("applying");
  });
  expect(status(supervisor).value).toBe("applying");
  await choose(copy.jobs.addNote);
  expect(router.state.location.pathname).toBe("/jobs/1");
});

// --- Keyboard and long lists ---

test("up and down move between rows in the same column", async () => {
  const { user } = await openJobs();
  button(copy.jobs.openName(supervisor)).focus();
  await user.keyboard("{ArrowDown}");
  expect(focused()).toBe(copy.jobs.openName(manager));
  await user.tab();
  expect(focused()).toBe(copy.jobs.moreFor(manager));
  await user.keyboard("{ArrowUp}{ArrowUp}");
  expect(focused()).toBe(copy.jobs.moreFor(supervisor));
});

test("arrow keys open the list of statuses and do not change the job", async () => {
  const { server } = await openJobs();
  const showPicker = vi.fn();
  const select = status(supervisor);
  select.showPicker = showPicker;
  expect(fireEvent.keyDown(select, { key: "ArrowDown" })).toBe(false);
  expect(fireEvent.keyDown(select, { key: "a" })).toBe(false);
  expect(fireEvent.keyDown(select, { key: "Tab" })).toBe(true);
  expect(showPicker).toHaveBeenCalledTimes(2);
  expect(server.sent("PATCH /api/jobs/1")).toEqual([]);
});

test("a long list grows by a page, and the focus goes to the first new job", async () => {
  const many = Array.from({ length: 120 }, (_, index) => ({
    ...samples.supervisor,
    id: index + 1,
    title: `Job ${String(index + 1)}`,
  }));
  const jobs = new PretendJobs(many);
  jobs.pageSize = 50;
  const { user } = await openJobs(jobs);
  expect(rows()).toHaveLength(50);
  expect(screen.getByText("120 jobs")).toBeTruthy();
  button(copy.jobs.more).focus();
  await user.keyboard("{Enter}");
  await waitFor(() => {
    expect(focused()).toBe(copy.jobs.openName("Job 51, Example Logistics"));
  });
  await user.click(button(copy.jobs.more));
  await waitFor(() => {
    expect(rows()).toHaveLength(120);
  });
  expect(screen.queryByRole("button", { name: copy.jobs.more })).toBeNull();
  // A change far down the list keeps all pages.
  await user.selectOptions(status("Job 110, Example Logistics"), "Closed");
  await screen.findByRole("button", { name: "1 closed" });
  expect(rows()).toHaveLength(120);
}, 20_000);
