/** Messages about the data itself: a repair, or a laptop that is almost full (Section 20). */
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, type Schema } from "../api/client";
import { keys } from "../app/data";
import { moment } from "../app/dates";
import { copy } from "../copy";
import { Button } from "./Button";
import { Banner } from "./Messages";

export function DataNotes({ session }: { session: Schema["SessionInfo"] }) {
  const client = useQueryClient();
  const seen = useMutation({
    mutationFn: () => api("put", "/api/settings", { body: { restored_from: "" } }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.session }),
  });
  return (
    <>
      {session.space_needed_mb > 0 && (
        <Banner kind="warning">{copy.data.space(session.space_needed_mb)}</Banner>
      )}
      {session.restored_from && (
        <Banner
          kind="warning"
          action={
            <Button
              busy={seen.isPending}
              onClick={() => {
                seen.mutate();
              }}
            >
              {copy.data.ok}
            </Button>
          }
        >
          {copy.data.restored(moment(session.restored_from))}
        </Banner>
      )}
    </>
  );
}
