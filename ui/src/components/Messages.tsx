import { Check, CircleAlert, Info, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { ApiError, OFFLINE } from "../api/client";
import { copy } from "../copy";
import { Button } from "./Button";

const ICONS = { info: Info, warning: TriangleAlert, error: CircleAlert };

export function Banner(props: {
  kind?: keyof typeof ICONS;
  /** Read aloud at once. Only for something that just happened. */
  announce?: boolean;
  action?: ReactNode;
  children: ReactNode;
}) {
  const kind = props.kind ?? "info";
  const Icon = ICONS[kind];
  return (
    <div className={`banner banner-${kind}`} role={props.announce ? "alert" : undefined}>
      <Icon size="1.35em" aria-hidden="true" />
      <p className="banner-text">{props.children}</p>
      {props.action}
    </div>
  );
}

/** Words for any error. The server's own messages are written for Dad. */
export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.code === OFFLINE ? copy.errors.offline : error.message || copy.errors.unexpected;
  }
  return copy.errors.unexpected;
}

export function ErrorBanner({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <Banner
      kind="error"
      announce
      action={onRetry && <Button onClick={onRetry}>{copy.tryAgain}</Button>}
    >
      {errorText(error)}
    </Banner>
  );
}

export type SaveState = "idle" | "saving" | "saved";

/** Always on the page, because a screen reader only announces changes inside it. */
export function SaveNote({ state }: { state: SaveState }) {
  return (
    <span className="save-note" role="status">
      {state === "saved" && (
        <>
          <Check size="1.1em" aria-hidden="true" />
          {copy.saved}
        </>
      )}
      {state === "saving" && copy.saving}
    </span>
  );
}
