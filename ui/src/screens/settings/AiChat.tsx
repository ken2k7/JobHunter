/** What the chat costs, and its limits (SPEC.md Sections 12.5 and 17.6). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Schema } from "../../api/client";
import { keys, useSession, useSpend } from "../../app/data";
import { Button } from "../../components/Button";
import { ChatKey } from "../../components/ChatKey";
import { ConfirmDialog } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Banner, ErrorBanner, SaveNote } from "../../components/Messages";
import { copy } from "../../copy";

const words = copy.spend;
type Spend = Schema["SpendInfo"];
type Settings = Schema["SettingsInfo"];

export const money = (qar: number) =>
  qar.toLocaleString("en", { maximumFractionDigits: 2, minimumFractionDigits: 0 });

/** Words for the limit. Nothing is shown while there is no reason to think about it. */
export function SpendNote({ spend }: { spend: Spend }) {
  if (spend.state === "ok") {
    return null;
  }
  return (
    <Banner kind="warning">
      {spend.state === "stopped"
        ? words.stopped
        : words.warning(money(spend.used_qar), money(spend.stop_qar))}
    </Banner>
  );
}

const asNumber = (text: string) => {
  const value = Number(text.trim().replace(",", "."));
  return text.trim() !== "" && value >= 0 && value <= 1000 ? value : null;
};

function Limits({ spend, settings }: { spend: Spend; settings: Settings }) {
  const client = useQueryClient();
  const [warning, setWarning] = useState(String(spend.warning_qar));
  const [stop, setStop] = useState(String(spend.stop_qar));
  const [isFree, setIsFree] = useState(spend.is_free);
  const [model, setModel] = useState(settings.chat.model);
  const [asking, setAsking] = useState(false);
  const save = useMutation({
    mutationFn: (change: Schema["SettingsChange"]) => api("put", "/api/settings", { body: change }),
    onSuccess: (saved) => {
      client.setQueryData(keys.settings, saved);
      return client.invalidateQueries({ queryKey: keys.spend });
    },
    onSettled: () => {
      setAsking(false);
    },
  });
  const warningValue = asNumber(warning);
  const stopValue = asNumber(stop);
  const isTooHigh = warningValue !== null && stopValue !== null && warningValue > stopValue;
  const isRight = warningValue !== null && stopValue !== null && !isTooHigh;
  return (
    <details className="for-helper">
      <summary>{words.forHelper}</summary>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (isRight) {
            setAsking(true);
          }
        }}
      >
        <p>{words.forHelperText}</p>
        <Field
          label={words.warnAt}
          error={warningValue === null ? words.notANumber : isTooHigh ? words.tooHigh : null}
        >
          {(control) => (
            <input
              {...control}
              inputMode="decimal"
              value={warning}
              onChange={(event) => {
                setWarning(event.target.value);
              }}
            />
          )}
        </Field>
        <Field label={words.stopAt} error={stopValue === null ? words.notANumber : null}>
          {(control) => (
            <input
              {...control}
              inputMode="decimal"
              value={stop}
              onChange={(event) => {
                setStop(event.target.value);
              }}
            />
          )}
        </Field>
        <Field label={words.model}>
          {(control) => (
            <select
              {...control}
              value={model}
              onChange={(event) => {
                setModel(event.target.value);
              }}
            >
              {settings.chat.models.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          )}
        </Field>
        <label className="choice">
          <input
            type="checkbox"
            checked={isFree}
            onChange={(event) => {
              setIsFree(event.target.checked);
            }}
          />
          {words.isFree}
        </label>
        <div className="row">
          <Button type="submit" unavailable={!isRight} busy={save.isPending}>
            {words.save}
          </Button>
          <SaveNote state={save.isSuccess ? "saved" : "idle"} />
        </div>
        {save.error && <ErrorBanner error={save.error} />}
      </form>
      <ConfirmDialog
        title={words.confirmTitle}
        text={words.confirmText}
        confirm={words.save}
        busy={save.isPending}
        open={asking}
        onConfirm={() => {
          save.mutate({
            chat_warning_qar: warningValue ?? 0,
            chat_stop_qar: stopValue ?? 0,
            chat_free_tier: isFree,
            chat_model: model,
          });
        }}
        onClose={() => {
          setAsking(false);
        }}
      />
    </details>
  );
}

export function AiChat({ settings }: { settings: Settings }) {
  const spend = useSpend();
  const session = useSession();
  return (
    <section className="section stack">
      <h2>{words.title}</h2>
      <ChatKey settings={settings} />
      {spend.error && <ErrorBanner error={spend.error} />}
      {spend.data && session.data?.sample_data === false && (
        <>
          {settings.chat.key_saved && (
            <>
              <p>
                {spend.data.is_free
                  ? words.free(spend.data.questions)
                  : words.used(money(spend.data.used_qar), money(spend.data.stop_qar))}
              </p>
              <SpendNote spend={spend.data} />
            </>
          )}
          <Limits spend={spend.data} settings={settings} />
        </>
      )}
    </section>
  );
}
