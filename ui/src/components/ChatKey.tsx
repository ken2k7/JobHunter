/** Connects the chat to Gemini. The key goes to the server once and never comes back. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Schema } from "../api/client";
import { keys, useSession } from "../app/data";
import { helperOf } from "../app/helper";
import { copy } from "../copy";
import { Button } from "./Button";
import { ConfirmDialog } from "./Dialog";
import { Field } from "./Field";
import { Banner, ErrorBanner } from "./Messages";

const words = copy.chatKey;

function useKeyChange<T>(change: (value: T) => Promise<Schema["SettingsInfo"]>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: change,
    onSuccess: (settings) => {
      client.setQueryData(keys.settings, settings);
      return client.invalidateQueries({ queryKey: keys.session });
    },
  });
}

function TestResult({ chat }: { chat: Schema["ChatTest"] }) {
  if (chat.ready) {
    return <Banner announce>{words.works}</Banner>;
  }
  const text = chat.model_missing
    ? words.model(chat.models ?? [])
    : (words.problems[chat.code ?? "other"] ?? words.problems.other);
  return (
    <Banner kind="warning" announce>
      {text}
    </Banner>
  );
}

function KeyForm(props: {
  onSave: (key: string) => void;
  busy: boolean;
  onCancel?: (() => void) | undefined;
}) {
  const [key, setKey] = useState("");
  return (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault();
        if (key.trim()) {
          props.onSave(key.trim());
        }
      }}
    >
      <div>
        <p className="field-label">{words.howTitle}</p>
        <ol className="plain-list">
          {words.how.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      </div>
      <p>{words.dataUse}</p>
      <Field label={words.key}>
        {(control) => (
          <input
            {...control}
            type="password"
            autoComplete="off"
            spellCheck={false}
            maxLength={400}
            value={key}
            onChange={(event) => {
              setKey(event.target.value);
            }}
          />
        )}
      </Field>
      <div className="row">
        <Button type="submit" unavailable={!key.trim()} busy={props.busy}>
          {words.save}
        </Button>
        {props.onCancel && <Button onClick={props.onCancel}>{words.keep}</Button>}
      </div>
    </form>
  );
}

export function ChatKey({ settings }: { settings: Schema["SettingsInfo"] }) {
  const session = useSession().data;
  const [asking, setAsking] = useState<"change" | "remove" | null>(null);
  const [isChanging, setIsChanging] = useState(false);
  const test = useMutation({
    mutationFn: () => api("post", "/api/settings/test-connections", { query: { only: "chat" } }),
  });
  const save = useKeyChange((key: string) =>
    api("post", "/api/settings/gemini-key", { body: { key } }),
  );
  const remove = useKeyChange(() => api("delete", "/api/settings/gemini-key"));
  const close = () => {
    setAsking(null);
  };
  if (session?.sample_data) {
    return <p>{words.sample}</p>;
  }
  const isSaved = settings.chat.key_saved;
  const error = save.error ?? remove.error ?? test.error;
  return (
    <div className="stack">
      <p>{isSaved ? words.connected : words.notConnected(helperOf(session))}</p>
      {isSaved && !isChanging ? (
        <div className="row">
          <Button
            busy={test.isPending}
            onClick={() => {
              test.mutate();
            }}
          >
            {words.test}
          </Button>
          <Button
            onClick={() => {
              setAsking("change");
            }}
          >
            {words.change}
          </Button>
          <Button
            busy={remove.isPending}
            onClick={() => {
              setAsking("remove");
            }}
          >
            {words.remove}
          </Button>
        </div>
      ) : (
        <KeyForm
          busy={save.isPending}
          onSave={(key) => {
            save.mutate(key, {
              onSuccess: () => {
                setIsChanging(false);
                test.mutate();
              },
            });
          }}
          onCancel={
            isSaved
              ? () => {
                  setIsChanging(false);
                }
              : undefined
          }
        />
      )}
      {isSaved && test.data?.chat && <TestResult chat={test.data.chat} />}
      {error && <ErrorBanner error={error} />}
      <ConfirmDialog
        open={asking !== null}
        title={asking === "remove" ? words.removeTitle : words.changeTitle}
        text={asking === "remove" ? words.removeText : words.changeText}
        confirm={asking === "remove" ? words.remove : words.change}
        onClose={close}
        onConfirm={() => {
          if (asking === "remove") {
            remove.mutate(undefined);
          } else {
            setIsChanging(true);
          }
          test.reset();
          close();
        }}
      />
    </div>
  );
}
