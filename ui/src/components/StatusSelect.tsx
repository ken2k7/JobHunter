import type { KeyboardEvent } from "react";

import { useChoices, type JobRow, useSetStatus, jobName } from "../app/jobs";
import { copy } from "../copy";

/**
 * On Windows, an arrow key or a letter changes a closed list at once. Each step would be saved,
 * so these keys open the list instead, and Enter chooses.
 */
function openInstead(event: KeyboardEvent<HTMLSelectElement>) {
  const wouldChange =
    ["ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"].includes(event.key) ||
    (event.key.length === 1 && event.key !== " " && !event.ctrlKey && !event.metaKey);
  if (wouldChange && !event.altKey && "showPicker" in event.currentTarget) {
    event.preventDefault();
    try {
      event.currentTarget.showPicker();
    } catch {
      // The browser only allows it right after a key press. Then nothing changes.
    }
  }
}

export function StatusSelect({ job, id }: { job: JobRow; id?: string }) {
  const { setStatus, shown } = useSetStatus(job);
  const choices = useChoices(shown);
  const color = choices.find((status) => status.id === shown)?.color ?? "grey";
  return (
    <select
      className={`status-select status-${color}`}
      id={id}
      aria-label={id ? undefined : copy.jobs.statusOf(jobName(job))}
      value={shown}
      onKeyDown={openInstead}
      onChange={(event) => {
        setStatus(event.target.value);
      }}
    >
      {choices.map((status) => (
        <option key={status.id} value={status.id}>
          {status.label}
        </option>
      ))}
    </select>
  );
}
