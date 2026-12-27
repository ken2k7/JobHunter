/** The chat window of one job (SPEC.md Section 18). */
import { useMutation, useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { useEffect, useState } from "react";
import { useParams } from "react-router";

import { api, type Schema } from "../api/client";
import { useSession } from "../app/data";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/Messages";
import { ToastProvider, useToast } from "../components/Toast";
import { copy } from "../copy";
import { OpenFile } from "./ChangedFiles";
import { ClearChat } from "./ClearChat";
import { chatQuery, Conversation, type Chat } from "./Conversation";
import "./chat.css";

const words = copy.chat;

function Header({ chat, session }: { chat: Chat; session: Schema["SessionInfo"] }) {
  const toast = useToast();
  const [onTop, setOnTop] = useState(false);
  const path = { job_id: chat.job_id };
  const openPosting = useMutation({
    mutationFn: () =>
      api("post", "/api/jobs/{job_id}/open", { path, body: { what: "posting" as const } }),
    onError: toast.error,
  });
  const keep = useMutation({
    mutationFn: (on: boolean) =>
      api("post", "/api/windows/chat/on-top", { body: { job_id: chat.job_id, on } }),
    onSuccess: (answer, on) => {
      setOnTop(answer.opened && on);
    },
    onError: toast.error,
  });
  return (
    <header className="chat-header">
      <h1 tabIndex={-1}>{chat.title}</h1>
      <p className="muted">{chat.company}</p>
      <div className="chat-tools">
        <Button
          busy={openPosting.isPending}
          icon={<ExternalLink size="1.1em" aria-hidden="true" />}
          onClick={() => {
            openPosting.mutate();
          }}
        >
          {words.openPosting}
        </Button>
        <OpenFile jobId={chat.job_id} kind="resume" />
        {chat.has_letter && <OpenFile jobId={chat.job_id} kind="cover_letter" />}
        {session.has_window && (
          <label className="choice">
            <input
              type="checkbox"
              role="switch"
              checked={onTop}
              onChange={(event) => {
                keep.mutate(event.target.checked);
              }}
            />
            {words.keepOnTop}
          </label>
        )}
        <ClearChat chat={chat} text={words.clearText} />
      </div>
    </header>
  );
}

export function ChatScreen() {
  const jobId = Number(useParams().jobId);
  const session = useSession().data;
  const chat = useQuery({
    ...chatQuery(jobId),
    // This window gets no live events. It looks again when Dad comes back to it.
    refetchOnWindowFocus: "always",
  });
  const job = chat.data;
  useEffect(() => {
    if (job) {
      document.title = words.windowTitle(job.title, job.company);
    }
  }, [job]);
  if (!session || !job) {
    return (
      <main className="start-message" id="content" tabIndex={-1}>
        {chat.error ? <ErrorBanner error={chat.error} /> : <p role="status">{words.opening}</p>}
      </main>
    );
  }
  return (
    <ToastProvider>
      <div className="chat">
        <Header chat={job} session={session} />
        <Conversation chat={job} session={session} />
      </div>
    </ToastProvider>
  );
}
