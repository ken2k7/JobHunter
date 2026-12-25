import { expect, test } from "vitest";

import { problemsById } from "../../app/problems";
import { nextId } from "./facts";

test("a new ID is never one that is in use", () => {
  expect(nextId("E1B", [])).toBe("E1B1");
  expect(nextId("E1B", [{ id: "E1B2" }, { id: "E1B10" }, { id: "E1B9" }])).toBe("E1B11");
  expect(nextId("E", [{ id: "E1" }, { id: "extra" }, { id: "Ex" }])).toBe("E2");
});

test("a problem belongs to the item, not to its place", () => {
  const sent = { headline: "", experience: [{ id: "E7", title: "", bullets: [{ id: "E7B3" }] }] };
  const paths = {
    headline: "a",
    "experience.0.title": "b",
    "experience.0.bullets.0.text": "c",
    "experience.4.title": "d",
  };
  expect(problemsById(paths, sent)).toEqual({
    headline: "a",
    "E7.title": "b",
    "E7B3.text": "c",
    "experience.4.title": "d",
  });
});
