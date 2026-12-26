import type { Schema } from "../api/client";
import type { Helper } from "../copy";

/** Whose laptop does the searching. `null` is this one. */
export function helperOf(session: Schema["SessionInfo"] | undefined): Helper {
  return session?.helper_here ? null : (session?.helper_name ?? "");
}
