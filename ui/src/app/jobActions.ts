/** What Dad can do with a job. The menu, the row and the details all use this. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router";

import { api, type Schema } from "../api/client";
import { useAskLater } from "../components/FinishQuestion";
import { useToast } from "../components/Toast";
import { copy } from "../copy";
import { useSession } from "./data";
import { showSaved, useSetStatus, type JobRow } from "./jobs";

type Item = Schema["ToOpen"]["what"];

export function useJobActions(job: JobRow) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const { search } = useLocation();
  const toast = useToast();
  const helper = useSession().data?.helper_name ?? "";
  const askLater = useAskLater();
  const { setStatus, shown } = useSetStatus(job);
  const open = useMutation({
    mutationFn: (what: Item) =>
      api("post", "/api/jobs/{job_id}/open", { path: { job_id: job.id }, body: { what } }),
    onSuccess: (saved, what) => {
      showSaved(client, saved.job, saved.counts);
      if (what === "posting") {
        askLater(saved.job);
      }
    },
    onError: toast.error,
  });
  const showDetails = (state?: { focus: "note" }) => {
    void navigate({ pathname: `/jobs/${String(job.id)}`, search }, { state });
  };
  return {
    status: shown,
    setStatus,
    isOpening: open.isPending,
    showDetails: () => {
      showDetails();
    },
    addNote: () => {
      showDetails({ focus: "note" });
    },
    ask: () => {
      toast.say(copy.jobs.noChat(helper));
    },
    openPosting: () => {
      open.mutate("posting");
    },
    openResume: () => {
      open.mutate("resume");
    },
    showFolder: () => {
      open.mutate("folder");
    },
  };
}
