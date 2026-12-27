/** Connects Dad's Claude plan with one button. He signs in on Anthropic's own page. */
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, type Schema } from "../api/client";
import { keys } from "../app/data";
import { copy } from "../copy";
import { Button } from "./Button";
import { Banner, ErrorBanner } from "./Messages";

const words = copy.claude;

export function ConnectClaude({ claude }: { claude: Schema["ClaudeInfo"] }) {
  const client = useQueryClient();
  const connect = useMutation({
    mutationFn: () => api("post", "/api/settings/claude"),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.session }),
  });
  const { state, problem } = claude;
  const isWorking = state === "installing" || state === "testing";
  const isReady = state === "connected";
  return (
    <div className="stack">
      {/* Always on the page, so that a screen reader says each new step. */}
      <p role="status">{words.states[state]}</p>
      {state === "signing_in" && <p className="muted">{words.noPage}</p>}
      {problem && <Banner kind="warning">{words.problems[problem]}</Banner>}
      {state !== "checking" && (
        <Button
          kind={state === "not_connected" ? "primary" : "secondary"}
          busy={isWorking || connect.isPending}
          onClick={() => {
            connect.mutate();
          }}
        >
          {state === "signing_in" ? words.again : isReady ? words.test : words.connect}
        </Button>
      )}
      {connect.error && <ErrorBanner error={connect.error} />}
    </div>
  );
}
