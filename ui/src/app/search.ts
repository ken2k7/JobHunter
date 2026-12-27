/** Starting a search and knowing how the last one went. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, type Schema } from "../api/client";
import { copy } from "../copy";
import { keys } from "./data";

export type Batch = Schema["BatchInfo"];

export function useStartSearch() {
  const client = useQueryClient();
  return useMutation({
    /** ``instructions`` are for this search only. */
    mutationFn: (instructions: string) => api("post", "/api/batches", { body: { instructions } }),
    onSuccess: (batches) => {
      client.setQueryData(keys.batches, batches);
    },
  });
}

/** Whole minutes since ``since``. It counts by itself while it is on the screen. */
export function useMinutes(since: string): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 10_000);
    return () => {
      clearInterval(timer);
    };
  }, []);
  return Math.max(0, Math.floor((now - Date.parse(since)) / 60_000));
}

/** Section 17.8. The same words are in ``services/batches.py`` for the notification. */
export function resultText(batch: Batch): string | null {
  switch (batch.outcome) {
    case "ready":
      return copy.search.ready(batch.job_count);
    case "few":
      return copy.search.few(batch.job_count);
    case "none":
      return copy.search.none;
    case "partial":
      return copy.search.partial(batch.job_count, batch.websites_failed);
    case "failed":
      return copy.search.failed;
    default:
      return null;
  }
}

/** Where Dad can add what a search still needs. */
export function missingFor(code: string): { label: string; to: string } | null {
  switch (code) {
    case "no_approved_profile":
    case "no_contact":
      return { label: copy.search.toProfile, to: "/profile" };
    case "no_preferences":
      return { label: copy.search.toLookingFor, to: "/profile/looking-for" };
    case "not_connected":
    case "folder_missing":
    case "folder_not_writable":
      return { label: copy.search.toSettings, to: "/settings" };
    default:
      return null;
  }
}
