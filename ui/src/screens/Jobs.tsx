import { Search } from "lucide-react";

import { Button } from "../components/Button";
import { Page } from "../components/Page";
import { copy } from "../copy";

export function Jobs() {
  return (
    <Page
      title={copy.jobs.title}
      actions={
        <Button
          kind="primary"
          icon={<Search size="1.25em" aria-hidden="true" />}
          unavailable
          aria-describedby="still-building"
        >
          {copy.jobs.find}
        </Button>
      }
    >
      <div className="empty stack">
        <p>{copy.jobs.empty}</p>
        <p className="muted small" id="still-building">
          {copy.notBuiltYet}
        </p>
      </div>
    </Page>
  );
}
