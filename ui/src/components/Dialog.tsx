import * as Radix from "@radix-ui/react-dialog";
import type { ReactNode } from "react";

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
  open: boolean;
  onConfirm: () => void;
  onClose: () => void;
  children?: ReactNode;
};

/** Asks before something that is hard to undo. Escape and Cancel change nothing. */
export function ConfirmDialog(props: Props) {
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
        <Radix.Content className="dialog">
          <Radix.Title>{props.title}</Radix.Title>
          <Radix.Description>{props.text}</Radix.Description>
          {props.children}
          <div className="dialog-actions">
            <Button onClick={props.onClose}>{props.keep ?? copy.cancel}</Button>
            <Button
              kind={props.danger ? "danger" : "primary"}
              busy={props.busy ?? false}
              onClick={props.onConfirm}
            >
              {props.confirm}
            </Button>
          </div>
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
