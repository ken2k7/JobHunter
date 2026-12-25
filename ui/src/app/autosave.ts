/** Saves while Dad types: a moment after the last change, one save at a time, latest wins. */
import { useCallback, useEffect, useRef, useState } from "react";

import type { SaveState } from "../components/Messages";

const PAUSE = 700;

export type Autosave<T> = {
  state: SaveState;
  error: unknown;
  change: (value: T) => void;
  /** Save now. ``false`` means that the last change could not be saved. */
  flush: () => Promise<boolean>;
};

export function useAutosave<T>(save: (value: T) => Promise<unknown>): Autosave<T> {
  const [state, setState] = useState<SaveState>("idle");
  const [error, setError] = useState<unknown>(null);
  const saver = useRef(save);
  const waiting = useRef<{ value: T } | null>(null);
  const running = useRef<Promise<boolean> | null>(null);
  const lastWorked = useRef(true);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    saver.current = save;
  }, [save]);

  const flush = useCallback(async (): Promise<boolean> => {
    clearTimeout(timer.current);
    const saveAll = async () => {
      while (waiting.current) {
        const { value } = waiting.current;
        waiting.current = null;
        setState("saving");
        try {
          await saver.current(value);
          lastWorked.current = true;
          setError(null);
        } catch (problem) {
          lastWorked.current = false;
          setError(problem);
        }
      }
      setState(lastWorked.current ? "saved" : "idle");
      return lastWorked.current;
    };
    if (!running.current && waiting.current) {
      running.current = saveAll().finally(() => {
        running.current = null;
      });
    }
    return running.current ?? lastWorked.current;
  }, []);

  const change = useCallback(
    (value: T) => {
      waiting.current = { value };
      setState("saving");
      clearTimeout(timer.current);
      timer.current = setTimeout(() => void flush(), PAUSE);
    },
    [flush],
  );

  useEffect(
    () => () => {
      void flush(); // Leaving the screen must not lose the last words.
    },
    [flush],
  );

  return { state, error, change, flush };
}
