import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useRef } from "react";

import { uploadResume, type Schema } from "../../api/client";
import { keys } from "../../app/data";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/Messages";
import { copy } from "../../copy";

/** The file is read on this laptop. Nothing is sent here. */
export function ResumeFile({ resume }: { resume: Schema["ResumeInfo"] | null }) {
  const client = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: uploadResume,
    onSuccess: async (profile) => {
      client.setQueryData(keys.profile, profile);
      await client.invalidateQueries({ queryKey: keys.contact });
      await client.invalidateQueries({ queryKey: keys.preview });
    },
  });
  return (
    <div className="stack">
      <p>{copy.resume.hint}</p>
      <input
        ref={input}
        type="file"
        hidden
        aria-label={copy.resume.choose}
        accept=".docx,.pdf"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = ""; // So the same file can be chosen again after a correction.
          if (file) {
            upload.mutate(file);
          }
        }}
      />
      <Button
        kind={resume ? "secondary" : "primary"}
        icon={<FileText size="1.25em" aria-hidden="true" />}
        busy={upload.isPending}
        onClick={() => input.current?.click()}
      >
        {resume ? copy.resume.chooseAnother : copy.resume.choose}
      </Button>
      <div role="status">
        {upload.isPending && <p>{copy.resume.reading}</p>}
        {!upload.isPending && resume && (
          <>
            <p className="field-label">{copy.resume.chosen(resume.file_name)}</p>
            <p className="muted">{copy.resume.copyKept}</p>
          </>
        )}
      </div>
      {upload.error && <ErrorBanner error={upload.error} />}
    </div>
  );
}
