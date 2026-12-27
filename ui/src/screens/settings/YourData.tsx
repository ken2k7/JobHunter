/** Files, backups, the problem report and deleting data (SPEC.md Sections 17.6 and 19.5). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Schema } from "../../api/client";
import { useDataInfo, useSession } from "../../app/data";
import { moment } from "../../app/dates";
import { helperOf } from "../../app/helper";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { Banner, ErrorBanner } from "../../components/Messages";
import { copy } from "../../copy";

const words = copy.data;
type Info = Schema["DataInfo"];

export function FilesAndBackups({ folder }: { folder: string }) {
  const { data, error } = useDataInfo();
  const open = useMutation({
    mutationFn: (what: "files" | "backups") => api("post", "/api/data/open", { body: { what } }),
  });
  const problem = error ?? open.error;
  return (
    <section className="section stack">
      <h2>{copy.settings.files}</h2>
      <div>
        <p>{copy.settings.filesFolder}</p>
        <p>{folder}</p>
      </div>
      {data && (
        <p>
          {data.last_backup_at ? words.lastBackup(moment(data.last_backup_at)) : words.noBackup}
        </p>
      )}
      <div className="row">
        <Button
          onClick={() => {
            open.mutate("files");
          }}
        >
          {words.openFiles}
        </Button>
        <Button
          onClick={() => {
            open.mutate("backups");
          }}
        >
          {words.openBackups}
        </Button>
      </div>
      {problem && <ErrorBanner error={problem} />}
    </section>
  );
}

export function ProblemReport() {
  const make = useMutation({ mutationFn: () => api("post", "/api/support/report") });
  return (
    <div className="stack">
      <p>{words.report.text}</p>
      <div className="row">
        <Button
          busy={make.isPending}
          onClick={() => {
            make.mutate();
          }}
        >
          {words.report.make}
        </Button>
      </div>
      {make.data && (
        <>
          <Banner announce>{words.report.made(make.data.name)}</Banner>
          <details>
            <summary>{words.report.show}</summary>
            <pre className="report" tabIndex={0} aria-label={words.report.show}>
              {make.data.text}
            </pre>
          </details>
        </>
      )}
      {make.error && <ErrorBanner error={make.error} />}
    </div>
  );
}

function DeleteChats({ info }: { info: Info }) {
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
  const remove = useMutation({
    mutationFn: () => api("delete", "/api/chats"),
    onSuccess: () => client.invalidateQueries(),
    onSettled: () => {
      setAsking(false);
    },
  });
  return (
    <div className="stack">
      <p>
        {info.questions > 0
          ? words.chats.count(info.questions, info.chats)
          : remove.isSuccess
            ? words.chats.done
            : words.chats.none}
      </p>
      <div className="row">
        <Button
          unavailable={info.questions === 0}
          onClick={() => {
            setAsking(true);
          }}
        >
          {words.chats.button}
        </Button>
      </div>
      {remove.error && <ErrorBanner error={remove.error} />}
      <ConfirmDialog
        danger
        open={asking}
        title={words.chats.title}
        text={words.chats.text}
        confirm={words.chats.button}
        busy={remove.isPending}
        onConfirm={() => {
          remove.mutate();
        }}
        onClose={() => {
          setAsking(false);
        }}
      />
    </div>
  );
}

function DeleteAll({ info, hasKey }: { info: Info; hasKey: boolean }) {
  const [asking, setAsking] = useState(false);
  const [isSure, setIsSure] = useState(false);
  const session = useSession().data;
  const isHere = helperOf(session) === null;
  const remove = useMutation({
    mutationFn: () => api("post", "/api/data/delete-all", { body: { delete_everything: true } }),
    onSettled: () => {
      setAsking(false);
    },
  });
  if (remove.isSuccess) {
    return <Banner announce>{words.all.closing}</Banner>;
  }
  return (
    <div className="stack">
      <div className="row">
        <Button
          kind="danger"
          onClick={() => {
            setIsSure(false);
            setAsking(true);
          }}
        >
          {words.all.button}
        </Button>
      </div>
      {remove.error && <ErrorBanner error={remove.error} />}
      <ConfirmDialog
        danger
        open={asking}
        title={words.all.title}
        text={words.all.text}
        confirm={words.all.button}
        busy={remove.isPending}
        unavailable={!isSure}
        onConfirm={() => {
          remove.mutate();
        }}
        onClose={() => {
          setAsking(false);
        }}
      >
        <ul className="plain-list">
          <li>{words.all.records(info.jobs)}</li>
          <li>{words.all.files(info.files, info.files_folder)}</li>
          {hasKey && <li>{words.all.key}</li>}
          <li>
            {isHere
              ? words.all.worker
              : info.shared_folder_found
                ? words.all.shared(info.shared_files)
                : words.all.sharedMissing}
          </li>
        </ul>
        <p>{words.all.ai}</p>
        {!isHere && <p>{words.all.helper}</p>}
        {session?.claude && <p>{words.all.claude}</p>}
        <p>
          <strong>{words.all.undo}</strong>
        </p>
        <label className="choice">
          <input
            type="checkbox"
            checked={isSure}
            onChange={(event) => {
              setIsSure(event.target.checked);
            }}
          />
          {words.all.confirm}
        </label>
      </ConfirmDialog>
    </div>
  );
}

export function DeleteData({ hasKey }: { hasKey: boolean }) {
  const { data } = useDataInfo();
  return (
    <section className="section stack">
      <h2>{words.title}</h2>
      {data && (
        <>
          <DeleteChats info={data} />
          <DeleteAll info={data} hasKey={hasKey} />
        </>
      )}
    </section>
  );
}
