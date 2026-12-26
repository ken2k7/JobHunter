import * as Radix from "@radix-ui/react-dialog";
import { useRef, type ReactNode } from "react";

import { copy } from "../copy";
import { Button } from "./Button";

type Props = {
  title: string;
  text: string;
  confirm: string;
  /** Words for "change nothing", when "Cancel" could be misunderstood. */
  keep?: string;
  danger?: boolean;
  busy?: boolean;
  /** Something must be chosen or loaded first. */
  unavailable?: boolean;
  open: boolean;
  onConfirm: () => void;
  onClose: () => void;
  children?: ReactNode;
};

/** A question or a side window in front of everything else. Escape closes it. */
export function Dialog(props: {
  title: string;
  text: string;
  kind?: "dialog" | "drawer";
  open: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const cameFrom = useRef<Element | null>(null);
  return (
    <Radix.Root
      open={props.open}
      onOpenChange={(open) => {
        if (!open) {
          props.onClose();
        }
      }}
    >
      <Radix.Portal>
        <Radix.Overlay className="dialog-cover" />
        <Radix.Content
          className={props.kind ?? "dialog"}
          onOpenAutoFocus={() => {
            cameFrom.current = document.activeElement;
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (cameFrom.current instanceof HTMLElement) {
              cameFrom.current.focus(); // Back to the button that opened this.
            }
          }}
        >
          <Radix.Title>{props.title}</Radix.Title>
          <Radix.Description>{props.text}</Radix.Description>
          {props.children}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}

/** Asks before something that is hard to undo. Escape and Cancel change nothing. */
export function ConfirmDialog(props: Props) {
  return (
    <Dialog title={props.title} text={props.text} open={props.open} onClose={props.onClose}>
      {props.children}
      <div className="dialog-actions">
        <Button onClick={props.onClose}>{props.keep ?? copy.cancel}</Button>
        <Button
          kind={props.danger ? "danger" : "primary"}
          busy={props.busy ?? false}
          unavailable={props.unavailable ?? false}
          onClick={props.onConfirm}
        >
          {props.confirm}
        </Button>
      </div>
    </Dialog>
  );
}
