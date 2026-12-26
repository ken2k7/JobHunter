import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { copy } from "../../copy";
import { expectAccessible, openApp, settings, spend } from "../../test-tools";

const words = copy.spend;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("Settings shows this month's use", async () => {
  openApp("/settings");
  expect(
    await screen.findByText("This month the chat has used 1.25 QAR of its 20 QAR limit."),
  ).toBeTruthy();
  await expectAccessible();
});

test("the warning and the stop have the words of the spec", async () => {
  let state: "warning" | "stopped" = "warning";
  openApp("/settings", { "GET /api/spend": () => ({ ...spend, state, used_qar: 15 }) });
  await screen.findByText("AI chat has used 15 QAR of its 20 QAR monthly limit.");
  cleanup();
  state = "stopped";
  openApp("/settings", { "GET /api/spend": () => ({ ...spend, state, used_qar: 19.9 }) });
  await screen.findByText("AI chat has reached its monthly limit. It starts again on the 1st.");
});

test("the free tier shows a count and no money", async () => {
  openApp("/settings", { "GET /api/spend": { ...spend, is_free: true } });
  expect(await screen.findByText(/This month you asked 9 questions/)).toBeTruthy();
  expect(screen.queryByText(/This month the chat has used/)).toBeNull();
});

test("limits are checked, and changing them asks first", async () => {
  const { server, user } = openApp("/settings", { "PUT /api/settings": settings });
  await user.click(await screen.findByText(words.forHelper));
  const warnAt = screen.getByRole("textbox", { name: words.warnAt });
  const stopAt = screen.getByRole("textbox", { name: words.stopAt });
  await user.clear(warnAt);
  expect(screen.getByText(words.notANumber)).toBeTruthy();
  await user.type(warnAt, "25");
  expect(screen.getByText(words.tooHigh)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: words.save }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.clear(stopAt);
  await user.type(stopAt, "30,5");
  await user.click(screen.getByRole("checkbox", { name: words.isFree }));
  await user.selectOptions(screen.getByRole("combobox", { name: words.model }), [
    "gemini-3.5-flash-lite",
  ]);
  await expectAccessible();
  await user.click(screen.getByRole("button", { name: words.save }));
  const dialog = await screen.findByRole("dialog");
  expect(server.sent("PUT /api/settings")).toEqual([]);
  await user.click(within(dialog).getByRole("button", { name: words.save }));
  await waitFor(() => {
    expect(server.sent("PUT /api/settings")).toEqual([
      {
        chat_warning_qar: 25,
        chat_stop_qar: 30.5,
        chat_free_tier: true,
        chat_model: "gemini-3.5-flash-lite",
      },
    ]);
  });
});
