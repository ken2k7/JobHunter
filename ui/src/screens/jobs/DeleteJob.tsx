/** Deletes one job after showing exactly which files go with it (SPEC.md Section 19.5). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { useLocation, useNavigate } from "react-router";

import { api } from "../../api/client";
import { keys } from "../../app/data";
import type { JobDetails } from "../../app/jobs";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { ErrorBanner } from "../../components/Messages";
import { useToast } from "../../components/Toast";
import { copy } from "../../copy";

const words = copy.data.job;

export function DeleteJob({ job }: { job: JobDetails }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const { search } = useLocation();
  const toast = useToast();
  const [asking, setAsking] = useState(false);
  const path = { job_id: job.id };
  const plan = useQuery({
    queryKey: [...keys.data, "job", job.id],
    queryFn: () => api("get", "/api/jobs/{job_id}/deletion", { path }),
    enabled: asking,
    gcTime: 0,
  });
  const remove = useMutation({
    mutationFn: () => api("delete", "/api/jobs/{job_id}", { path }),
    onSuccess: async () => {
      toast.say(words.done);
      await navigate({ pathname: "/jobs", search });
      await client.invalidateQueries();
    },
  });
  const error = plan.error ?? remove.error;
  return (
    <div>
      <Button
        kind="quiet"
        icon={<Trash2 size="1.2em" aria-hidden="true" />}
        onClick={() => {
          remove.reset();
          setAsking(true);
        }}
      >
        {words.button}
      </Button>
      <ConfirmDialog
        danger
        open={asking}
        title={words.title}
        text={words.text}
        confirm={words.button}
        busy={remove.isPending}
        unavailable={!plan.data}
        onConfirm={() => {
          remove.mutate();
        }}
        onClose={() => {
          setAsking(false);
        }}
      >
        <p>
          <strong>{`${job.title}, ${job.company}`}</strong>
        </p>
        {plan.data &&
          (plan.data.files.length > 0 ? (
            <div>
              <p>{words.files}</p>
              <ul className="plain-list">
                {plan.data.files.map((name) => (
                  <li key={name}>{name}</li>
                ))}
                {plan.data.more_files > 0 && <li>{words.more(plan.data.more_files)}</li>}
              </ul>
            </div>
          ) : (
            <p>{words.noFiles}</p>
          ))}
        {error && <ErrorBanner error={error} />}
      </ConfirmDialog>
    </div>
  );
}
