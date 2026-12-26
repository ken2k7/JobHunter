/** What Dad should know about the Excel file (SPEC.md Section 15). */
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "../api/client";
import { keys, useExcel } from "../app/data";
import { copy } from "../copy";
import { Button } from "./Button";
import { Banner, ErrorBanner } from "./Messages";

function NewStatus({ label }: { label: string }) {
  const client = useQueryClient();
  const answer = useMutation({
    mutationFn: (add: boolean) => api("post", "/api/excel/statuses", { body: { label, add } }),
    onSuccess: (excel) => {
      client.setQueryData(keys.excel, excel);
      void client.invalidateQueries({ queryKey: keys.statuses });
      void client.invalidateQueries({ queryKey: keys.jobs });
    },
  });
  return (
    <>
      <Banner
        action={
          <span className="row">
            <Button
              busy={answer.isPending}
              onClick={() => {
                answer.mutate(true);
              }}
            >
              {copy.excel.add}
            </Button>
            <Button
              kind="quiet"
              onClick={() => {
                answer.mutate(false);
              }}
            >
              {copy.excel.refuse}
            </Button>
          </span>
        }
      >
        {copy.excel.newStatus(label)}
      </Banner>
      {answer.error && <ErrorBanner error={answer.error} />}
    </>
  );
}

export function ExcelNotes() {
  const excel = useExcel().data;
  if (!excel) {
    return null; // The jobs are more important than a message about a file.
  }
  return (
    <>
      {excel.new_statuses.map((label) => (
        <NewStatus key={label} label={label} />
      ))}
      {excel.state === "open" && <Banner>{copy.excel.open}</Banner>}
      {excel.state === "failed" && <Banner kind="warning">{copy.excel.failed}</Banner>}
      {excel.kept_copy && <Banner>{copy.excel.keptCopy(excel.kept_copy)}</Banner>}
    </>
  );
}
