/** Dad's own statuses in Settings (SPEC.md Section 10.3). */
import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import type { Schema } from "../../api/client";
import { copy } from "../../copy";
import { expectAccessible, openApp, problem, statuses } from "../../test-tools";

const button = (name: string) => screen.getByRole("button", { name });
const mine: Schema["Status"] = {
  id: "custom_1",
  label: "Phone call",
  color: "purple",
  is_builtin: false,
  is_archived: false,
  job_count: 2,
};

test("a new status needs a new name", async () => {
  let all = statuses;
  let answer: object | [number, object] = [
    409,
    problem("duplicate", "You already have a status with this name.", [
      { path: "label", problem: "duplicate_status" },
    ]),
  ];
  const { server, user } = openApp("/settings", {
    "GET /api/statuses": () => ({ statuses: all }),
    "POST /api/statuses": () => answer,
  });
  await user.click(await screen.findByRole("button", { name: copy.statuses.add }));
  const name = screen.getByLabelText(copy.statuses.name);
  expect(document.activeElement).toBe(name);
  await user.type(name, "Applied");
  await user.click(screen.getByRole("radio", { name: copy.statuses.colors.purple }));
  await user.keyboard("{Enter}");
  await screen.findByText(copy.problems.duplicate_status ?? "");
  expect(name.getAttribute("aria-invalid")).toBe("true");
  await expectAccessible();

  all = [...statuses, mine];
  answer = { statuses: all };
  await user.clear(name);
  await user.type(name, "Phone call");
  await user.click(button(copy.statuses.save));
  await screen.findByText("Phone call");
  expect(server.sent("POST /api/statuses")[1]).toEqual({ label: "Phone call", color: "purple" });
});

test("only Dad's own statuses can be changed, moved and archived", async () => {
  let all = [...statuses, mine];
  const { server, user } = openApp("/settings", {
    "GET /api/statuses": () => ({ statuses: all }),
    "PATCH /api/statuses/custom_1": ({ body }: { body: unknown }) => {
      all = [...statuses, { ...mine, ...(body as object) }];
      return { statuses: all };
    },
  });
  await screen.findByText("Phone call");
  expect(screen.queryByRole("button", { name: copy.statuses.editName("Applied") })).toBeNull();
  expect(button(copy.statuses.down("Phone call")).getAttribute("aria-disabled")).toBe("true");
  await user.click(button(copy.statuses.up("Phone call")));
  await user.click(button(copy.statuses.editName("Phone call")));
  await user.clear(screen.getByLabelText(copy.statuses.name));
  await user.type(screen.getByLabelText(copy.statuses.name), "First call{Enter}");
  await screen.findByText("First call");
  await user.click(button(copy.statuses.archiveName("First call")));
  const item = (await screen.findByText(copy.statuses.archived)).closest("li");
  expect(within(item as HTMLElement).getAllByRole("button")).toHaveLength(1);
  await waitFor(() => {
    expect(server.sent("PATCH /api/statuses/custom_1")).toEqual([
      { position: 4 },
      { label: "First call", color: "purple" },
      { is_archived: true },
    ]);
  });
});
