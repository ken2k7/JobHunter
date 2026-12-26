/** "Did you finish this application?", once, when Dad comes back from the job posting. */
import { createContext, use, useEffect, useState, type ReactNode } from "react";

import { jobName, useSetStatus, type JobRow } from "../app/jobs";
import { copy } from "../copy";
import { Button } from "./Button";
import { Dialog } from "./Dialog";

const AskLater = createContext<(job: JobRow) => void>(() => undefined);

/** Asks about this job when Dad comes back to the app. */
export function useAskLater() {
  return use(AskLater);
}

function Question({ job, onClose }: { job: JobRow; onClose: () => void }) {
  const { setStatus } = useSetStatus(job);
  const [isBack, setIsBack] = useState(false);
  useEffect(() => {
    let left = !document.hasFocus() || document.hidden;
    const leave = () => {
      left = true;
    };
    const comeBack = () => {
      if (left && !document.hidden) {
        setIsBack(true);
      }
    };
    const change = () => {
      (document.hidden ? leave : comeBack)();
    };
    window.addEventListener("blur", leave);
    window.addEventListener("focus", comeBack);
    document.addEventListener("visibilitychange", change);
    return () => {
      window.removeEventListener("blur", leave);
      window.removeEventListener("focus", comeBack);
      document.removeEventListener("visibilitychange", change);
    };
  }, []);
  const answer = (status: string) => () => {
    onClose();
    setStatus(status);
  };
  return (
    <Dialog title={copy.job.finished} text={jobName(job)} open={isBack} onClose={onClose}>
      <div className="dialog-actions">
        <Button kind="primary" onClick={answer("applied")}>
          {copy.job.yes}
        </Button>
        <Button onClick={onClose}>{copy.job.notYet}</Button>
        <Button onClick={answer("closed")}>{copy.job.closed}</Button>
      </div>
    </Dialog>
  );
}

export function FinishQuestion({ children }: { children: ReactNode }) {
  const [job, setJob] = useState<JobRow | null>(null);
  const askLater = (opened: JobRow) => {
    // Dad can also read the posting of a job that he applied for long ago.
    setJob(opened.status_id === "applying" ? opened : null);
  };
  return (
    <AskLater value={askLater}>
      {children}
      {job && (
        <Question
          key={job.updated_at}
          job={job}
          onClose={() => {
            setJob(null);
          }}
        />
      )}
    </AskLater>
  );
}
