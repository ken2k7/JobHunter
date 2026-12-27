import { ExternalLink } from "lucide-react";
import type { ReactNode } from "react";

import type { Schema } from "../../api/client";
import { useStatuses } from "../../app/data";
import { momentAlone, shortDay } from "../../app/dates";
import type { useJobActions } from "../../app/jobActions";
import type { JobDetails } from "../../app/jobs";
import { Button } from "../../components/Button";
import { Tabs } from "../../components/Tabs";
import { copy } from "../../copy";

const words = copy.job;

type Actions = ReturnType<typeof useJobActions>;

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3>{title}</h3>
      {children}
    </section>
  );
}

function Points({ title, points }: { title: string; points: string[] }) {
  return points.length ? (
    <Part title={title}>
      <ul className="points">
        {points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
    </Part>
  ) : null;
}

function Overview({ job }: { job: JobDetails }) {
  return (
    <div className="job-parts">
      <Part title={words.aboutCompany}>
        <p>{job.notes.company}</p>
      </Part>
      <Part title={words.aboutPosition}>
        <p>{job.notes.position}</p>
      </Part>
      <Points title={words.whyItFits} points={job.fit.reasons} />
      <Points title={words.gaps} points={job.fit.gaps} />
      <Points title={words.checkFirst} points={job.fit.check_first} />
      {job.notes.sources.length > 0 && (
        <Part title={words.sources}>
          <ul className="points">
            {job.notes.sources.map((source) => (
              <li key={source.url}>
                <a href={source.url} target="_blank" rel="noreferrer">
                  {source.title}
                </a>
              </li>
            ))}
          </ul>
        </Part>
      )}
    </div>
  );
}

type Change = Schema["ResumeChange"];

/** The words themselves, with a label as well as a colour. */
function Wording({ label, kind, lines }: { label?: string; kind: string; lines: string[] }) {
  return (
    <div className={`wording ${kind}`}>
      {label && <strong className="small">{label}</strong>}
      {lines.map((line, index) => (
        <p key={`${String(index)} ${line}`}>{line}</p>
      ))}
    </div>
  );
}

export function ChangeCard({ change }: { change: Change }) {
  const isRewritten = change.before.length > 0 && change.after.length > 0;
  return (
    <li className="change-card">
      <p className="badge">{words.kinds[change.kind]}</p>
      <h3>{change.what}</h3>
      {isRewritten ? (
        <>
          <Wording label={words.before} kind="before" lines={change.before} />
          <Wording label={words.after} kind="after" lines={change.after} />
        </>
      ) : (
        <Wording
          kind={{ left_out: "before", added: "after" }[change.kind as string] ?? "same"}
          lines={[...change.after, ...change.before]}
        />
      )}
      {change.why && (
        <p>
          <strong>{words.why}:</strong> {change.why}
        </p>
      )}
      {change.requirement && (
        <p className="muted small">
          {words.requirement}: {change.requirement}
        </p>
      )}
    </li>
  );
}

function Changes({ job, actions }: { job: JobDetails; actions: Actions }) {
  if (!job.are_changes_known) {
    return <p>{words.changesWaiting}</p>;
  }
  if (!job.resume_changes.length) {
    return <p>{words.noChanges}</p>;
  }
  return (
    <div className="stack">
      <p className="muted">{words.changesExplain}</p>
      {job.has_left_out_lines && (
        <div className="row">
          <p>{words.putBackText}</p>
          <Button busy={actions.isPuttingBack} onClick={actions.putBack}>
            {words.putBack}
          </Button>
        </div>
      )}
      <ol className="change-list">
        {job.resume_changes.map((change, index) => (
          <ChangeCard key={`${String(index)} ${change.what}`} change={change} />
        ))}
      </ol>
    </div>
  );
}

function Letter({ job, actions }: { job: JobDetails; actions: Actions }) {
  if (job.cover_letter === null) {
    return (
      <div className="stack">
        <p>{words.noLetter}</p>
        <div className="row">
          <Button onClick={actions.ask}>{words.askInChat}</Button>
        </div>
      </div>
    );
  }
  return (
    <div className="stack">
      <p className="muted">{words.letterExplain}</p>
      <div className="row">
        <Button onClick={actions.openLetter}>{copy.jobs.openLetter}</Button>
        <Button onClick={actions.ask}>{words.changeInChat}</Button>
      </div>
      <p className="posting-text">{job.cover_letter}</p>
    </div>
  );
}

function Posting({ job, onOpen }: { job: JobDetails; onOpen: () => void }) {
  const facts: [string, string | null][] = [
    [words.found, momentAlone(job.found_at)],
    [words.checked, momentAlone(job.verification.checked_at)],
    [words.posted, job.posted_on && shortDay(job.posted_on)],
    [words.closes, job.closes_on && shortDay(job.closes_on)],
    [words.salary, job.salary_text],
  ];
  return (
    <div className="stack">
      <dl className="facts">
        {facts.map(
          ([label, value]) =>
            value && (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ),
        )}
        <div>
          <dt>{words.original}</dt>
          <dd>
            {/* The same as the main button, so that the history knows about it. */}
            <a
              className="posting-link"
              href={job.posting_url}
              onClick={(event) => {
                event.preventDefault();
                onOpen();
              }}
            >
              {job.posting_url} <ExternalLink size="1em" aria-hidden="true" />
            </a>
          </dd>
        </div>
      </dl>
      <h3>{words.savedText}</h3>
      <p className="posting-text">{job.posting_text}</p>
    </div>
  );
}

function History({ job }: { job: JobDetails }) {
  const statuses = useStatuses().data?.statuses ?? [];
  // A word from Excel that Dad did not want as a status has no label. It is shown as it was.
  const label = (id: string | null) =>
    statuses.find((status) => status.id === id)?.label ?? id ?? "";
  const text = (event: Schema["JobEvent"]): string => {
    const { kind, old_value: before, new_value: now } = event;
    switch (kind) {
      case "status":
        if (event.origin === "system") {
          return words.events.keptStatus(label(now));
        }
        return words.events.status(label(before), label(now));
      case "note":
        return now ? words.events.note(now) : words.events.noteRemoved;
      case "follow_up":
        return now ? words.events.followUp(shortDay(now)) : words.events.followUpRemoved;
      default:
        return words.events[kind];
    }
  };
  return (
    <ol className="history">
      {job.events.map((event, index) => (
        <li key={job.events.length - index}>
          <span>{text(event)}</span>
          <span className="muted small">
            <time dateTime={event.created_at}>{momentAlone(event.created_at)}</time>
            {event.origin === "excel" && `. ${words.events.inExcel}`}
          </span>
        </li>
      ))}
    </ol>
  );
}

export function JobTabs({ job, actions }: { job: JobDetails; actions: Actions }) {
  return (
    <Tabs
      label={words.tabs}
      tabs={[
        { id: "overview", label: words.overview, content: () => <Overview job={job} /> },
        {
          id: "changes",
          label: words.changes,
          content: () => <Changes job={job} actions={actions} />,
        },
        {
          id: "letter",
          label: words.letter,
          content: () => <Letter job={job} actions={actions} />,
        },
        {
          id: "posting",
          label: words.posting,
          content: () => <Posting job={job} onOpen={actions.openPosting} />,
        },
        { id: "history", label: words.history, content: () => <History job={job} /> },
      ]}
    />
  );
}
