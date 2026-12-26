/** The job list and changes to one job. */
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import { api, ApiError, type Schema } from "../api/client";
import { useToast } from "../components/Toast";
import { copy } from "../copy";
import { keys, useStatuses } from "./data";

export type JobRow = Schema["JobRow"];
export type JobDetails = Schema["JobDetails"];
export type Status = Schema["Status"];
type JobList = Schema["JobList"];
type Change = Omit<Schema["JobChange"], "updated_at">;

const LISTS = [...keys.jobs, "list"];
const jobKey = (id: number) => [...keys.jobs, id];

export const jobName = (job: Pick<JobRow, "title" | "company">) => `${job.title}, ${job.company}`;

// --- Filters ---

const SORTS = ["best", "company", "-company", "match", "-match", "status", "-status"] as const;
const MATCHES = ["strong", "good", "stretch"] as const;
const FILTERS = ["search", "status", "match", "batch"] as const;
export type Sort = (typeof SORTS)[number];
export type FilterName = (typeof FILTERS)[number];

/** The filters are part of the address, so they are still there after a job was open. */
export function useJobFilters() {
  const [params, setParams] = useSearchParams();
  const read = (name: string) => params.get(name) ?? "";
  const values = {
    search: read("search"),
    status: read("status"),
    match: MATCHES.find((match) => match === read("match")) ?? "",
    batch: /^\d+$/.test(read("batch")) ? Number(read("batch")) : null,
    sort: SORTS.find((sort) => sort === read("sort")) ?? "best",
  } as const;
  const set = (changes: Partial<Record<FilterName | "sort", string>>) => {
    setParams(
      (old) => {
        const next = new URLSearchParams(old);
        for (const [name, value] of Object.entries(changes)) {
          if (value) {
            next.set(name, value);
          } else {
            next.delete(name);
          }
        }
        return next;
      },
      { replace: true },
    );
  };
  return {
    values,
    set,
    isFiltered: FILTERS.some((name) => params.has(name)),
    clear: () => {
      set({ search: "", status: "", match: "", batch: "" });
    },
  };
}

export function useJobs(filters: ReturnType<typeof useJobFilters>["values"]) {
  return useInfiniteQuery({
    queryKey: [...LISTS, filters],
    queryFn: ({ pageParam }) =>
      api("get", "/api/jobs", { query: { ...filters, offset: pageParam } }),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset,
    placeholderData: keepPreviousData, // The old rows stay until the new ones are here.
  });
}

export function useJob(id: number) {
  return useQuery({
    queryKey: jobKey(id),
    queryFn: () => api("get", "/api/jobs/{job_id}", { path: { job_id: id } }),
  });
}

// --- Changes ---

/**
 * Shows the saved job everywhere. The rows keep their places, because a row that jumps away
 * while Dad is looking at it is confusing. The order is right again the next time.
 */
export function showSaved(client: QueryClient, job: JobDetails, counts?: Record<string, number>) {
  client.setQueryData(jobKey(job.id), job);
  client.setQueriesData<InfiniteData<JobList>>(
    { queryKey: LISTS },
    (data) =>
      data && {
        ...data,
        pages: data.pages.map((page) => ({
          ...page,
          counts: counts ?? page.counts,
          jobs: page.jobs.map((row) => (row.id === job.id ? { ...row, ...job } : row)),
        })),
      },
  );
  void client.invalidateQueries({ queryKey: LISTS, refetchType: "none" });
  void client.invalidateQueries({ queryKey: keys.statuses, refetchType: "none" });
}

/** The job as Dad sees it now. The list is always on the screen, so its row is the newest. */
function shownJob(client: QueryClient, id: number): Partial<JobDetails> {
  const details = client.getQueryData<JobDetails>(jobKey(id));
  for (const [, data] of client.getQueriesData<InfiniteData<JobList>>({
    queryKey: LISTS,
    type: "active",
  })) {
    const row = data?.pages.flatMap((page) => page.jobs).find((job) => job.id === id);
    if (row) {
      return { ...details, ...row };
    }
  }
  return details ?? {};
}

export const latestJob = (error: unknown) =>
  error instanceof ApiError && error.latest ? (error.latest as unknown as JobDetails) : null;

/** Changes to one job wait for each other, so each one knows the version before it. */
export function useChangeJob(id: number) {
  const client = useQueryClient();
  return useMutation({
    scope: { id: `job-${String(id)}` },
    mutationFn: async (change: Change) => {
      const send = (updated_at: string) =>
        api("patch", "/api/jobs/{job_id}", {
          path: { job_id: id },
          body: { ...change, updated_at },
        });
      const shown = shownJob(client, id);
      try {
        return await send(shown.updated_at ?? "");
      } catch (error) {
        const latest = latestJob(error);
        const names = Object.keys(change) as (keyof Change)[];
        if (latest && names.every((name) => latest[name] === shown[name])) {
          // Another part of the job was changed. Saving this part loses nothing.
          return await send(latest.updated_at);
        }
        throw error;
      }
    },
    onSuccess: ({ job, counts }) => {
      showSaved(client, job, counts);
    },
    onError: (error) => {
      const latest = latestJob(error);
      if (latest) {
        showSaved(client, latest);
      }
    },
  });
}

/** Statuses that can be chosen now, and the one that the job has. */
export function useChoices(current?: string): Status[] {
  const all = useStatuses().data?.statuses ?? [];
  return all.filter((status) => !status.is_archived || status.id === current);
}

/** Saves at once and offers Undo for eight seconds. */
export function useSetStatus(job: JobRow) {
  const change = useChangeJob(job.id);
  const toast = useToast();
  const statuses = useStatuses().data?.statuses ?? [];
  const setStatus = (status_id: string) => {
    if (status_id === job.status_id) {
      return;
    }
    const before = { status_id: job.status_id, applied_on: job.applied_on };
    const label = statuses.find((status) => status.id === status_id)?.label ?? "";
    // These also run when the row or the question that asked for it is gone by then.
    change.mutateAsync({ status_id }).then(() => {
      toast.undo(copy.jobs.changed(jobName(job), label), () => {
        change.mutateAsync(before).catch(toast.error);
      });
    }, toast.error);
  };
  return { setStatus, shown: (change.isPending && change.variables.status_id) || job.status_id };
}
