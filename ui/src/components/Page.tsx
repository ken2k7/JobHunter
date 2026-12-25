import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useLocation } from "react-router";

import { copy } from "../copy";

/** A screen with one heading. The heading takes focus, so a screen reader starts there. */
export function Page(props: { title: string; actions?: ReactNode; children: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const isFirstScreen = useLocation().key === "default";
  // Together with the screen, not a moment later: a key press must never land in between.
  useLayoutEffect(() => {
    document.title = `${props.title} - ${copy.appName}`;
  }, [props.title]);
  useLayoutEffect(() => {
    if (!isFirstScreen) {
      heading.current?.focus();
    }
    // Only when the screen opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <div className="page">
      <header className="page-header">
        <h1 ref={heading} tabIndex={-1}>
          {props.title}
        </h1>
        {props.actions}
      </header>
      {props.children}
    </div>
  );
}
