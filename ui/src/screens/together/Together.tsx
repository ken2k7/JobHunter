/** One chat that changes several resumes in the same way (SPEC.md Section 18.5). */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Schema } from "../../api/client";
import { useSession, useStatuses } from "../../app/data";
import { jobName, useJobFilters, useJobs, type JobRow } from "../../app/jobs";
import { ClearChat } from "../../chat/ClearChat";
import { chatQuery, Conversation } from "../../chat/Conversation";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/Messages";
import { Page } from "../../components/Page";
import { ToastProvider } from "../../components/Toast";
import { copy } from "../../copy";
import { JobFilters } from "../jobs/JobFilters";

const words = copy.together;
/** The number of the chat that belongs to no single job. */
const TOGETHER = 0;
const MOST = 20;

type Chosen = { chosen: ReadonlySet<number>; onChoose: (chosen: ReadonlySet<number>) => void };

function Resume(props: { job: JobRow; isOn: boolean; isFull: boolean; onChange: () => void }) {
  const { job, isOn } = props;
  const statuses = useStatuses().data?.statuses ?? [];
  const status = statuses.find((one) => one.id === job.status_id)?.label;
  return (
    <li>
      <label className="choice">
        <input
          type="checkbox"
          aria-label={jobName(job)}
          checked={isOn}
          disabled={props.isFull && !isOn}
          onChange={props.onChange}
        />
        <span>
          <strong>{job.title}</strong>
          <br />
          {job.company}
          <span className="muted">
            {" "}
            · {copy.jobs.matches[job.fit_label]}
            {status && ` · ${status}`}
          </span>
        </span>
      </label>
    </li>
  );
}

function Chooser({ chosen, onChoose }: Chosen) {
  const filters = useJobFilters();
  const jobs = useJobs(filters.values);
  const first = jobs.data?.pages[0];
  const rows = jobs.data?.pages.flatMap((page) => page.jobs) ?? [];
  if (jobs.error) {
    return (
      <ErrorBanner
        error={jobs.error}
        onRetry={() => {
          void jobs.refetch();
        }}
      />
    );
  }
  if (!first) {
    return null;
  }
  const all = Object.values(first.counts).reduce((sum, count) => sum + count, 0);
  if (all === 0) {
    return <p className="empty">{words.noJobs}</p>;
  }
  const isFull = chosen.size >= MOST;
  return (
    <>
      <JobFilters filters={filters} matching={first.matching} all={all} />
      {rows.length ? (
        <ul className="resume-choices">
          {rows.map((job) => (
            <Resume
              key={job.id}
              job={job}
              isOn={chosen.has(job.id)}
              isFull={isFull}
              onChange={() => {
                const next = new Set(chosen);
                if (!next.delete(job.id)) {
                  next.add(job.id);
                }
                onChoose(next);
              }}
            />
          ))}
          {jobs.hasNextPage && (
            <li>
              <Button
                busy={jobs.isFetchingNextPage}
                onClick={() => {
                  void jobs.fetchNextPage();
                }}
              >
                {copy.jobs.more}
              </Button>
            </li>
          )}
        </ul>
      ) : (
        <p className="empty">{copy.jobs.noMatch}</p>
      )}
      <div className="row">
        <p role="status">
          <strong>{words.chosen(chosen.size)}</strong>
          {isFull && ` ${words.most(MOST)}`}
        </p>
        <Button
          unavailable={rows.length === 0}
          onClick={() => {
            onChoose(new Set([...chosen, ...rows.map((job) => job.id)].slice(0, MOST)));
          }}
        >
          {words.chooseShown}
        </Button>
        {chosen.size > 0 && (
          <Button
            kind="quiet"
            onClick={() => {
              onChoose(new Set());
            }}
          >
            {words.chooseNone}
          </Button>
        )}
      </div>
    </>
  );
}

function Chat({ chat, session }: { chat: Schema["ChatInfo"]; session: Schema["SessionInfo"] }) {
  // The same resumes as last time, so that a second wish needs no new choice.
  const [chosen, setChosen] = useState<ReadonlySet<number>>(
    () => new Set(chat.chosen.map((job) => job.job_id)),
  );
  return (
    <>
      <section className="panel stack">
        <h2>{words.choose}</h2>
        <Chooser chosen={chosen} onChoose={setChosen} />
      </section>
      <section className="panel stack">
        <div className="row">
          <h2>{words.tell}</h2>
          <ClearChat chat={chat} text={words.clearText} />
        </div>
        <div className="chat-in-page">
          <Conversation chat={chat} session={session} jobs={[...chosen]} />
        </div>
      </section>
    </>
  );
}

export function Together() {
  const session = useSession().data;
  const chat = useQuery({ ...chatQuery(TOGETHER), refetchOnMount: "always" });
  return (
    <ToastProvider>
      <Page title={words.title}>
        <p>{words.explain}</p>
        {chat.error && (
          <ErrorBanner
            error={chat.error}
            onRetry={() => {
              void chat.refetch();
            }}
          />
        )}
        {session && chat.data && <Chat chat={chat.data} session={session} />}
      </Page>
    </ToastProvider>
  );
}
