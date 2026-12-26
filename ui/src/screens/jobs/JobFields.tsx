/** What Dad can write about a job: two dates and a note. All of it saves itself. */
import { useId, useState, type Ref } from "react";

import { useAutosave } from "../../app/autosave";
import { useDraft } from "../../app/draft";
import { useChangeJob, type JobDetails } from "../../app/jobs";
import { Button } from "../../components/Button";
import { Banner, ErrorBanner, SaveNote } from "../../components/Messages";
import { useToast } from "../../components/Toast";
import { copy } from "../../copy";

function DateInput(props: {
  label: string;
  saved: string | null;
  onSave: (day: string | null) => Promise<unknown>;
}) {
  const id = useId();
  const toast = useToast();
  const saved = props.saved ?? "";
  const [day, setDay] = useState(saved);
  const [seen, setSeen] = useState(saved);
  if (seen !== saved) {
    setSeen(saved);
    setDay(saved);
  }
  const autosave = useAutosave((value: string) =>
    props.onSave(value || null).catch((error: unknown) => {
      setDay(saved);
      toast.error(error);
    }),
  );
  return (
    <div className="filter">
      <div className="row">
        <label htmlFor={id}>{props.label}</label>
        <SaveNote state={autosave.state} />
      </div>
      <input
        className="control"
        id={id}
        type="date"
        min="2000-01-01"
        max="2099-12-31"
        value={day}
        onChange={(event) => {
          setDay(event.target.value);
          // A year that is only half typed is not a date yet.
          if (event.target.validity.valid) {
            autosave.change(event.target.value);
          } else {
            autosave.cancel();
          }
        }}
        onBlur={(event) => {
          if (event.target.validity.valid) {
            void autosave.flush();
          } else {
            setDay(saved);
          }
        }}
      />
    </div>
  );
}

export function JobDates({ job }: { job: JobDetails }) {
  const change = useChangeJob(job.id);
  return (
    <>
      <DateInput
        label={copy.job.appliedOn}
        saved={job.applied_on}
        onSave={(applied_on) => change.mutateAsync({ applied_on })}
      />
      <DateInput
        label={copy.job.followUpOn}
        saved={job.follow_up_on}
        onSave={(follow_up_on) => change.mutateAsync({ follow_up_on })}
      />
    </>
  );
}

export function JobNote({ job, ref }: { job: JobDetails; ref: Ref<HTMLTextAreaElement> }) {
  const id = useId();
  const change = useChangeJob(job.id);
  const draft = useDraft(job.note, (note) => change.mutateAsync({ note }));
  return (
    <div className="stack job-note">
      <div className="row">
        <label className="field-label" htmlFor={id}>
          {copy.job.notes}
        </label>
        <SaveNote state={draft.state} />
      </div>
      <textarea
        className="control"
        id={id}
        ref={ref}
        rows={3}
        maxLength={10_000}
        value={draft.text}
        onChange={(event) => {
          draft.type(event.target.value);
        }}
      />
      {draft.other !== null && (
        <>
          <Banner kind="warning" announce>
            {copy.job.noteChanged} {draft.other || copy.job.emptyNote}
          </Banner>
          <div className="row">
            <Button onClick={draft.keepMine}>{copy.job.keepMine}</Button>
            <Button onClick={draft.useOther}>{copy.job.useOther}</Button>
          </div>
        </>
      )}
      {draft.error !== null && <ErrorBanner error={draft.error} onRetry={draft.retry} />}
    </div>
  );
}
