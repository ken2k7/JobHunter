/** One menu for a right-click, the "..." button and Shift+F10 (Section 17.4). */
import * as Menu from "@radix-ui/react-context-menu";
import { Check, ChevronRight, Ellipsis } from "lucide-react";
import { useRef, type ReactElement } from "react";

import type { useJobActions } from "../app/jobActions";
import { jobName, useChoices, type JobRow } from "../app/jobs";
import { copy } from "../copy";
import { Button } from "./Button";

/** Opens the menu of the row that contains this element, beside the element. */
function openMenuAt(element: Element): void {
  const place = element.getBoundingClientRect();
  element.dispatchEvent(
    new MouseEvent("contextmenu", {
      bubbles: true,
      cancelable: true,
      clientX: place.left,
      clientY: place.bottom,
    }),
  );
}

export function MenuButton({ job }: { job: JobRow }) {
  return (
    <Button
      className="icon-button"
      icon={<Ellipsis size="1.25em" aria-hidden="true" />}
      aria-label={copy.jobs.moreFor(jobName(job))}
      aria-haspopup="menu"
      onClick={(event) => {
        openMenuAt(event.currentTarget);
      }}
    />
  );
}

type Props = {
  job: JobRow;
  actions: ReturnType<typeof useJobActions>;
  children: ReactElement;
};

export function JobMenu({ job, actions, children }: Props) {
  const choices = useChoices(actions.status);
  const wantsNote = useRef(false);
  const items = [
    [copy.jobs.ask, actions.ask],
    [copy.jobs.openPosting, actions.openPosting],
    [copy.jobs.openResume, actions.openResume],
    [copy.jobs.showFolder, actions.showFolder],
  ] as const;
  return (
    <Menu.Root>
      <Menu.Trigger
        asChild
        onKeyDown={(event) => {
          // Not every computer turns these keys into a right-click by itself.
          if ((event.key === "F10" && event.shiftKey) || event.key === "ContextMenu") {
            event.preventDefault();
            openMenuAt(event.target as Element);
          }
        }}
      >
        {children}
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="menu"
          collisionPadding={8}
          aria-label={jobName(job)}
          onCloseAutoFocus={(event) => {
            if (wantsNote.current) {
              // The menu would give the focus back to the row. The note needs it now.
              wantsNote.current = false;
              event.preventDefault();
              actions.addNote();
            }
          }}
        >
          {items.map(([label, run]) => (
            <Menu.Item key={label} className="menu-item" onSelect={run}>
              {label}
            </Menu.Item>
          ))}
          <Menu.Sub>
            <Menu.SubTrigger className="menu-item">
              {copy.jobs.changeStatus}
              <ChevronRight size="1.1em" aria-hidden="true" />
            </Menu.SubTrigger>
            <Menu.Portal>
              <Menu.SubContent className="menu" collisionPadding={8}>
                <Menu.RadioGroup value={actions.status} onValueChange={actions.setStatus}>
                  {choices.map((status) => (
                    <Menu.RadioItem key={status.id} value={status.id} className="menu-item">
                      {status.label}
                      <Menu.ItemIndicator>
                        <Check size="1.1em" aria-hidden="true" />
                      </Menu.ItemIndicator>
                    </Menu.RadioItem>
                  ))}
                </Menu.RadioGroup>
              </Menu.SubContent>
            </Menu.Portal>
          </Menu.Sub>
          <Menu.Item
            className="menu-item"
            onSelect={() => {
              wantsNote.current = true;
            }}
          >
            {copy.jobs.addNote}
          </Menu.Item>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
