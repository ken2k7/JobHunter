import { Page } from "../components/Page";
import { copy } from "../copy";

export function Profile() {
  return (
    <Page title={copy.profile.title}>
      <p className="empty">{copy.notBuiltYet}</p>
    </Page>
  );
}
