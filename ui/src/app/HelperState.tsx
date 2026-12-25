import {
  CircleAlert,
  CircleCheck,
  FolderX,
  LoaderCircle,
  PowerOff,
  type LucideIcon,
} from "lucide-react";

import type { Schema } from "../api/client";
import { copy } from "../copy";

type State = Schema["SessionInfo"]["helper_state"];

const ICONS: Record<State, LucideIcon> = {
  ready: CircleCheck,
  working: LoaderCircle,
  off: PowerOff,
  needs_help: CircleAlert,
  not_connected: FolderX,
  folder_missing: FolderX,
  update_needed: CircleAlert,
};

export function helperText(state: State, name: string): string {
  const words: Record<State, string> = {
    ready: copy.helper.ready,
    working: copy.helper.working,
    off: copy.helper.off(name),
    needs_help: copy.helper.needsHelp(name),
    not_connected: copy.helper.notConnected,
    folder_missing: copy.helper.folderMissing,
    update_needed: copy.helper.updateNeeded,
  };
  return words[state];
}

export function HelperState({ state, name }: { state: State; name: string }) {
  const Icon = ICONS[state];
  return (
    <p className="helper-state" role="status">
      <Icon size="1.2em" aria-hidden="true" />
      {helperText(state, name)}
    </p>
  );
}
