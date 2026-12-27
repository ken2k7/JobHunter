/** Deletes what was said. The files that were changed stay as they are. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";

import { api, type Schema } from "../api/client";
import { keys } from "../app/data";
import { Button } from "../components/Button";
import { ConfirmDialog } from "../components/Dialog";
import { useToast } from "../components/Toast";
import { copy } from "../copy";

const words = copy.chat;

export function ClearChat({ chat, text }: { chat: Schema["ChatInfo"]; text: string }) {
  const toast = useToast();
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
  const clear = useMutation({
    mutationFn: () => api("delete", "/api/chats/{job_id}", { path: { job_id: chat.job_id } }),
    onSuccess: (empty) => {
      client.setQueryData(keys.chat(chat.job_id), empty);
      setAsking(false);
    },
    onError: toast.error,
  });
  return (
    <>
      {chat.messages.length > 0 && (
        <Button
          kind="quiet"
          icon={<Trash2 size="1.1em" aria-hidden="true" />}
          onClick={() => {
            setAsking(true);
          }}
        >
          {words.clear}
        </Button>
      )}
      <ConfirmDialog
        title={words.clearTitle}
        text={text}
        confirm={words.clear}
        danger
        busy={clear.isPending}
        open={asking}
        onConfirm={() => {
          clear.mutate();
        }}
        onClose={() => {
          setAsking(false);
        }}
      />
    </>
  );
}
