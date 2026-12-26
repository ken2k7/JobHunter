import { Search } from "lucide-react";
import { useState } from "react";

import { useBatches } from "../app/data";
import { useStartSearch } from "../app/search";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/Messages";
import { Page } from "../components/Page";
import { SearchPanel, SearchProblem, SearchResult } from "../components/Search";
import { copy } from "../copy";

export function Jobs() {
  const batches = useBatches();
  const start = useStartSearch();
  const newest = batches.data?.batches[0];
  const running = newest?.outcome === "running";
  const [sawRunning, setSawRunning] = useState(false);
  if (running && !sawRunning) {
    setSawRunning(true);
  }
  const count = batches.data?.batches.reduce((sum, batch) => sum + batch.job_count, 0);
  return (
    <Page
      title={copy.jobs.title}
      actions={
        <Button
          kind="primary"
          icon={<Search size="1.25em" aria-hidden="true" />}
          busy={start.isPending}
          unavailable={running}
          title={running ? copy.search.alreadyRunning : undefined}
          onClick={() => {
            start.mutate();
          }}
        >
          {copy.jobs.find}
        </Button>
      }
    >
      {start.error && <SearchProblem error={start.error} />}
      {batches.error && (
        <ErrorBanner
          error={batches.error}
          onRetry={() => {
            void batches.refetch();
          }}
        />
      )}
      {newest && running && <SearchPanel request={newest.request} />}
      {newest && !running && newest.id > (batches.data?.seen_batch ?? 0) && (
        <SearchResult key={newest.id} batch={newest} announce={sawRunning} />
      )}
      {count === 0 && !running && <p className="empty">{copy.jobs.empty}</p>}
      {Boolean(count) && <p className="empty muted">{copy.notBuiltYet}</p>}
    </Page>
  );
}
