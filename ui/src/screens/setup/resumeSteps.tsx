/** The steps from a file to an approved profile (SPEC.md Section 14.1). */
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, type Schema } from "../../api/client";
import { keys, useContact, usePreview, useProfile, useSession } from "../../app/data";
import { Button } from "../../components/Button";
import { Banner, ErrorBanner } from "../../components/Messages";
import { RequestPanel } from "../../components/RequestPanel";
import { helperOf } from "../../app/helper";
import { copy } from "../../copy";
import { ContactForm } from "../profile/ContactForm";
import { LayoutNote } from "../profile/LayoutNote";
import { ProfileReview } from "../profile/ProfileReview";
import { ResumeFile } from "../profile/ResumeFile";
import { SentText } from "../profile/SentText";
import { StepActions, useMoves, type WizardStep } from "./Wizard";

function Problem({ error, onRetry }: { error: unknown; onRetry: () => unknown }) {
  return error ? <ErrorBanner error={error} onRetry={() => void onRetry()} /> : null;
}

function ResumeStep() {
  const profile = useProfile();
  return (
    <>
      <Problem error={profile.error} onRetry={profile.refetch} />
      {profile.data && (
        <>
          <ResumeFile resume={profile.data.resume} />
          <LayoutNote layout={profile.data.layout} />
          <StepActions unavailable={!profile.data.resume} />
        </>
      )}
    </>
  );
}

function ContactStep() {
  const contact = useContact();
  const { next } = useMoves();
  return (
    <>
      <Problem error={contact.error} onRetry={contact.refetch} />
      {contact.data && (
        <ContactForm
          key={String(contact.data.confirmed)}
          info={contact.data}
          onSaved={next}
          actions={({ save, busy }) => <StepActions busy={busy} onNext={save} />}
        />
      )}
    </>
  );
}

/** Nothing is sent before Dad has seen this text and pressed the button. */
function PreviewStep() {
  const client = useQueryClient();
  const preview = usePreview();
  const profile = useProfile();
  const session = useSession();
  const { next } = useMoves();
  const send = useMutation({
    mutationFn: (sha256: string) =>
      api("post", "/api/profile/extract", { body: { confirmed_sha256: sha256 } }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: keys.profile, exact: true });
      next();
    },
  });
  const { request, draft, approved } = profile.data ?? {};
  const isWaiting = request?.active ?? false;
  const wasRead = isWaiting || Boolean(draft ?? approved);
  return (
    <>
      <Problem error={preview.error} onRetry={preview.refetch} />
      {preview.data && profile.data && (
        <div className="stack">
          <p>{copy.preview.explain(helperOf(session.data))}</p>
          <Banner kind="warning">{copy.preview.canIdentify}</Banner>
          <SentText text={preview.data.text} />
          <p>{copy.preview.correct}</p>
          {send.error && <ErrorBanner error={send.error} />}
        </div>
      )}
      <StepActions
        {...(wasRead
          ? {}
          : {
              label: copy.preview.send,
              busy: send.isPending,
              unavailable: !preview.data,
              onNext: () => {
                if (preview.data) {
                  send.mutate(preview.data.sha256);
                }
              },
            })}
      >
        {wasRead && !isWaiting && preview.data && (
          <SendAgain
            busy={send.isPending}
            onClick={() => {
              send.mutate(preview.data.sha256);
            }}
          />
        )}
      </StepActions>
    </>
  );
}

function SendAgain(props: { busy: boolean; onClick: () => void }) {
  return (
    <Button busy={props.busy} onClick={props.onClick}>
      {copy.preview.sendAgain}
    </Button>
  );
}

function failedText(request: Schema["RequestInfo"]): string {
  // These two messages say what went wrong with a resume. Others are about searches.
  const specific = ["invalid_output", "contact_details_returned"];
  return specific.includes(request.error_code ?? "") && request.error_message
    ? request.error_message
    : copy.profile.failed;
}

/** Waiting, failed, or ready to read. */
export function ProfileState({ onRetry }: { onRetry?: () => void }) {
  const profile = useProfile();
  const request = profile.data?.request;
  if (request?.active) {
    return <RequestPanel request={request} title={copy.profile.readingTitle} />;
  }
  const { draft, approved } = profile.data ?? {};
  if (!draft && approved && (approved.approved_at ?? "") >= (request?.finished_at ?? "")) {
    return null; // Dad has moved on since then.
  }
  if (request?.state === "failed" || (request?.state === "cancelled" && !draft)) {
    const text = request.state === "failed" ? failedText(request) : copy.profile.stopped;
    return (
      <Banner
        kind={request.state === "failed" ? "error" : "info"}
        action={onRetry && <Button onClick={onRetry}>{copy.tryAgain}</Button>}
      >
        {text}
      </Banner>
    );
  }
  return null;
}

function ProfileStep() {
  const profile = useProfile();
  const { back, next } = useMoves();
  const info = profile.data;
  const isReading = info?.request?.active ?? false;
  const hasProfile = Boolean(info?.draft ?? info?.approved);
  const isApproved = Boolean(info?.approved && !info.draft);
  return (
    <>
      <Problem error={profile.error} onRetry={profile.refetch} />
      <ProfileState {...(back ? { onRetry: back } : {})} />
      {info && !isReading && <ProfileReview info={info} onApproved={next} />}
      {info && !isReading && !hasProfile && !info.request && <p>{copy.profile.none}</p>}
      <StepActions
        kind={isApproved ? "primary" : "secondary"}
        label={isApproved ? copy.setup.next : copy.setup.doLater}
      />
    </>
  );
}

export const resumeSteps: readonly WizardStep[] = [
  { id: "resume", title: copy.setup.resume.title, content: <ResumeStep /> },
  { id: "contact", title: copy.setup.contact.title, content: <ContactStep /> },
  { id: "preview", title: copy.setup.preview.title, content: <PreviewStep /> },
  { id: "profile", title: copy.setup.profile.title, content: <ProfileStep /> },
];
