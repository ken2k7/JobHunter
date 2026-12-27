import { expect, test } from "vitest";

import { problemsById } from "../../app/problems";
import { nextId, withoutEmptyRows, type Profile } from "./facts";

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

test("empty lines and empty parts are not saved, and projects stay", () => {
  const profile: Profile = {
    schema_version: 1,
    headline: "Supervisor",
    summary_facts: [],
    experience: [],
    education: [],
    skills: [],
    certifications: [],
    languages: [],
    other_sections: [
      {
        id: "O1",
        title: "Projects",
        items: [
          { id: "O1I1", text: "A drone" },
          { id: "O1I2", text: " " },
        ],
      },
      { id: "O2", title: "", items: [] },
    ],
  };
  expect(withoutEmptyRows(profile).other_sections).toEqual([
    { id: "O1", title: "Projects", items: [{ id: "O1I1", text: "A drone" }] },
  ]);
  expect(problemsById({ "other_sections.0.items.1.text": "e" }, profile)).toEqual({
    "O1I2.text": "e",
  });
});
