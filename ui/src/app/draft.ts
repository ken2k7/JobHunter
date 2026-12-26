/** Text that saves itself while Dad types, and that can also change in another place. */
import { useEffect, useState } from "react";

import { useAutosave } from "./autosave";

export function useDraft(saved: string, save: (text: string) => Promise<unknown>) {
  const [text, setText] = useState(saved);
  const [seen, setSeen] = useState(saved);
  const [sent, setSent] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const { state, error, change, cancel, flush } = useAutosave((value: string) => {
    setSent(value);
    return save(value);
  });
  if (saved !== seen) {
    setSeen(saved);
    if (text === seen) {
      setText(saved); // Dad was not typing here, so he sees the new text.
    } else if (saved !== sent && saved !== text) {
      setConflict(true);
    }
  }
  useEffect(() => {
    if (conflict) {
      cancel(); // Nothing is saved until Dad has chosen.
    }
  }, [conflict, cancel]);
  return {
    text,
    state,
    /** The other text, when both were changed. */
    other: conflict ? saved : null,
    error: conflict ? null : error,
    type: (value: string) => {
      setText(value);
      if (!conflict) {
        change(value);
      }
    },
    retry: () => void flush(),
    keepMine: () => {
      setConflict(false);
      change(text);
      void flush();
    },
    useOther: () => {
      setConflict(false);
      setText(saved);
    },
  };
}
