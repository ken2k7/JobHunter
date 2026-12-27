/** The folders and files as they are on the disk (SPEC.md Section 17.6). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSpreadsheet, FileText, Folder, FolderOpen } from "lucide-react";
import type { ReactNode } from "react";
import { Link, useParams } from "react-router";

import { api, type Schema } from "../api/client";
import { keys } from "../app/data";
import { resultText } from "../app/search";
import { Button } from "../components/Button";
import { ExcelNotes } from "../components/ExcelNotes";
import { ErrorBanner } from "../components/Messages";
import { Page } from "../components/Page";
import { ToastProvider, useToast } from "../components/Toast";
import { copy } from "../copy";

const words = copy.batches;

type Batch = Schema["BatchFolder"];
type JobFolder = Schema["JobFolder"];
type SavedFile = Schema["SavedFile"];

type Chosen = { batch: Batch | undefined; job: JobFolder | undefined };

/** Only the chosen batch shows the folders inside it. */
function Folders({ batches, chosen }: { batches: Batch[]; chosen: Chosen }) {
  const link = (to: string, name: string, isChosen: boolean, isOpen: boolean) => {
    const Icon = isOpen ? FolderOpen : Folder;
    return (
      <Link className="folder" to={to} aria-current={isChosen ? "page" : undefined}>
        <Icon size="1.2em" aria-hidden="true" />
        <span>{name}</span>
      </Link>
    );
  };
  return (
    <nav className="folders" aria-label={words.folders}>
      <ul>
        {batches.map((batch) => {
          const isOpen = batch === chosen.batch;
          const address = `/batches/${String(batch.batch_id)}`;
          return (
            <li key={batch.batch_id}>
              {link(address, batch.name, isOpen && !chosen.job, isOpen)}
              {isOpen && batch.jobs.length > 0 && (
                <ul>
                  {batch.jobs.map((job) => (
                    <li key={job.job_id}>
                      {link(
                        `${address}/${String(job.job_id)}`,
                        job.name ?? `${job.company} - ${job.title}`,
                        job === chosen.job,
                        job === chosen.job,
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

function FileRow({ file }: { file: SavedFile }) {
  const client = useQueryClient();
  const toast = useToast();
  const id = { path: { file_id: file.id } };
  const showTree = (tree: Schema["FileTree"]) => {
    client.setQueryData(keys.files, tree);
  };
  const open = useMutation({
    mutationFn: (what: "file" | "folder") =>
      api("post", "/api/files/{file_id}/open", { ...id, body: { what } }),
    onSuccess: showTree,
    onError: (error) => {
      toast.error(error);
      // It may be gone since the list was read.
      void client.invalidateQueries({ queryKey: keys.files });
    },
  });
  const create = useMutation({
    mutationFn: () => api("post", "/api/files/{file_id}/create", id),
    onSuccess: (tree) => {
      showTree(tree);
      toast.say(words.created);
    },
    onError: toast.error,
  });
  const button = (label: string, press: () => void, busy = false) => (
    <Button aria-label={words.named(label, file.name)} busy={busy} onClick={press}>
      {label}
    </Button>
  );
  return (
    <li className="file">
      <span className="file-name">
        <FileText size="1.2em" aria-hidden="true" />
        <span>{file.name}</span>
      </span>
      {!file.exists && <span className="file-missing">{words.missing}</span>}
      <span className="row">
        {file.exists ? (
          <>
            {button(words.open, () => {
              open.mutate("file");
            })}
            {button(words.showInFolder, () => {
              open.mutate("folder");
            })}
          </>
        ) : (
          button(
            words.create,
            () => {
              create.mutate();
            },
            create.isPending,
          )
        )}
      </span>
    </li>
  );
}

function FileList({ files }: { files: SavedFile[] }) {
  return files.length ? (
    <ul className="files">
      {files.map((file) => (
        <FileRow key={file.id} file={file} />
      ))}
    </ul>
  ) : (
    <p className="muted">{words.noFiles}</p>
  );
}

function List({ title, items }: { title: string; items: string[] }) {
  return items.length ? (
    <section>
      <h3>{title}</h3>
      <ul className="points">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  ) : null;
}

function BatchSummary({ folder }: { folder: Batch }) {
  const id = folder.batch_id;
  const details = useQuery({
    queryKey: [...keys.batches, id],
    queryFn: () => api("get", "/api/batches/{batch_id}", { path: { batch_id: id } }),
  });
  if (!details.data) {
    return (
      details.error && (
        <ErrorBanner
          error={details.error}
          onRetry={() => {
            void details.refetch();
          }}
        />
      )
    );
  }
  const { batch, summary, jobs, searches, failed_sources, warnings } = details.data;
  const state = { running: words.running, cancelled: words.cancelled };
  const outcome =
    batch.outcome === "running" || batch.outcome === "cancelled"
      ? state[batch.outcome]
      : resultText(batch);
  return (
    <div className="stack">
      {/* The worker's own sentence says more, but there is none when a search did not finish. */}
      <p>{summary || outcome}</p>
      {batch.instructions && <p className="own-words">{copy.search.asked(batch.instructions)}</p>}
      {folder.files.length > 0 && <FileList files={folder.files} />}
      <List
        title={words.notRead}
        items={failed_sources.map((source) => `${source.source}: ${source.reason}`)}
      />
      <List title={words.warnings} items={warnings} />
      {jobs.length > 0 && (
        <section>
          <h3>{words.jobs}</h3>
          <ul className="batch-jobs">
            {jobs.map((job) => (
              <li key={job.id}>
                <Link to={`/jobs/${String(job.id)}`}>
                  {job.title}, {job.company}
                </Link>
                <span>
                  <strong>{copy.jobs.matches[job.fit_label]}.</strong> {job.reason}
                </span>
                {!job.is_verified && <span className="file-missing">{copy.jobs.checkOpen}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {searches.length > 0 && (
        <details>
          <summary>{words.searches(searches.length)}</summary>
          <ul className="points">
            {searches.map((search) => (
              <li key={search}>{search}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function JobFiles({ job }: { job: JobFolder }) {
  return (
    <div className="stack">
      <p>
        {job.title}, {job.company}
      </p>
      <FileList files={job.files} />
      <Link to={`/jobs/${String(job.job_id)}`}>{words.openJob}</Link>
    </div>
  );
}

function FolderPage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="folder-page" aria-label={title}>
      <h2>{title}</h2>
      {children}
    </section>
  );
}

function TrackerButton() {
  const toast = useToast();
  const open = useMutation({
    mutationFn: () => api("post", "/api/excel/open"),
    onError: toast.error,
  });
  return (
    <Button
      busy={open.isPending}
      icon={<FileSpreadsheet size="1.2em" aria-hidden="true" />}
      onClick={() => {
        open.mutate();
      }}
    >
      {copy.excel.openTracker}
    </Button>
  );
}

export function Batches() {
  const { batchId, jobId } = useParams();
  const tree = useQuery({
    queryKey: keys.files,
    queryFn: () => api("get", "/api/files/tree"),
    // Dad can move files in Windows at any time, so look again when he comes back.
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
  });
  const batches = tree.data?.batches ?? [];
  const chosen = batchId ? batches.find((b) => String(b.batch_id) === batchId) : batches[0];
  const job = chosen?.jobs.find((folder) => String(folder.job_id) === jobId);
  return (
    <ToastProvider>
      <Page title={words.title} actions={batches.length > 0 && <TrackerButton />}>
        <ExcelNotes />
        {tree.error && !tree.data && (
          <ErrorBanner
            error={tree.error}
            onRetry={() => {
              void tree.refetch();
            }}
          />
        )}
        {tree.data && !batches.length && <p className="empty">{words.empty}</p>}
        {batches.length > 0 && (
          <div className="folder-view">
            <Folders batches={batches} chosen={{ batch: chosen, job }} />
            {!chosen && <p className="muted">{words.choose}</p>}
            {chosen && (
              <FolderPage title={job ? (job.name ?? job.title) : chosen.name}>
                {job ? <JobFiles job={job} /> : <BatchSummary folder={chosen} />}
              </FolderPage>
            )}
          </div>
        )}
      </Page>
    </ToastProvider>
  );
}
