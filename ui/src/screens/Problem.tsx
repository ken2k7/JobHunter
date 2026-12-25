import { isRouteErrorResponse, useRouteError } from "react-router";

import { Page } from "../components/Page";
import { copy } from "../copy";

/** A mistake in one screen must not leave an empty window. */
export function Problem() {
  const error = useRouteError();
  const missing = isRouteErrorResponse(error) && error.status === 404;
  return missing ? (
    <NotFound />
  ) : (
    <main className="start-message">
      <h1>{copy.errors.screenTitle}</h1>
      <p>{copy.errors.unexpected}</p>
    </main>
  );
}

export function NotFound() {
  return (
    <Page title={copy.errors.notFoundTitle}>
      <p>{copy.errors.notFound}</p>
    </Page>
  );
}
