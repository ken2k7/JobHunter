/** What Dad can do with a job. The menu, the row and the details all use this. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router";

import { api, type Schema } from "../api/client";
import { useAskLater } from "../components/FinishQuestion";
import { useToast } from "../components/Toast";
import { noChatText } from "./helper";
import { useSession } from "./data";
import { showSaved, useSetStatus, type JobRow } from "./jobs";

type Item = Schema["ToOpen"]["what"];

export function useJobActions(job: JobRow) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const { search } = useLocation();
  const toast = useToast();
  const session = useSession().data;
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
  const openPdf = useMutation({
    mutationFn: (what: Schema["ToPrint"]["what"]) =>
      api("post", "/api/jobs/{job_id}/pdf", { path: { job_id: job.id }, body: { what } }),
    onSuccess: (saved) => {
      showSaved(client, saved.job, saved.counts);
    },
    onError: toast.error,
  });
  const putBack = useMutation({
    mutationFn: () => api("post", "/api/jobs/{job_id}/put-back", { path: { job_id: job.id } }),
    onSuccess: (saved) => {
      showSaved(client, saved.job, saved.counts);
    },
    onError: toast.error,
  });
  const openChat = useMutation({
    mutationFn: () => api("post", "/api/windows/chat", { body: { job_id: job.id } }),
    onSuccess: ({ opened }) => {
      if (!opened) {
        // In a normal browser. The same name finds the window that is already open.
        const name = `chat-${String(job.id)}`;
        window.open(`/windows/chat/${String(job.id)}`, name, "popup,width=480,height=720")?.focus();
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
      if (session?.chat_ready) {
        openChat.mutate();
      } else {
        toast.say(noChatText(session));
      }
    },
    openPosting: () => {
      open.mutate("posting");
    },
    openResume: () => {
      open.mutate("resume");
    },
    openLetter: () => {
      open.mutate("cover_letter");
    },
    openNotes: () => {
      open.mutate("notes");
    },
    showFolder: () => {
      open.mutate("folder");
    },
    /** Only a laptop with Microsoft Word can make a PDF. */
    canMakePdf: session?.can_make_pdf ?? false,
    isMakingPdf: openPdf.isPending,
    openPdf: () => {
      openPdf.mutate("resume");
    },
    openLetterPdf: () => {
      openPdf.mutate("cover_letter");
    },
    isPuttingBack: putBack.isPending,
    /** Every line of Dad's own resume is there again. */
    putBack: () => {
      putBack.mutate();
    },
  };
}
