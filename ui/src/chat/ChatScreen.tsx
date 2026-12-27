/** The chat window of one job (SPEC.md Section 18). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, RotateCcw, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router";

import { api, ApiError, type Schema } from "../api/client";
import { keys, useSession, useSpend } from "../app/data";
import { Button } from "../components/Button";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Banner, ErrorBanner } from "../components/Messages";
import { ToastProvider, useToast } from "../components/Toast";
import { noChatText } from "../app/helper";
import { copy } from "../copy";
import { SpendNote } from "../screens/settings/AiChat";
import { AnswerText, CopyButton } from "./Answer";
import { Composer } from "./Composer";
import { ask, encode, type Piece } from "./stream";
import "./chat.css";

const words = copy.chat;
type Chat = Schema["ChatInfo"];
type Message = Schema["ChatMessage"];
type Live = { question: string; hadImage: boolean; answer: string };
type Secret = keyof typeof words.secrets;

function Header({ chat, session }: { chat: Chat; session: Schema["SessionInfo"] }) {
  const toast = useToast();
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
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
  const clear = useMutation({
    mutationFn: () => api("delete", "/api/chats/{job_id}", { path }),
    onSuccess: (empty) => {
      client.setQueryData(keys.chat(chat.job_id), empty);
      setAsking(false);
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
        {chat.messages.length > 0 && (
          <Button
            kind="quiet"
            icon={<Trash2 size="1.1em" aria-hidden="true" />}
            onClick={() => {
              setAsking(true);
            }}
          >
            {words.clear}
          </Button>
        )}
      </div>
      <ConfirmDialog
        title={words.clearTitle}
        text={words.clearText}
        confirm={words.clear}
        danger
        busy={clear.isPending}
        open={asking}
        onConfirm={() => {
          clear.mutate();
        }}
        onClose={() => {
          setAsking(false);
        }}
      />
    </header>
  );
}

function Question({ text, hadImage }: { text: string; hadImage: boolean }) {
  return (
    <li className="chat-question">
      <span className="visually-hidden">{words.you}</span>
      {hadImage && <p className="small muted">{words.withPicture}</p>}
      {text && <p>{text}</p>}
    </li>
  );
}

function Answer(props: { message: Message; onAgain: (() => void) | undefined }) {
  const { text, state } = props.message;
  return (
    <li className="chat-answer">
      <span className="visually-hidden">{words.answer}</span>
      {text && <AnswerText text={text} />}
      {state === "stopped" && <p className="small muted">{words.stopped}</p>}
      {state === "failed" && <p className="small muted">{words.failed}</p>}
      <div className="row">
        {text && <CopyButton text={text} />}
        {props.onAgain && (
          <Button
            kind="quiet"
            icon={<RotateCcw size="1.1em" aria-hidden="true" />}
            onClick={props.onAgain}
          >
            {copy.tryAgain}
          </Button>
        )}
      </div>
    </li>
  );
}

/** Asks, and shows the words while they arrive. */
function useAnswer(chat: Chat) {
  const client = useQueryClient();
  const [live, setLive] = useState<Live | null>(null);
  const [problem, setProblem] = useState<Piece["code"]>(null);
  const send = useMutation({
    mutationFn: async (given: {
      message: Schema["NewMessage"];
      picture: File | null;
      live: Omit<Live, "answer">;
      onAccepted: () => void;
    }) => {
      setProblem(null);
      const image = given.picture && (await encode(given.picture));
      let answer = "";
      const { finished } = await ask(chat.job_id, { ...given.message, image }, (text) => {
        answer += text;
        setLive({ ...given.live, answer });
      });
      given.onAccepted();
      setLive({ ...given.live, answer });
      const last = await finished;
      await client.refetchQueries({ queryKey: keys.chat(chat.job_id) });
      void client.invalidateQueries({ queryKey: keys.spend });
      setLive(null);
      setProblem(last.kind === "failed" ? last.code : null);
    },
  });
  return { live, problem, send };
}

