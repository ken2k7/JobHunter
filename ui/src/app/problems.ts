/** Turns field problems from the server into words beside the right field. */
import { ApiError } from "../api/client";
import { copy } from "../copy";

export type Problems = Record<string, string>;

export function problemText(problem: string): string {
  return copy.problems[problem] ?? copy.problems.other ?? "";
}

/** One sentence for each path, such as ``experience.0.title``. */
export function problemsOf(error: unknown): Problems {
  const found: Problems = {};
  for (const { path, problem } of error instanceof ApiError ? (error.fields ?? []) : []) {
    found[path] ??= problemText(problem);
  }
  return found;
}

/** The first problem of a list or of any item in it. */
export function problemIn(problems: Problems, list: string): string | undefined {
  return Object.entries(problems).find(
    ([path]) => path === list || path.startsWith(`${list}.`),
  )?.[1];
}

/**
 * Rows can move while a save is on its way, so problems belong to an item's ID and not to
 * its place: ``experience.0.title`` becomes ``E1.title``.
 */
export function problemsById(problems: Problems, sent: unknown): Problems {
  const found: Problems = {};
  for (const [path, text] of Object.entries(problems)) {
    let at: unknown = sent;
    let owner = "";
    let rest: string[] = [];
    for (const part of path.split(".")) {
      at = typeof at === "object" && at !== null ? (at as Record<string, unknown>)[part] : null;
      rest.push(part);
      if (typeof at === "object" && at !== null && "id" in at && typeof at.id === "string") {
        owner = at.id;
        rest = [];
      }
    }
    found[[owner, ...rest].filter(Boolean).join(".")] ??= text;
  }
  return found;
}
