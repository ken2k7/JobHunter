import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, type Schema } from "../api/client";
import { useSession } from "../app/data";
import { helperOf } from "../app/helper";
import { copy } from "../copy";
import { Button } from "./Button";
import { ErrorBanner } from "./Messages";

/** Work on the Helper's laptop that Dad is waiting for. */
export function RequestPanel(props: { request: Schema["RequestInfo"]; title: string }) {
  const { request } = props;
  const client = useQueryClient();
  const session = useSession();
  const cancel = useMutation({
    mutationFn: () =>
      api("post", "/api/requests/{request_id}/cancel", { path: { request_id: request.id } }),
    onSuccess: () => client.invalidateQueries(),
  });
  const waiting = request.state === "queued";
  const offline = waiting && !["ready", "working"].includes(session.data?.helper_state ?? "");
  const text = offline
    ? copy.requests.offline(helperOf(session.data))
    : waiting
      ? copy.requests.waiting
      : request.message || copy.requests.running;
  return (
    <div className="panel stack">
      <h2>{props.title}</h2>
      <p role="status">{text}</p>
      <p className="muted">{copy.profile.readingLeave}</p>
      <Button
        busy={cancel.isPending}
        onClick={() => {
          cancel.mutate();
        }}
      >
        {copy.requests.cancel}
      </Button>
      {cancel.error && <ErrorBanner error={cancel.error} />}
    </div>
  );
}
