import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Schema } from "../../api/client";
import { keys, useSession, useSettings } from "../../app/data";
import { OneChoice } from "../../components/Choices";
import { ConnectClaude } from "../../components/ConnectClaude";
import { Field } from "../../components/Field";
import { FolderChoice } from "../../components/FolderChoice";
import { ErrorBanner, SaveNote, type SaveState } from "../../components/Messages";
import { Page } from "../../components/Page";
import { LookForUpdate } from "../../components/UpdateApp";
import { helperOf } from "../../app/helper";
import { copy } from "../../copy";
import { AiChat } from "./AiChat";
import { Statuses } from "./Statuses";
import { DeleteData, FilesAndBackups, ProblemReport } from "./YourData";

type Info = Schema["SettingsInfo"];
type Session = Schema["SessionInfo"];

const TEXT_SIZES = (["normal", "large", "extra_large"] as const).map((value) => ({
  value,
  label: copy.settings.textSizes[value],
}));

function useChangeSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (change: Schema["SettingsChange"]) => api("put", "/api/settings", { body: change }),
    onSuccess: (settings) => {
      client.setQueryData(keys.settings, settings);
      return client.invalidateQueries({ queryKey: keys.session });
    },
  });
}

function saveState(change: { isPending: boolean; isSuccess: boolean }): SaveState {
  return change.isPending ? "saving" : change.isSuccess ? "saved" : "idle";
}

function TextSize({ settings }: { settings: Info }) {
  const change = useChangeSettings();
  return (
    <section className="section stack">
      <div className="row">
        <OneChoice
          legend={copy.settings.textSize}
          options={TEXT_SIZES}
          value={change.isPending ? (change.variables.text_size ?? "large") : settings.text_size}
          onChange={(text_size) => {
            change.mutate({ text_size });
          }}
        />
        <SaveNote state={saveState(change)} />
      </div>
      {change.error && <ErrorBanner error={change.error} />}
    </section>
  );
}

function HelperName({ settings }: { settings: Info }) {
  const change = useChangeSettings();
  const [name, setName] = useState(settings.helper_name);
  return (
    <div className="stack">
      <Field label={copy.settings.helperName} hint={copy.settings.helperNameHint}>
        {(control) => (
          <input
            {...control}
            value={name}
            maxLength={40}
            autoComplete="off"
            onChange={(event) => {
              setName(event.target.value);
            }}
            onBlur={() => {
              if (name.trim() !== settings.helper_name) {
                change.mutate({ helper_name: name });
              }
            }}
          />
        )}
      </Field>
      <SaveNote state={saveState(change)} />
      {change.error && <ErrorBanner error={change.error} />}
    </div>
  );
}

function Connection({ settings, session }: { settings: Info; session: Session }) {
  return (
    <section className="section stack">
      <h2>{copy.settings.connection(helperOf(session))}</h2>
      <FolderChoice connection={settings.connection} helper={helperOf(session)} />
      <HelperName settings={settings} />
    </section>
  );
}

export function Settings() {
  const settings = useSettings();
  const session = useSession();
  return (
    <Page title={copy.settings.title}>
      {settings.error && (
        <ErrorBanner
          error={settings.error}
          onRetry={() => {
            void settings.refetch();
          }}
        />
      )}
      {settings.data && session.data && (
        <>
          <TextSize settings={settings.data} />
          <FilesAndBackups folder={settings.data.files_folder} />
          <Statuses />
          {session.data.claude ? (
            <section className="section stack">
              <h2>{copy.claude.title}</h2>
              <p>{copy.claude.use}</p>
              <ConnectClaude claude={session.data.claude} />
            </section>
          ) : (
            <AiChat settings={settings.data} />
          )}
          <Connection settings={settings.data} session={session.data} />
          <section className="section stack">
            <h2>{copy.settings.about}</h2>
            <p>{copy.settings.version(session.data.version)}</p>
            {session.data.update && (
              <LookForUpdate session={session.data} update={session.data.update} />
            )}
            <ProblemReport />
          </section>
          <DeleteData hasKey={settings.data.chat.key_saved} />
        </>
      )}
    </Page>
  );
}
