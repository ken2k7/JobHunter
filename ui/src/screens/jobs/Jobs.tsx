import { Search } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Outlet, useMatch } from "react-router";

import { useBatches, useStatuses } from "../../app/data";
import { useJobFilters, useJobs } from "../../app/jobs";
import { Button } from "../../components/Button";
import { ExcelNotes } from "../../components/ExcelNotes";
import { FinishQuestion } from "../../components/FinishQuestion";
import { ErrorBanner } from "../../components/Messages";
import { Page } from "../../components/Page";
import { SearchPanel, SearchResult } from "../../components/Search";
import { StartSearch } from "../../components/StartSearch";
import { ToastProvider } from "../../components/Toast";
import { copy } from "../../copy";
import { JobFilters, StatusCounts } from "./JobFilters";
import { JobTable, openButtonId } from "./JobTable";

function JobList({ isSearching }: { isSearching: boolean }) {
  const filters = useJobFilters();
  const jobs = useJobs(filters.values);
  const statuses = useStatuses();
  const pages = jobs.data?.pages;
  const rows = useMemo(() => pages?.flatMap((page) => page.jobs) ?? [], [pages]);
  const firstNew = useRef<number | null>(null);
  useEffect(() => {
    const job = firstNew.current === null ? undefined : rows[firstNew.current];
    if (job) {
      // The button moved down or went away. The first new job is where Dad wants to be.
      firstNew.current = null;
      document.getElementById(openButtonId(job.id))?.focus();
    }
  }, [rows]);
  const first = pages?.[0];
  const problem = jobs.error ?? statuses.error;
  if (problem) {
    return (
      <ErrorBanner
        error={problem}
        onRetry={() => {
          void jobs.refetch();
          void statuses.refetch();
        }}
      />
    );
  }
  if (!first || !statuses.data) {
    return null;
  }
  const all = Object.values(first.counts).reduce((sum, count) => sum + count, 0);
  if (all === 0) {
    return isSearching ? null : <p className="empty">{copy.jobs.empty}</p>;
  }
  return (
    <>
      <StatusCounts counts={first.counts} filters={filters} />
      <JobFilters filters={filters} matching={first.matching} all={all} />
      {rows.length ? (
        <JobTable
          jobs={rows}
          sort={filters.values.sort}
          onSort={(sort) => {
            filters.set({ sort: sort === "best" ? "" : sort });
          }}
        />
      ) : (
        <p className="empty">{copy.jobs.noMatch}</p>
      )}
      {jobs.hasNextPage && (
        <Button
          busy={jobs.isFetchingNextPage}
          onClick={() => {
            firstNew.current = rows.length;
            void jobs.fetchNextPage();
          }}
        >
          {copy.jobs.more}
        </Button>
      )}
    </>
  );
}

/** The list, and beside it the job that is open. */
function Panels({ children }: { children: ReactNode }) {
  const open = useMatch("/jobs/:jobId")?.params.jobId;
  const last = useRef(open);
  useLayoutEffect(() => {
    if (last.current && !open) {
      // Back to where Dad was. A filter can hide the row in the meantime.
      const row = document.getElementById(openButtonId(Number(last.current)));
      (row ?? document.querySelector<HTMLElement>("h1"))?.focus();
    }
    last.current = open;
    // The list is narrower beside the panel, so the row can be in another place now.
    const row = open && document.getElementById(openButtonId(Number(open)))?.closest("tr");
    if (row) {
      row.scrollIntoView({ block: "nearest" });
    }
  }, [open]);
  return (
    <ToastProvider>
      <FinishQuestion>
        <div className="panels" data-open={open !== undefined}>
          {children}
          <Outlet />
        </div>
      </FinishQuestion>
    </ToastProvider>
  );
}

export function Jobs() {
  const batches = useBatches();
  const [asking, setAsking] = useState(false);
  const newest = batches.data?.batches[0];
  const running = newest?.outcome === "running";
  const [sawRunning, setSawRunning] = useState(false);
  if (running && !sawRunning) {
    setSawRunning(true);
  }
  return (
    <Panels>
      <Page
        title={copy.jobs.title}
        actions={
          <Button
            kind="primary"
            icon={<Search size="1.25em" aria-hidden="true" />}
            unavailable={running}
            title={running ? copy.search.alreadyRunning : undefined}
            onClick={() => {
              setAsking(true);
            }}
          >
            {copy.jobs.find}
          </Button>
        }
      >
        <StartSearch
          open={asking}
          onClose={() => {
            setAsking(false);
          }}
        />
        <ExcelNotes />
        {batches.error && (
          <ErrorBanner
            error={batches.error}
            onRetry={() => {
              void batches.refetch();
            }}
          />
        )}
        {newest && running && <SearchPanel batch={newest} />}
        {newest && !running && newest.id > (batches.data?.seen_batch ?? 0) && (
          <SearchResult key={newest.id} batch={newest} announce={sawRunning} />
        )}
        {batches.data && <JobList isSearching={running} />}
      </Page>
    </Panels>
  );
}
