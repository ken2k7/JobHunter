/** The messages of a chat and the place to type (SPEC.md Section 18). Two screens use it. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, ApiError, type Schema } from "../api/client";
import { keys, useSpend } from "../app/data";
import { noChatText } from "../app/helper";
import { jobName } from "../app/jobs";
import { Button } from "../components/Button";
import { Dialog } from "../components/Dialog";
import { Banner, ErrorBanner } from "../components/Messages";
import { useToast } from "../components/Toast";
import { copy } from "../copy";
import { SpendNote } from "../screens/settings/AiChat";
import { AnswerText, CopyButton } from "./Answer";
import { ChangedFiles } from "./ChangedFiles";
import { Composer } from "./Composer";
import { ask, changeAgain, encode, type Piece } from "./stream";
import "./chat.css";

const words = copy.chat;
export type Chat = Schema["ChatInfo"];
type Message = Schema["ChatMessage"];
type Live = { question: string; hadImage: boolean; answer: string };
type Secret = keyof typeof words.secrets;
const LOOK_AGAIN = 2000;

function Question(props: { text: string; hadImage: boolean; jobs?: Message["jobs"] }) {
  const { text, hadImage, jobs = [] } = props;
  return (
    <li className="chat-question">
      <span className="visually-hidden">{words.you}</span>
      {jobs.length > 0 && (
        <p className="small muted">{copy.together.forJobs(jobs.map(jobName).join("; "))}</p>
      )}
      {hadImage && <p className="small muted">{words.withPicture}</p>}
      {text && <p>{text}</p>}
    </li>
  );
}

function Answer(props: {
  message: Message;
  chat: Chat;
  session: Schema["SessionInfo"];
  onAgain: (() => void) | undefined;
  isBusy: boolean;
  onChangeAgain: () => void;
}) {
  const { text, state, changes = [] } = props.message;
  return (
    <li className="chat-answer">
      <span className="visually-hidden">{words.answer}</span>
      {text && <AnswerText text={text} />}
      {state === "stopped" && <p className="small muted">{words.stopped}</p>}
      {state === "failed" && <p className="small muted">{words.failed}</p>}
      {changes.length > 0 && (
        <ChangedFiles
          chatId={props.chat.job_id}
          message={props.message}
          session={props.session}
          isBusy={props.isBusy}
          onAgain={props.onChangeAgain}
        />
      )}
      <div className="row">
        {text && changes.length === 0 && <CopyButton text={text} />}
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
  const look = () => client.refetchQueries({ queryKey: keys.chat(chat.job_id) });
  /** The answer is saved, so it is shown like every other one while the files change. */
  const onChanging = () => {
    void look().then(() => {
      setLive(null);
    });
  };
  const finish = async (last: Piece) => {
    await look();
    void client.invalidateQueries({ queryKey: keys.spend });
    setLive(null);
    setProblem(last.kind === "failed" ? last.code : null);
  };
  const changeOnceMore = useMutation({
    mutationFn: async (messageId: number) => {
      setProblem(null);
      await finish(await changeAgain(chat.job_id, messageId, onChanging));
    },
    onError: () => void look(),
  });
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
      const { finished } = await ask(
        chat.job_id,
        { ...given.message, image },
        {
          onText: (text) => {
            answer += text;
            setLive({ ...given.live, answer });
          },
          onChanging,
        },
      );
      given.onAccepted();
      setLive({ ...given.live, answer });
      await finish(await finished);
    },
  });
  return { live, problem, send, changeOnceMore };
}

