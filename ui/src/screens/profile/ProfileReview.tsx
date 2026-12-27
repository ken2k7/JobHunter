import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, type Schema } from "../../api/client";
import { useAutosave } from "../../app/autosave";
import { keys } from "../../app/data";
import { problemsById, problemsOf } from "../../app/problems";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { Banner, ErrorBanner, SaveNote } from "../../components/Messages";
import { copy } from "../../copy";
import { withoutEmptyRows, type Profile } from "./facts";
import { LayoutNote } from "./LayoutNote";
import { ProfileEditor } from "./ProfileEditor";

type Info = Schema["ProfileInfo"];
type Restart = { imported: string; data: Profile; count: number };

/** Keeps the editor while versions change, but starts again after a new resume was read. */
export function ProfileReview({ info, onApproved }: { info: Info; onApproved?: () => void }) {
  const [restart, setRestart] = useState<Restart | null>(null);
  const shown = info.draft ?? info.approved;
  if (!shown) {
    return null;
  }
  const imported = info.request?.state === "imported" ? info.request.id : "";
  // Changes were undone since this resume was read. ``info`` may still be the older one.
  const again = restart?.imported === imported ? restart : null;
  return (
    <Review
      key={`${imported}-${String(again?.count ?? 0)}`}
      info={info}
      start={again?.data ?? shown.data}
      onDiscarded={(data) => {
        setRestart({ imported, data, count: (again?.count ?? 0) + 1 });
      }}
      onApproved={onApproved}
    />
  );
}

function Review(props: {
  info: Info;
  start: Profile;
  onDiscarded: (approved: Profile) => void;
  onApproved: (() => void) | undefined;
}) {
  const { info } = props;
  const client = useQueryClient();
  const [profile, setProfile] = useState(props.start);
  const [sent, setSent] = useState(props.start);
  const [removedFrom, setRemovedFrom] = useState<Profile | null>(null);
  const [asking, setAsking] = useState(false);

  const autosave = useAutosave(async (changed: Profile) => {
    const body = withoutEmptyRows(changed);
    setSent(body);
    client.setQueryData(keys.profile, await api("put", "/api/profile/draft", { body }));
  });
  const approve = useMutation({
    mutationFn: async () => {
      if (await autosave.flush()) {
        client.setQueryData(keys.profile, await api("post", "/api/profile/approve"));
        return true;
      }
      return false;
    },
    onSuccess: (approved) => {
      if (approved) {
        props.onApproved?.();
      }
    },
  });
  const discard = useMutation({
    mutationFn: () => api("delete", "/api/profile/draft"),
    onSuccess: (saved) => {
      client.setQueryData(keys.profile, saved);
      if (saved.approved) {
        props.onDiscarded(saved.approved.data);
      }
    },
  });

  const change = (changed: Profile, before: Profile | null = null) => {
    setProfile(changed);
    setRemovedFrom(before);
    approve.reset();
    autosave.change(changed);
  };
  const error = autosave.error ?? approve.error;
  const problems = problemsById(problemsOf(error), sent);
  const hasProblems = Object.keys(problems).length > 0;

  const isEmpty = !info.draft && !error && !removedFrom && autosave.state === "idle";

  // After a refused approval, go to the first field that needs a correction.
  const refused = approve.error !== null || approve.data === false;
  useEffect(() => {
    if (refused) {
      document.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    }
  }, [refused]);

  return (
    <>
      <Banner>
        {info.draft
          ? info.approved
            ? copy.profile.changed
            : copy.profile.draft
          : copy.profile.approved}
      </Banner>
      <LayoutNote layout={info.layout} />
      {info.questions.length > 0 && (
        <div className="panel stack">
          <h2>{copy.profile.questions}</h2>
          <ul className="plain-list">
            {info.questions.map((question) => (
              <li key={question}>{question}</li>
            ))}
          </ul>
        </div>
      )}
      <ProfileEditor
        profile={profile}
        problems={problems}
        onChange={change}
        onRemove={(changed) => {
          change(changed, profile);
        }}
      />
      <div className="save-bar" data-empty={isEmpty}>
        {error ? (
          hasProblems ? (
            <Banner kind="error" announce>
              {copy.profile.notSaved}
            </Banner>
          ) : (
            <ErrorBanner error={error} onRetry={() => void autosave.flush()} />
          )
        ) : null}
        <SaveNote state={autosave.state} />
        <span role="status">{removedFrom && copy.profile.removed}</span>
        {removedFrom && (
          <Button
            onClick={() => {
              change(removedFrom);
            }}
          >
            {copy.profile.undo}
          </Button>
        )}
        {info.draft && info.approved && (
          <Button
            onClick={() => {
              setAsking(true);
            }}
          >
            {copy.profile.discard}
          </Button>
        )}
        {info.draft && (
          <Button
            kind="primary"
            busy={approve.isPending}
            onClick={() => {
              approve.mutate();
            }}
          >
            {copy.profile.approve}
          </Button>
        )}
      </div>
      <ConfirmDialog
        open={asking}
        title={copy.profile.discardTitle}
        text={copy.profile.discardText}
        confirm={copy.profile.discard}
        danger
        busy={discard.isPending}
        onClose={() => {
          setAsking(false);
        }}
        onConfirm={() => {
          discard.mutate();
        }}
      />
      {discard.error && <ErrorBanner error={discard.error} />}
    </>
  );
}
