import { expect, test } from "vitest";

import { moment, momentAlone, shortDay } from "./dates";

const noon = new Date(2026, 11, 26, 12, 0);
const at = (day: number, hour: number, year = 2026) =>
  new Date(year, 11, day, hour, 10).toISOString();

test("days are short, and only another year is named", () => {
  expect(shortDay("2026-12-22", noon)).toBe("22 Dec");
  expect(shortDay("2025-01-03", noon)).toBe("3 Jan 2025");
});

test("times use today and yesterday", () => {
  expect(moment(at(26, 15), noon)).toBe("today at 3:10 PM");
  expect(moment(at(25, 9), noon)).toBe("yesterday at 9:10 AM");
  expect(moment(at(22, 0), noon)).toBe("22 Dec at 12:10 AM");
  expect(moment(at(26, 9, 2025), noon)).toBe("26 Dec 2025 at 9:10 AM");
  expect(momentAlone(new Date().toISOString())).toMatch(/^Today at /);
});
