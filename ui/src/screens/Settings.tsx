import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Schema } from "../api/client";
import { keys, useSession, useSettings } from "../app/data";
import { HelperState } from "../app/HelperState";
import { Button } from "../components/Button";
import { OneChoice } from "../components/Choices";
import { Field } from "../components/Field";
import { Banner, ErrorBanner, SaveNote, type SaveState } from "../components/Messages";
import { Page } from "../components/Page";
import { copy } from "../copy";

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
  const client = useQueryClient();
  const { connection } = settings;
  const test = useMutation({
    mutationFn: () => api("post", "/api/settings/test-connections"),
    onSuccess: () => client.invalidateQueries(),
  });
  return (
    <section className="section stack">
      <h2>{copy.settings.connection(session.helper_name)}</h2>
      <HelperState state={connection.state} name={session.helper_name} />
      {connection.state === "off" && <p>{copy.settings.offline(session.helper_name)}</p>}
      {connection.can_change ? (
        <div>
          <p className="field-label">{copy.settings.sharedFolder}</p>
          <p>{connection.folder ?? copy.settings.noFolder}</p>
        </div>
      ) : (
        <p>{copy.settings.ownFolder}</p>
      )}
      {connection.folder && !connection.folder_works && (
        <Banner kind="warning">{copy.settings.folderFails(session.helper_name)}</Banner>
      )}
      <div className="row">
        <Button
          busy={test.isPending}
          onClick={() => {
            test.mutate();
          }}
        >
          {copy.settings.testConnection}
        </Button>
        <span role="status">
          {test.data?.exchange.folder_works ? copy.settings.folderWorks : ""}
        </span>
      </div>
      {test.error && <ErrorBanner error={test.error} />}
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
          <section className="section stack">
            <h2>{copy.settings.files}</h2>
            <p>{copy.settings.filesFolder}</p>
            <p>{settings.data.files_folder}</p>
          </section>
          <Connection settings={settings.data} session={session.data} />
          <section className="section stack">
            <h2>{copy.settings.about}</h2>
            <p>{copy.settings.version(session.data.version)}</p>
          </section>
        </>
      )}
    </Page>
  );
}
