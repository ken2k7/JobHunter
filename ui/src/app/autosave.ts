/** Saves while Dad types: a moment after the last change, one save at a time, latest wins. */
import { useCallback, useEffect, useRef, useState } from "react";

import type { SaveState } from "../components/Messages";

const PAUSE = 700;

export type Autosave<T> = {
  state: SaveState;
  error: unknown;
  change: (value: T) => void;
  /** Forget a change that is still waiting. */
  cancel: () => void;
  /** Save now, also a change that failed before. ``false`` means that it is still not saved. */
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
    const hasNewer = () => waiting.current !== null;
    const saveAll = async () => {
      while (waiting.current) {
        const next = waiting.current;
        waiting.current = null;
        setState("saving");
        try {
          await saver.current(next.value);
          lastWorked.current = true;
          setError(null);
        } catch (problem) {
          lastWorked.current = false;
          setError(problem);
          if (!hasNewer()) {
            waiting.current = next; // Kept for the next try.
            break;
          }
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

  const cancel = useCallback(() => {
    clearTimeout(timer.current);
    waiting.current = null;
    lastWorked.current = true;
    setState("idle");
    setError(null);
  }, []);

  useEffect(
    () => () => {
      void flush(); // Leaving the screen must not lose the last words.
    },
    [flush],
  );

  return { state, error, change, cancel, flush };
}
