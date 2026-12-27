import type { Schema } from "../api/client";
import { copy, type Helper } from "../copy";

/** Whose laptop does the searching. `null` is this one. */
export function helperOf(session: Schema["SessionInfo"] | undefined): Helper {
  return session?.helper_here ? null : (session?.helper_name ?? "");
}

type Session = Schema["SessionInfo"] | undefined;

/** Claude is used on this laptop, but it is not connected. */
export function needsClaude(session: Session): boolean {
  return Boolean(session?.claude) && session?.claude?.state !== "connected";
}

export function noChatText(session: Session): string {
  return session?.claude ? copy.jobs.noClaude : copy.jobs.noChat(helperOf(session));
}

/** Why new work can't start now. `null` when it only waits its turn. */
export function waitsFor(session: Session): string | null {
  if (["ready", "working", "resting"].includes(session?.helper_state ?? "")) {
    return null;
  }
  return needsClaude(session)
    ? copy.requests.needsClaude
    : copy.requests.offline(helperOf(session));
}