export function Conversation({
  chat,
  session,
  jobs,
}: {
  chat: Chat;
  session: Schema["SessionInfo"];
  /** The chosen resumes. Without this, the chat belongs to one job and has its own window. */
  jobs?: number[];
}) {
  const toast = useToast();
  const { live, problem, send, changeOnceMore } = useAnswer(chat);
  const isShared = jobs !== undefined;
  const [text, setText] = useState("");
  const [picture, setPicture] = useState<File | null>(null);
  // Pictures are not saved. This one is only here for "Try again".
  const [lastPicture, setLastPicture] = useState<File | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const error = send.error ?? changeOnceMore.error;
  const spend = useSpend().data;
  const refused = error instanceof ApiError ? error : null;
  const secret = refused?.code === "looks_private" ? refused.fields?.[0]?.problem : undefined;
  const isAnswering = live !== null || chat.is_answering;
  const isBusy = isAnswering || send.isPending || changeOnceMore.isPending;
  const hasAsked = !send.isIdle;

  const ready = live?.answer ?? chat.messages.length;
  const isNew = ready === 0;
  useEffect(() => {
    // In the main window, the page starts at the top.
    if (!isNew && (!isShared || hasAsked)) {
      end.current?.scrollIntoView({ block: isShared ? "nearest" : "end" });
    }
  }, [ready, isNew, isShared, hasAsked]);

  const submit = (question: string, isChecked = false) => {
    send.mutate({
      message: { text: question, is_checked: isChecked, again: false, ...(jobs && { jobs }) },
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
  const begin = (words: string) => {
    setText(words);
    field.current?.focus();
  };
  const ideas = [...words.ideas, ...(chat.has_letter ? [] : [words.writeLetter])];
  const Area = isShared ? "section" : "main";
  return (
    <>
      <Area
        className="chat-messages"
        tabIndex={-1}
        {...(isShared ? { "aria-label": copy.together.title } : { id: "content" })}
      >
        {session.sample_data && <p className="small muted">{words.sample}</p>}
        {!chat.is_connected && <Banner kind="warning">{noChatText(session)}</Banner>}
        {spend && !session.claude && problem !== "usage_exhausted" && <SpendNote spend={spend} />}
        <p>{isShared ? copy.together.hello : words.hello}</p>
        {chat.messages.length === 0 && !live && !isShared && (
          <>
            <ul className="chat-ideas">
              {ideas.map((idea) => (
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
            <p>{words.startsLabel}</p>
            <ul className="chat-ideas">
              {words.starts.map((start) => (
                <li key={start}>
                  <Button
                    kind="quiet"
                    onClick={() => {
                      begin(start);
                    }}
                  >
                    {start.trim()} ...
                  </Button>
                </li>
              ))}
            </ul>
          </>
        )}
        <ol className="chat-list">
          {shown.map((message) =>
            message.role === "user" ? (
              <Question
                key={message.id}
                text={message.text}
                hadImage={message.had_image}
                jobs={message.jobs}
              />
            ) : (
              <Answer
                key={message.id}
                message={message}
                chat={chat}
                session={session}
                // A second answer would change the files a second time.
                onAgain={
                  message === last && !isBusy && !message.changes?.length ? again : undefined
                }
                isBusy={isBusy}
                onChangeAgain={() => {
                  changeOnceMore.mutate(message.id);
                }}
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
          {live
            ? words.writing
            : chat.is_answering
              ? words.changing
              : last?.role === "assistant" && send.isSuccess
                ? words.ready
                : ""}
        </p>
        {last?.role === "user" && !isBusy && <Button onClick={again}>{copy.tryAgain}</Button>}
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
      </Area>
      {jobs?.length === 0 && <p className="muted chat-note">{copy.together.chooseFirst}</p>}
      <Composer
        text={text}
        onText={setText}
        picture={picture}
        onPicture={isShared ? undefined : setPicture}
        placeholder={isShared ? copy.together.placeholder : words.placeholder}
        isAnswering={isAnswering}
        unavailable={!chat.is_connected || isBusy || jobs?.length === 0}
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

/** Used by both screens. Files can still be changing after a window was closed. */
export function chatQuery(jobId: number) {
  return {
    queryKey: keys.chat(jobId),
    queryFn: () => api("get", "/api/chats/{job_id}", { path: { job_id: jobId } }),
    refetchInterval: (query: { state: { data: Chat | undefined } }) =>
      query.state.data?.is_answering ? LOOK_AGAIN : (false as const),
  };
}
