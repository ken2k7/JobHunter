/** The search that is running, and how the last one ended (Section 17.4). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";

import { api, ApiError, type Schema } from "../api/client";
import { keys, useSession } from "../app/data";
import { missingFor, resultText, useMinutes, type Batch } from "../app/search";
import { helperOf } from "../app/helper";
import { copy } from "../copy";
import { Button } from "./Button";
import { ConfirmDialog } from "./Dialog";
import { Banner, ErrorBanner, errorText } from "./Messages";

type Request = Schema["RequestInfo"];

function Elapsed({ since }: { since: string }) {
  return <span>{copy.search.elapsed(useMinutes(since))}</span>;
}

function Counts({ counts }: { counts: Request["counts"] }) {
  const known = (["found", "unique", "open", "selected"] as const).filter((name) => counts[name]);
  return known.length ? (
    <dl className="search-counts">
      {known.map((name) => (
        <div key={name}>
          <dt>{copy.search.counts[name]}</dt>
          <dd>{counts[name]}</dd>
        </div>
      ))}
    </dl>
  ) : null;
}

function CancelSearch({ request }: { request: Request }) {
  const [asking, setAsking] = useState(false);
  const client = useQueryClient();
  const cancel = useMutation({
    mutationFn: () =>
      api("post", "/api/requests/{request_id}/cancel", { path: { request_id: request.id } }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: keys.batches });
      setAsking(false);
    },
  });
  return (
    <>
      <Button
        onClick={() => {
          setAsking(true);
        }}
      >
        {copy.search.cancel}
      </Button>
      <ConfirmDialog
        title={copy.search.cancelTitle}
        text={copy.search.cancelText}
        confirm={copy.search.cancelConfirm}
        keep={copy.search.cancelKeep}
        danger
        busy={cancel.isPending}
        open={asking}
        onConfirm={() => {
          cancel.mutate();
        }}
        onClose={() => {
          setAsking(false);
        }}
      >
        {cancel.error && <ErrorBanner error={cancel.error} />}
      </ConfirmDialog>
    </>
  );
}

export function SearchPanel({ request }: { request: Request }) {
  const session = useSession().data;
  const waiting = request.state === "queued";
  const offline = waiting && !["ready", "working"].includes(session?.helper_state ?? "");
  const text = offline
    ? copy.requests.offline(helperOf(session))
    : waiting
      ? copy.search.started
      : request.message || copy.requests.running;
  const { stage_number: step, stage_count: steps } = request;
  return (
    <section className="panel stack" aria-labelledby="search-title">
      <div className="item-header search-header">
        <h2 id="search-title">{copy.search.title}</h2>
        <CancelSearch request={request} />
      </div>
      {/* Only the message is read aloud, so it speaks once for each step and not every minute. */}
      <p role="status">{text}</p>
      {!waiting && (
        <>
          {step !== null && steps !== null && (
            <progress
              className="search-bar"
              value={step}
              max={steps}
              aria-label={copy.search.steps(step, steps)}
            />
          )}
          <p className="row muted">
            {step !== null && steps !== null && <span>{copy.search.steps(step, steps)}</span>}
            {request.started_at && <Elapsed since={request.started_at} />}
          </p>
          <Counts counts={request.counts} />
          <p className="muted">{copy.search.leave}</p>
        </>
      )}
    </section>
  );
}

/** Stays until Dad closes it, also after the app was opened again. */
export function SearchResult(props: { batch: Batch; announce: boolean }) {
  const { batch } = props;
  const client = useQueryClient();
  const navigate = useNavigate();
  const close = useMutation({
    mutationFn: () => api("put", "/api/settings", { body: { seen_batch: batch.id } }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.batches }),
  });
  const retry = useMutation({
    mutationFn: () =>
      api("post", "/api/requests/{request_id}/retry", { path: { request_id: batch.request.id } }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.batches }),
  });
  const text = resultText(batch);
  if (!text) {
    return null;
  }
  const missing = batch.outcome === "none" ? missingFor("no_preferences") : null;
  return (
    <>
      <Banner
        kind={batch.outcome === "failed" ? "error" : "info"}
        announce={props.announce}
        action={
          <>
            {batch.outcome === "failed" && (
              <Button
                busy={retry.isPending}
                onClick={() => {
                  retry.mutate();
                }}
              >
                {copy.tryAgain}
              </Button>
            )}
            {missing && (
              <Button
                onClick={() => {
                  void navigate(missing.to);
                }}
              >
                {copy.profile.lookingFor}
              </Button>
            )}
            <Button
              kind="quiet"
              className="icon-button"
              icon={<X size="1.25em" aria-hidden="true" />}
              aria-label={copy.search.closeMessage}
              busy={close.isPending}
              onClick={() => {
                close.mutate();
              }}
            />
          </>
        }
      >
        {text}
      </Banner>
      {retry.error && <SearchProblem error={retry.error} />}
      {close.error && <ErrorBanner error={close.error} />}
    </>
  );
}

/** A search could not start. If something is missing, a button leads to it. */
export function SearchProblem({ error }: { error: unknown }) {
  const navigate = useNavigate();
  const missing = error instanceof ApiError ? missingFor(error.code) : null;
  return (
    <Banner
      kind={missing ? "warning" : "error"}
      announce
      action={
        missing && (
          <Button
            onClick={() => {
              void navigate(missing.to);
            }}
          >
            {missing.label}
          </Button>
        )
      }
    >
      {errorText(error)}
    </Banner>
  );
}
