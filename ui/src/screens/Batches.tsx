import { Page } from "../components/Page";
import { copy } from "../copy";

export function Batches() {
  return (
    <Page title={copy.batches.title}>
      <p className="empty">{copy.batches.empty}</p>
    </Page>
  );
}
