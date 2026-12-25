import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { api, type Schema } from "../../api/client";
import { keys, useProfile, useSession, useSettings } from "../../app/data";
import { Button } from "../../components/Button";
import { FolderChoice } from "../../components/FolderChoice";
import { Banner, ErrorBanner } from "../../components/Messages";
import { copy } from "../../copy";
import { resumeSteps } from "./resumeSteps";
import { searchSteps } from "./searchSteps";
import { StepActions, Wizard, type WizardStep } from "./Wizard";

type StepId = Schema["SessionInfo"]["setup_step"];

function useHelperName(): string {
  return useSession().data?.helper_name ?? "";
}

function List({ items }: { items: readonly string[] }) {
  return (
    <ul className="plain-list">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

function WelcomeStep() {
  const { welcome } = copy.setup;
  return (
    <>
      <p>{welcome.text}</p>
      <div className="stack">
        <h2>{welcome.staysTitle}</h2>
        <List items={welcome.stays} />
      </div>
      <div className="stack">
        <h2>{welcome.leavesTitle}</h2>
        <List items={welcome.leaves(useHelperName())} />
        <p>{welcome.askFirst}</p>
      </div>
      <StepActions />
    </>
  );
}

function FolderStep() {
  const settings = useSettings();
  const helperName = useHelperName();
  return (
    <>
      {settings.error && <ErrorBanner error={settings.error} />}
      {settings.data && (
        <div className="stack">
          {settings.data.connection.can_change && <p>{copy.setup.folder.text(helperName)}</p>}
          <FolderChoice connection={settings.data.connection} helperName={helperName} />
        </div>
      )}
      <StepActions
        {...(settings.data?.connection.folder
          ? {}
          : { label: copy.setup.doLater, kind: "secondary" as const })}
      />
    </>
  );
}

function ChatStep() {
  return (
    <>
      <p>{copy.setup.chat.text(useHelperName())}</p>
      <StepActions label={copy.setup.chat.skip} />
    </>
  );
}

function ReadyStep({ goTo }: { goTo: (step: StepId) => void }) {
  const profile = useProfile();
  const isApproved = Boolean(profile.data?.approved);
  return (
    <>
      {isApproved && <p>{copy.setup.ready.text}</p>}
      {profile.data && !isApproved && (
        <Banner
          kind="warning"
          action={
            <Button
              onClick={() => {
                goTo("profile");
              }}
            >
              {copy.setup.ready.goToProfile}
            </Button>
          }
        >
          {copy.setup.ready.noProfile}
        </Banner>
      )}
      <StepActions label={copy.setup.ready.finish} />
    </>
  );
}

/** Section 17.7. Progress is saved, so Dad can close the app at any step. */
export function Setup() {
  const session = useSession();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [step, setStep] = useState<StepId>(session.data?.setup_step ?? "welcome");
  const save = useMutation({
    mutationFn: (change: Schema["SettingsChange"]) => api("put", "/api/settings", { body: change }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.session }),
  });
  const goTo = (next: string) => {
    setStep(next as StepId);
    save.mutate({ setup_step: next as StepId });
  };
  const steps: WizardStep[] = [
    { id: "welcome", title: copy.setup.welcome.title, content: <WelcomeStep /> },
    { id: "folder", title: copy.setup.folder.title, content: <FolderStep /> },
    ...resumeSteps,
    ...searchSteps,
    { id: "chat", title: copy.setup.chat.title, content: <ChatStep /> },
    { id: "ready", title: copy.setup.ready.title, content: <ReadyStep goTo={goTo} /> },
  ];
  return (
    <main className="main setup" id="content" tabIndex={-1}>
      <div className="stack">
        <div className="setup-header">
          <p className="nav-name">{copy.appName}</p>
          <Button
            kind="quiet"
            onClick={() => {
              void navigate("/jobs");
            }}
          >
            {copy.setup.later}
          </Button>
        </div>
        {session.data?.sample_data && <Banner>{copy.sampleData}</Banner>}
        {save.error && <ErrorBanner error={save.error} />}
        <Wizard
          steps={steps}
          current={step}
          onStep={goTo}
          onLast={() => {
            save.mutate(
              { setup_complete: true },
              {
                onSuccess: () => {
                  void navigate("/jobs");
                },
              },
            );
          }}
        />
      </div>
    </main>
  );
}
