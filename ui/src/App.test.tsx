import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { copy } from "./copy";
import { expectAccessible, openApp, problem, session, settings } from "./test-tools";

const heading = (name: string) => screen.findByRole("heading", { level: 1, name });

test("starts with the jobs and shows where Dad is", async () => {
  openApp("/");
  await heading(copy.jobs.title);
  const menu = screen.getByRole("navigation", { name: copy.nav.label });
  expect(
    within(menu)
      .getAllByRole("link")
      .map((link) => link.textContent),
  ).toEqual([
    copy.nav.jobs,
    copy.nav.batches,
    copy.nav.together,
    copy.nav.profile,
    copy.nav.settings,
  ]);
  expect(within(menu).getByRole("link", { current: "page" }).textContent).toBe(copy.nav.jobs);
  expect(within(menu).getByRole("status").textContent).toBe(copy.helper.ready);
  expect(document.title).toBe("Jobs - Job Helper");
  expect(screen.queryByText(copy.sampleData)).toBeNull();
  await expectAccessible();
});

test("works with the keyboard and moves the focus to the new heading", async () => {
  const { user } = openApp("/jobs");
  await heading(copy.jobs.title);
  await user.tab();
  expect(document.activeElement?.textContent).toBe(copy.skipToContent);
  await user.tab(); // The menu button, which wide windows hide.
  for (const name of [copy.nav.jobs, copy.nav.batches, copy.nav.together, copy.nav.profile]) {
    await user.tab();
    expect(document.activeElement?.textContent).toBe(name);
  }
  await user.keyboard("{Enter}");
  expect(document.activeElement).toBe(await heading(copy.profile.title));
});

test("the small menu opens, and closes after a choice or Escape", async () => {
  const { user } = openApp("/jobs");
  const button = await screen.findByRole("button", { name: copy.nav.menu });
  const links = document.getElementById("main-menu");
  expect(button.getAttribute("aria-expanded")).toBe("false");
  await user.click(button);
  expect(button.getAttribute("aria-expanded")).toBe("true");
  expect(links?.dataset.open).toBe("true");
  await user.keyboard("{Escape}");
  expect(links?.dataset.open).toBe("false");
  await user.click(button);
  await user.click(screen.getByRole("link", { name: copy.nav.batches }));
  await heading(copy.batches.title);
  expect(links?.dataset.open).toBe("false");
});

test("on one laptop, Settings explains what to do when searching has stopped", async () => {
  openApp("/settings", {
    "GET /api/session": { ...session, helper_here: true, helper_state: "off" },
    "GET /api/settings": {
      ...settings,
      connection: { ...settings.connection, state: "off", can_change: false, folder_known: false },
    },
  });
  await screen.findByText(copy.settings.checkHere);
  expect(screen.getAllByText(copy.helper.off(null)).length).toBeGreaterThan(0);
  await screen.findByRole("heading", { name: copy.settings.connection(null) });
  expect(document.body.textContent).not.toMatch(/Helper's laptop|has not used this folder/);
  await expectAccessible();
});

test("uses the Helper's name, the text size and the sample notice", async () => {
  openApp("/jobs", {
    "GET /api/session": {
      ...session,
      helper_name: "Alex",
      helper_state: "off",
      text_size: "extra_large",
      sample_data: true,
    },
  });
  await screen.findByText(copy.sampleData);
  expect(screen.getByText("Alex's laptop is off")).toBeTruthy();
  expect(document.documentElement.dataset.textSize).toBe("extra_large");
});

test("opens a job when a link outside the app is clicked", async () => {
  const { server, router } = openApp("/settings");
  await heading(copy.settings.title);
  server.publish({ topic: "open", path: "//evil.example" });
  server.publish({ topic: "open", path: "/jobs/42" });
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/jobs/42");
  });
});

test("loads data again when the server says it changed", async () => {
  const { server } = openApp("/jobs");
  await heading(copy.jobs.title);
  server.replies["GET /api/session"] = { ...session, helper_state: "working" };
  server.publish({ topic: "session", path: null });
  await screen.findByText(copy.helper.working);
});

test("says what to do when the window has lost its session", async () => {
  openApp("/jobs", { "GET /api/session": [401, problem("not_signed_in", "Open again")] });
  await heading(copy.start.signedOutTitle);
  await expectAccessible();
});

test("an unknown address shows the menu and a clear message", async () => {
  openApp("/nothing");
  await heading(copy.errors.notFoundTitle);
  expect(screen.getByRole("navigation")).toBeTruthy();
});

test("changes the text size at once and says it is saved", async () => {
  const { server, user } = openApp("/settings", {
    "PUT /api/settings": ({ body }) => ({ ...settings, ...(body as object) }),
  });
  await user.click(await screen.findByRole("radio", { name: "Extra large" }));
  await screen.findByText(copy.saved);
  expect(server.sent("PUT /api/settings")).toEqual([{ text_size: "extra_large" }]);
  expect(screen.getByRole<HTMLInputElement>("radio", { name: "Extra large" }).checked).toBe(true);
  await expectAccessible();
});

test("saves the Helper's name after leaving the field, but not without a change", async () => {
  const { server, user } = openApp("/settings", {
    "PUT /api/settings": ({ body }) => ({ ...settings, ...(body as object) }),
  });
  const field = await screen.findByRole("textbox", { name: copy.settings.helperName });
  await user.click(field);
  await user.tab();
  expect(server.sent("PUT /api/settings")).toEqual([]);
  await user.type(field, "Alex");
  await user.tab();
  await screen.findByText(copy.saved);
  expect(server.sent("PUT /api/settings")).toEqual([{ helper_name: "Alex" }]);
});

test("keeps the choice honest when saving fails", async () => {
  const { user } = openApp("/settings", {
    "PUT /api/settings": [500, problem("unexpected", "That did not work.")],
  });
  await user.click(await screen.findByRole("radio", { name: "Normal" }));
  expect((await screen.findByRole("alert")).textContent).toContain("That did not work.");
  expect(screen.getByRole<HTMLInputElement>("radio", { name: "Large" }).checked).toBe(true);
});
