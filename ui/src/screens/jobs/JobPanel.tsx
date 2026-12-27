/** One job, beside the list or in place of it (SPEC.md Section 17.5). */
import { ArrowLeft, CircleCheck, TriangleAlert, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate, useParams } from "react-router";

import { moment } from "../../app/dates";
import { useJobActions } from "../../app/jobActions";
import { useJob, type JobDetails } from "../../app/jobs";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/Messages";
import { StatusSelect } from "../../components/StatusSelect";
import { copy } from "../../copy";
import { ContactDrawer } from "./ContactDrawer";
import { DeleteJob } from "./DeleteJob";
import { JobDates, JobNote } from "./JobFields";
import { JobTabs } from "./JobTabs";

const words = copy.job;

function JobView({ job }: { job: JobDetails }) {
  const actions = useJobActions(job);
  const statusId = useId();
  const [showContact, setShowContact] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const note = useRef<HTMLTextAreaElement>(null);
  const location = useLocation();
  const wantsNote = (location.state as { focus?: string } | null)?.focus === "note";
  const isNew = useRef(true);
  useEffect(() => {
    if (wantsNote) {
      note.current?.focus();
    } else if (isNew.current) {
      heading.current?.focus();
    }
    isNew.current = false;
    // The key is new each time that "Add note" is chosen, also when this job is already open.
  }, [wantsNote, location.key]);
  const { verification } = job;
  const isOpen = verification.state === "confirmed_open";
  const checked = moment(verification.checked_at);
  return (
    <>
      <header>
        <h2 ref={heading} tabIndex={-1}>
          {job.title}
        </h2>
        <p>{[job.company, job.location].filter(Boolean).join(", ")}</p>
        <p>
          <strong>{copy.jobs.matches[job.fit_label]}</strong>
        </p>
        <p className="job-checked muted">
          {isOpen && <CircleCheck size="1.1em" aria-hidden="true" />}
          {isOpen ? words.checkedOpen(checked) : words.lastChecked(checked)}
        </p>
      </header>
      <div className="stack job-buttons">
        <div className="row">
          <Button kind="primary" busy={actions.isOpening} onClick={actions.openPosting}>
            {words.apply}
          </Button>
          {!isOpen && (
            <p className="job-warning">
              <TriangleAlert size="1.2em" aria-hidden="true" />
              {copy.jobs.checkOpen}
            </p>
          )}
        </div>
        <div className="row">
          <Button onClick={actions.openResume}>{copy.jobs.openResume}</Button>
          {actions.canMakePdf && (
            <Button busy={actions.isMakingPdf} onClick={actions.openPdf}>
              {copy.jobs.openPdf}
            </Button>
          )}
          {job.cover_letter !== null && (
            <Button onClick={actions.openLetter}>{copy.jobs.openLetter}</Button>
          )}
          {job.cover_letter !== null && actions.canMakePdf && (
            <Button busy={actions.isMakingPdf} onClick={actions.openLetterPdf}>
              {copy.jobs.openLetterPdf}
            </Button>
          )}
          <Button onClick={actions.openNotes}>{copy.jobs.openNotes}</Button>
          <Button onClick={actions.showFolder}>{copy.jobs.showFolder}</Button>
          <Button onClick={actions.ask}>{copy.jobs.ask}</Button>
          <Button
            onClick={() => {
              setShowContact(true);
            }}
          >
            {words.details}
          </Button>
        </div>
      </div>
      <div className="job-fields">
        <div className="filter">
          <label htmlFor={statusId}>{copy.jobs.status}</label>
          <StatusSelect job={job} id={statusId} />
        </div>
        <JobDates job={job} />
      </div>
      <JobNote job={job} ref={note} />
      <JobTabs job={job} actions={actions} />
      <DeleteJob job={job} />
      <ContactDrawer
        job={job}
        open={showContact}
        onClose={() => {
          setShowContact(false);
        }}
      />
    </>
  );
}

function LoadJob({ id }: { id: number }): ReactNode {
  const job = useJob(id);
  if (job.data) {
    return <JobView job={job.data} />;
  }
  return (
    job.error && (
      <ErrorBanner
        error={job.error}
        onRetry={() => {
          void job.refetch();
        }}
      />
    )
  );
}

export function JobPanel() {
  const { jobId = "" } = useParams();
  const { search } = useLocation();
  const navigate = useNavigate();
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    // Another job starts at the top. In a narrow window the page itself moves.
    if (panel.current) {
      panel.current.scrollTop = 0;
    }
    const list = document.querySelector(".page");
    if (list && getComputedStyle(list).display === "none") {
      document.documentElement.scrollTop = 0;
    }
  }, [jobId]);
  const close = () => {
    void navigate({ pathname: "/jobs", search });
  };
  return (
    <aside
      className="job-panel"
      ref={panel}
      aria-label={words.tabs}
      onKeyDown={(event) => {
        // Lists and menus use this key first.
        if (event.key === "Escape" && !event.defaultPrevented) {
          close();
        }
      }}
    >
      <div className="job-panel-top">
        <Button kind="quiet" icon={<ArrowLeft size="1.2em" aria-hidden="true" />} onClick={close}>
          {words.back}
        </Button>
        <Button
          kind="quiet"
          className="icon-button"
          icon={<X size="1.25em" aria-hidden="true" />}
          aria-label={copy.close}
          onClick={close}
        />
      </div>
      <LoadJob key={jobId} id={Number(jobId)} />
    </aside>
  );
}
