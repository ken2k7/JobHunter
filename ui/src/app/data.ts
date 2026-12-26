/** Loading, caching and refreshing data from the local server. */
import { QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useNavigate } from "react-router";

import { api, ApiError, type AppEvent } from "../api/client";
import { listen } from "../api/events";

export const keys = {
  session: ["session"],
  settings: ["settings"],
  profile: ["profile"],
  preview: ["profile", "preview"],
  contact: ["contact"],
  preferences: ["preferences"],
  employers: ["employers"],
  batches: ["batches"],
  files: ["files"], // New jobs and new batches both change the folders.
  jobs: ["jobs"],
  statuses: ["statuses"],
  excel: ["excel"],
  spend: ["spend"],
  data: ["data"],
  chat: (jobId: number) => ["chats", jobId],
} as const;

export function newQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // The server says when something changed, so data does not become old by itself.
        staleTime: Infinity,
        refetchOnWindowFocus: false,
        networkMode: "always",
        retry: (count, error) => count < 2 && error instanceof ApiError && error.retryable,
        retryDelay: 500,
      },
      mutations: { networkMode: "always" },
    },
  });
}

export function useSession() {
  return useQuery({ queryKey: keys.session, queryFn: () => api("get", "/api/session") });
}

export function useSettings() {
  return useQuery({ queryKey: keys.settings, queryFn: () => api("get", "/api/settings") });
}

export function useProfile() {
  return useQuery({ queryKey: keys.profile, queryFn: () => api("get", "/api/profile") });
}

export function useContact() {
  return useQuery({ queryKey: keys.contact, queryFn: () => api("get", "/api/contact") });
}

export function usePreferences() {
  return useQuery({ queryKey: keys.preferences, queryFn: () => api("get", "/api/preferences") });
}

export function useEmployers() {
  return useQuery({ queryKey: keys.employers, queryFn: () => api("get", "/api/employers") });
}

export function useBatches() {
  return useQuery({ queryKey: keys.batches, queryFn: () => api("get", "/api/batches") });
}

export function useStatuses() {
  return useQuery({ queryKey: keys.statuses, queryFn: () => api("get", "/api/statuses") });
}

export function useExcel() {
  return useQuery({ queryKey: keys.excel, queryFn: () => api("get", "/api/excel") });
}

/** The chat windows and Settings look again after each answer or when they are opened. */
export function useSpend() {
  return useQuery({
    queryKey: keys.spend,
    queryFn: () => api("get", "/api/spend"),
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
  });
}

/** Counted again each time, because it says what would be deleted. */
export function useDataInfo() {
  return useQuery({
    queryKey: keys.data,
    queryFn: () => api("get", "/api/data"),
    refetchOnMount: "always",
  });
}

/** The exact text that would be sent. It changes with the resume and the contact details. */
export function usePreview() {
  return useQuery({ queryKey: keys.preview, queryFn: () => api("post", "/api/profile/preview") });
}

/** Only screens of this app. The path comes from our own server, but check it anyway. */
export function isScreen(path: string | null | undefined): path is string {
  return typeof path === "string" && /^\/jobs\/\d+$/.test(path);
}

/** Keeps every screen up to date, and opens a job when a link outside the app is clicked. */
export function useLiveEvents(isWanted: boolean): void {
  const client = useQueryClient();
  const navigate = useNavigate();
  useEffect(() => {
    if (!isWanted) {
      return undefined;
    }
    const stop = new AbortController();
    const handle = (event: AppEvent) => {
      if (event.topic === "open") {
        if (isScreen(event.path)) {
          void navigate(event.path);
        }
      } else if (event.topic === "everything") {
        void client.invalidateQueries();
      } else {
        void client.invalidateQueries({ queryKey: [event.topic] });
        if (event.topic === "jobs" || event.topic === "batches") {
          void client.invalidateQueries({ queryKey: keys.files });
        }
      }
    };
    void listen(handle, stop.signal);
    return () => {
      stop.abort();
    };
  }, [client, navigate, isWanted]);
}