function Conversation({ chat, session }: { chat: Chat; session: Schema["SessionInfo"] }) {
  const toast = useToast();
  const { live, problem, send } = useAnswer(chat);
  const [text, setText] = useState("");
  const [picture, setPicture] = useState<File | null>(null);
  // Pictures are not saved. This one is only here for "Try again".
  const [lastPicture, setLastPicture] = useState<File | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const { error } = send;
  const spend = useSpend().data;
  const refused = error instanceof ApiError ? error : null;
  const secret = refused?.code === "looks_private" ? refused.fields?.[0]?.problem : undefined;
  const isAnswering = live !== null || chat.is_answering;

  const ready = live?.answer ?? chat.messages.length;
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [ready]);

  const submit = (question: string, isChecked = false) => {
    send.mutate({
      message: { text: question, is_checked: isChecked, again: false },
      picture,
      live: { question, hadImage: picture !== null },
      onAccepted: () => {
        setText("");
        setPicture(null);
        setLastPicture(picture);
        field.current?.focus();
      },
    });
  };
  const last = chat.messages.at(-1);
  const lastQuestion = chat.messages.findLast((message) => message.role === "user");
  const again = () => {
    if (lastQuestion) {
      send.mutate({
        message: { text: "", is_checked: false, again: true },
        picture: lastQuestion.had_image ? lastPicture : null,
        live: { question: lastQuestion.text, hadImage: lastQuestion.had_image },
        onAccepted: () => {
          field.current?.focus();
        },
      });
    }
  };
  // While an answer is written again, the old one is no longer there.
  const shown =
    live && send.variables?.message.again
      ? chat.messages.filter((message) => message.id < (lastQuestion?.id ?? 0))
      : chat.messages;
  return (
    <>
      <main className="chat-messages" id="content" tabIndex={-1}>
        {session.sample_data && <p className="small muted">{words.sample}</p>}
        {!chat.is_connected && <Banner kind="warning">{noChatText(session)}</Banner>}
        {spend && !session.claude && problem !== "usage_exhausted" && <SpendNote spend={spend} />}
        <p>{words.hello}</p>
        {chat.messages.length === 0 && !live && (
          <ul className="chat-ideas">
            {words.ideas.map((idea) => (
              <li key={idea}>
                <Button
                  unavailable={!chat.is_connected}
                  busy={send.isPending}
                  onClick={() => {
                    submit(idea);
                  }}
                >
                  {idea}
                </Button>
              </li>
            ))}
          </ul>
        )}
        <ol className="chat-list">
          {shown.map((message) =>
            message.role === "user" ? (
              <Question key={message.id} text={message.text} hadImage={message.had_image} />
            ) : (
              <Answer
                key={message.id}
                message={message}
                onAgain={message === last && !isAnswering ? again : undefined}
              />
            ),
          )}
          {live && <Question text={live.question} hadImage={live.hadImage} />}
          {live?.answer && (
            <li className="chat-answer">
              <span className="visually-hidden">{words.answer}</span>
              <AnswerText text={live.answer} />
            </li>
          )}
        </ol>
        {/* Reading every word aloud while it arrives would be too much. */}
        <p className="chat-state muted" role="status">
          {live ? words.writing : last?.role === "assistant" && send.isSuccess ? words.ready : ""}
        </p>
        {!live && last?.role === "user" && !send.isPending && (
          <Button onClick={again}>{copy.tryAgain}</Button>
        )}
        {problem && (
          <Banner kind="warning" announce>
            {problem === "not_signed_in" ||
            problem === "blocked_by_admin" ||
            problem === "not_installed"
              ? noChatText(session)
              : words.problems[
                  problem === "usage_exhausted" && session.claude ? "claude_limit" : problem
                ]}
          </Banner>
        )}
        {error && !secret && <ErrorBanner error={error} />}
        <div ref={end} />
      </main>
      <Composer
        text={text}
        onText={setText}
        picture={picture}
        onPicture={setPicture}
        isAnswering={isAnswering}
        unavailable={!chat.is_connected || send.isPending}
        field={field}
        onSend={() => {
          submit(text.trim());
        }}
        onStop={() => {
          api("post", "/api/chats/{job_id}/stop", { path: { job_id: chat.job_id } }).catch(
            toast.error,
          );
        }}
      />
      <Dialog
        title={words.checkTitle}
        text={words.secrets[(secret ?? "password") as Secret]}
        open={secret !== undefined}
        onClose={() => {
          send.reset();
        }}
      >
        <div className="dialog-actions">
          <Button
            onClick={() => {
              submit(send.variables?.message.text ?? "", true);
            }}
          >
            {words.sendAnyway}
          </Button>
          <Button
            kind="primary"
            onClick={() => {
              setText(send.variables?.message.text ?? "");
              send.reset();
            }}
          >
            {words.change}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export function ChatScreen() {
  const jobId = Number(useParams().jobId);
  const session = useSession().data;
  const chat = useQuery({
    queryKey: keys.chat(jobId),
    queryFn: () => api("get", "/api/chats/{job_id}", { path: { job_id: jobId } }),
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
