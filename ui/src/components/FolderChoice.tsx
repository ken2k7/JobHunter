import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FolderOpen } from "lucide-react";
import { useState } from "react";

import { api, type Schema } from "../api/client";
import { keys, useSession } from "../app/data";
import { needsClaude } from "../app/helper";
import { HelperState } from "../app/HelperState";
import { copy, type Helper } from "../copy";
import { Button } from "./Button";
import { ConfirmDialog } from "./Dialog";
import { Banner, ErrorBanner } from "./Messages";

/** Shows the shared folder, lets a person choose it in a Windows dialog, and tests it. */
export function FolderChoice(props: { connection: Schema["ConnectionInfo"]; helper: Helper }) {
  const { connection, helper } = props;
  const client = useQueryClient();
  const mustConnect = needsClaude(useSession().data);
  const [asking, setAsking] = useState(false);
  const choose = useMutation({
    mutationFn: () => api("post", "/api/settings/exchange-folder"),
    onSuccess: (settings) => {
      client.setQueryData(keys.settings, settings);
      return client.invalidateQueries({ queryKey: keys.session });
    },
  });
  const test = useMutation({
    mutationFn: () =>
      api("post", "/api/settings/test-connections", { query: { only: "exchange" } }),
    onSuccess: () => client.invalidateQueries(),
  });
  return (
    <>
      <HelperState state={connection.state} name={helper} />
      {helper !== null && connection.state === "off" && <p>{copy.settings.offline(helper)}</p>}
      {helper === null && !mustConnect && ["off", "needs_help"].includes(connection.state) && (
        <p>{copy.settings.checkHere}</p>
      )}
      {connection.can_change ? (
        <div className="stack">
          <div>
            <p className="field-label">{copy.settings.sharedFolder}</p>
            <p>{connection.folder ?? copy.settings.noFolder}</p>
          </div>
          <Button
            kind={connection.folder ? "secondary" : "primary"}
            icon={<FolderOpen size="1.25em" aria-hidden="true" />}
            busy={choose.isPending}
            onClick={() => {
              if (connection.folder) {
                setAsking(true);
              } else {
                choose.mutate();
              }
            }}
          >
            {connection.folder ? copy.settings.changeFolder : copy.settings.chooseFolder}
          </Button>
          <ConfirmDialog
            open={asking}
            title={copy.settings.changeFolderTitle}
            text={copy.settings.changeFolderText(helper)}
            confirm={copy.settings.changeFolder}
            onClose={() => {
              setAsking(false);
            }}
            onConfirm={() => {
              setAsking(false);
              choose.mutate();
            }}
          />
          {choose.error && <ErrorBanner error={choose.error} />}
        </div>
      ) : (
        <p>{copy.settings.ownFolder}</p>
      )}
      {connection.folder && !connection.folder_works && (
        <Banner kind="warning">{copy.settings.folderFails(helper)}</Banner>
      )}
      {connection.can_change && connection.folder_works && !connection.folder_known && (
        <Banner kind="warning">{copy.settings.folderNew(helper)}</Banner>
      )}
      {connection.folder && (
        <div className="row">
          <Button
            busy={test.isPending}
            onClick={() => {
              test.mutate();
            }}
          >
            {copy.settings.testConnection}
          </Button>
          <span role="status">
            {test.data?.exchange?.folder_works ? copy.settings.folderWorks : ""}
          </span>
        </div>
      )}
      {test.error && <ErrorBanner error={test.error} />}
    </>
  );
}
