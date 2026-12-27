import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { api, type Schema } from "../../api/client";
import { keys, useProfile, useSession, useSettings } from "../../app/data";
import { useStartSearch } from "../../app/search";
import { Button } from "../../components/Button";
import { ChatKey } from "../../components/ChatKey";
import { ConnectClaude } from "../../components/ConnectClaude";
import { FolderChoice } from "../../components/FolderChoice";
import { Banner, ErrorBanner } from "../../components/Messages";
import { SearchProblem } from "../../components/Search";
import { helperOf } from "../../app/helper";
import { copy, type Helper } from "../../copy";
import { resumeSteps } from "./resumeSteps";
import { searchSteps } from "./searchSteps";
import { StepActions, Wizard, type WizardStep } from "./Wizard";

type StepId = Schema["SessionInfo"]["setup_step"];

function useHelper(): Helper {
  return helperOf(useSession().data);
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
        <List items={welcome.leaves(useHelper())} />
        <p>{welcome.askFirst}</p>
      </div>
      <StepActions />
    </>
  );
}

function ClaudeStep({ claude }: { claude: Schema["ClaudeInfo"] }) {
  const words = copy.setup.claude;
  const isReady = claude.state === "connected";
  return (
    <>
      <p>{copy.claude.use}</p>
      {!isReady && (
        <>
          <p>{words.text}</p>
          <ol className="plain-list">
            {words.how.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </>
      )}
      <ConnectClaude claude={claude} />
      <StepActions
        {...(isReady ? {} : { label: copy.setup.doLater, kind: "secondary" as const })}
      />
    </>
  );
}

function FolderStep() {
  const settings = useSettings();
  const helper = useHelper();
  return (
    <>
      {settings.error && <ErrorBanner error={settings.error} />}
      {settings.data && (
        <div className="stack">
          <p>{copy.setup.folder.text(helper)}</p>
          <FolderChoice connection={settings.data.connection} helper={helper} />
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
  const settings = useSettings();
  const isReady = useSession().data?.chat_ready ?? false;
  return (
    <>
      <p>{copy.setup.chat.text}</p>
      {settings.error && <ErrorBanner error={settings.error} />}
      {settings.data && <ChatKey settings={settings.data} />}
      <StepActions
        kind={isReady ? "primary" : "secondary"}
        label={isReady ? copy.setup.next : copy.setup.chat.skip}
      />
    </>
  );
}

function ReadyStep(props: { goTo: (step: StepId) => void; finish: () => void }) {
  const profile = useProfile();
  const session = useSession();
  const search = useStartSearch();
  const tour = useMutation({ mutationFn: () => api("post", "/api/look-around") });
  const { ready } = copy.setup;
  const isApproved = Boolean(profile.data?.approved);
  return (
    <>
      {isApproved && <p>{ready.text}</p>}
      {profile.data && !isApproved && (
        <Banner
          kind="warning"
          action={
            <Button
              onClick={() => {
                props.goTo("profile");
              }}
            >
              {ready.goToProfile}
            </Button>
          }
        >
          {ready.noProfile}
        </Banner>
      )}
      {search.error && <SearchProblem error={search.error} />}
      {tour.error && <ErrorBanner error={tour.error} />}
      {tour.isSuccess && <Banner announce>{ready.tourOpened}</Banner>}
      <StepActions
        {...(isApproved
          ? {
              label: copy.jobs.find,
              busy: search.isPending,
              onNext: () => {
                search.mutate(undefined, { onSuccess: props.finish });
              },
            }
          : { label: ready.finish })}
      >
        {isApproved && <Button onClick={props.finish}>{ready.finish}</Button>}
        {session.data?.sample_data === false && (
          <Button
            busy={tour.isPending}
            onClick={() => {
              tour.mutate();
            }}
          >
            {ready.lookAround}
          </Button>
        )}
      </StepActions>
    </>
  );
}

/** Section 17.7. Progress is saved, so Dad can close the app at any step. */
export function Setup() {
  const session = useSession();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [step, setStep] = useState<StepId>(session.data?.setup_step ?? "welcome");
  const isHere = useHelper() === null;
  const claude = session.data?.claude;
  const save = useMutation({
    mutationFn: (change: Schema["SettingsChange"]) => api("put", "/api/settings", { body: change }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.session }),
  });
  const finish = () => {
    save.mutate(
      { setup_complete: true },
      {
        onSuccess: () => {
          void navigate("/jobs");
        },
      },
    );
  };
  const goTo = (next: string) => {
    setStep(next as StepId);
    save.mutate({ setup_step: next as StepId });
  };
  const steps: WizardStep[] = [
    { id: "welcome", title: copy.setup.welcome.title, content: <WelcomeStep /> },
    // Without another laptop there is nothing to connect.
    ...(isHere ? [] : [{ id: "folder", title: copy.setup.folder.title, content: <FolderStep /> }]),
    ...(claude
      ? [
          {
            id: "claude",
            title: copy.setup.claude.title,
            content: <ClaudeStep claude={claude} />,
          },
        ]
      : []),
    ...resumeSteps,
    ...searchSteps,
    // Claude answers in the chat, too.
    ...(claude ? [] : [{ id: "chat", title: copy.setup.chat.title, content: <ChatStep /> }]),
    {
      id: "ready",
      title: copy.setup.ready.title,
      content: <ReadyStep goTo={goTo} finish={finish} />,
    },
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
        <Wizard steps={steps} current={step} onStep={goTo} onLast={finish} />
      </div>
    </main>
  );
}
