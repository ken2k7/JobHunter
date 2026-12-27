/** What an answer did to the resume or the letter, exactly, with a way back (Section 18.4). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText, Mail, RotateCcw, Undo2 } from "lucide-react";

import { api, type Schema } from "../api/client";
import { keys } from "../app/data";
import { jobName } from "../app/jobs";
import { Button } from "../components/Button";
import { useToast } from "../components/Toast";
import { noChatText } from "../app/helper";
import { copy } from "../copy";
import { ChangeCard } from "../screens/jobs/JobTabs";

const words = copy.chat.changes;
type Change = Schema["ChatChange"];
type Props = {
  chatId: number;
  message: Schema["ChatMessage"];
  session: Schema["SessionInfo"];
  isBusy: boolean;
  onAgain: () => void;
};

export function OpenFile(props: { jobId: number; kind: Change["kind"]; name?: string }) {
  const toast = useToast();
  const open = useMutation({
    mutationFn: () =>
      api("post", "/api/jobs/{job_id}/open", {
        path: { job_id: props.jobId },
        body: { what: props.kind },
      }),
    onError: toast.error,
  });
  const isLetter = props.kind === "cover_letter";
  const Icon = isLetter ? Mail : FileText;
  const label = isLetter ? copy.chat.openLetter : copy.chat.openResume;
  return (
    <Button
      busy={open.isPending}
      icon={<Icon size="1.1em" aria-hidden="true" />}
      aria-label={props.name ? `${label}: ${props.name}` : undefined}
      onClick={() => {
        open.mutate();
      }}
    >
      {label}
    </Button>
  );
}

function title(change: Change): string {
  switch (change.state) {
    case "waiting":
    case "working":
      return words[change.state];
    case "done":
      return change.is_new ? words.newLetter : words.done[change.kind];
    default:
      return words[change.state][change.kind];
  }
}

function problemText(change: Change, session: Props["session"]): string {
  const { problem } = change;
  return problem === "not_signed_in" ||
    problem === "blocked_by_admin" ||
    problem === "not_installed"
    ? noChatText(session)
    : words.problems[problem ?? "unknown"];
}

function OneFile(props: {
  change: Change;
  session: Props["session"];
  /** In the chat for several resumes, each card says which one it is about. */
  name: string | undefined;
  isBusy: boolean;
  onUndo: () => void;
}) {
  const { change, name } = props;
  const changes = change.changes ?? [];
  return (
    <li className="chat-change" data-state={change.state}>
      {name ? (
        <>
          <h3>{name}</h3>
          <p>{title(change)}</p>
        </>
      ) : (
        <h2>{title(change)}</h2>
      )}
      {change.state === "failed" && <p>{problemText(change, props.session)}</p>}
      {change.undone && <p className="muted">{words.undone}</p>}
      {changes.length > 0 && !change.undone && (
        <details open={name === undefined}>
          <summary>{words.show(changes.length)}</summary>
          <ol className="change-list">
            {changes.map((one, index) => (
              <ChangeCard key={`${String(index)} ${one.what}`} change={one} />
            ))}
          </ol>
        </details>
      )}
      {change.not_done && change.not_done.length > 0 && (
        <div>
          <p className="chat-heading">{words.notDone}</p>
          <ul className="points">
            {change.not_done.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </div>
      )}
      {change.state === "done" && !change.undone && (
        <>
          {change.put_back && <p>{words.putBack}</p>}
          {change.was_edited && <p>{words.wasEdited}</p>}
          {change.file_name && !change.is_new && (
            <p className="muted small">{words.savedAs(change.file_name)}</p>
          )}
        </>
      )}
      {change.state === "done" && (
        <div className="row">
          <OpenFile jobId={change.job_id} kind={change.kind} {...(name && { name })} />
          {change.can_undo && (
            <Button
              busy={props.isBusy}
              icon={<Undo2 size="1.1em" aria-hidden="true" />}
              aria-label={name && words.undoName(name)}
              onClick={props.onUndo}
            >
              {words.undo}
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

export function ChangedFiles({ chatId, message, session, isBusy, onAgain }: Props) {
  const toast = useToast();
  const client = useQueryClient();
  const changes = message.changes ?? [];
  const undo = useMutation({
    mutationFn: (body: Schema["ToUndo"]) =>
      api("post", "/api/chats/{job_id}/messages/{message_id}/undo", {
        path: { job_id: chatId, message_id: message.id },
        body,
      }),
    onSuccess: (chat) => {
      client.setQueryData(keys.chat(chatId), chat);
    },
    onError: (error) => {
      toast.error(error);
      void client.invalidateQueries({ queryKey: keys.chat(chatId) });
    },
  });
  const canUndo = changes.filter((change) => change.can_undo);
  const isShared = new Set(changes.map((change) => change.job_id)).size > 1 || chatId === 0;
  return (
    <div className="chat-changes">
      <ul>
        {changes.map((change) => (
          <OneFile
            key={`${String(change.job_id)} ${change.kind}`}
            change={change}
            session={session}
            name={isShared ? jobName(change) : undefined}
            isBusy={isBusy || undo.isPending}
            onUndo={() => {
              undo.mutate({ job_id: change.job_id, kind: change.kind });
            }}
          />
        ))}
      </ul>
      <div className="row">
        {!isBusy && changes.some((change) => change.state === "failed") && (
          <Button icon={<RotateCcw size="1.1em" aria-hidden="true" />} onClick={onAgain}>
            {isShared ? words.tryFailed : copy.tryAgain}
          </Button>
        )}
        {canUndo.length > 1 && (
          <Button
            busy={isBusy || undo.isPending}
            icon={<Undo2 size="1.1em" aria-hidden="true" />}
            onClick={() => {
              undo.mutate({});
            }}
          >
            {words.undoAll}
          </Button>
        )}
      </div>
    </div>
  );
}
