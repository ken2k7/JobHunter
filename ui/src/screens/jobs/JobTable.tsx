import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table";
import { ArrowDown, ArrowUp } from "lucide-react";
import type { KeyboardEvent, MouseEvent, ReactNode } from "react";
import { useMatch } from "react-router";

import { shortDay } from "../../app/dates";
import { useJobActions } from "../../app/jobActions";
import { jobName, type JobRow, type Sort } from "../../app/jobs";
import { Button } from "../../components/Button";
import { JobMenu, MenuButton } from "../../components/JobMenu";
import { StatusSelect } from "../../components/StatusSelect";
import { copy } from "../../copy";

const features = tableFeatures({});
const helper = createColumnHelper<typeof features, JobRow>();
const columns = helper.columns([
  helper.accessor("company", {
    header: copy.jobs.company,
    cell: (c) => <Job job={c.row.original} />,
  }),
  helper.accessor("fit_label", {
    id: "match",
    header: copy.jobs.match,
    cell: (c) => copy.jobs.matches[c.getValue()],
  }),
  helper.accessor("status_id", {
    id: "status",
    header: copy.jobs.status,
    cell: (c) => <StatusCell job={c.row.original} />,
  }),
  helper.display({
    id: "actions",
    header: copy.jobs.actions,
    cell: (c) => <Actions job={c.row.original} />,
  }),
]);

function Job({ job }: { job: JobRow }) {
  return (
    <>
      <strong className="job-title">{job.title}</strong>
      <span className="muted">{[job.company, job.location].filter(Boolean).join(", ")}</span>
    </>
  );
}

function StatusCell({ job }: { job: JobRow }) {
  return (
    <>
      <StatusSelect job={job} />
      {job.applied_on && (
        <span className="muted small">{copy.jobs.appliedOn(shortDay(job.applied_on))}</span>
      )}
      {job.follow_up_on && (
        <span className="muted small">{copy.jobs.followUpOn(shortDay(job.follow_up_on))}</span>
      )}
    </>
  );
}

function Actions({ job }: { job: JobRow }) {
  const { showDetails } = useJobActions(job);
  return (
    <div className="job-actions">
      <Button
        id={openButtonId(job.id)}
        aria-label={copy.jobs.openName(jobName(job))}
        onClick={showDetails}
      >
        {copy.jobs.open}
      </Button>
      <MenuButton job={job} />
    </div>
  );
}

/** Where the focus goes back to after the details of a job are closed. */
export const openButtonId = (id: number) => `open-job-${String(id)}`;

const CONTROLS = "button, select";

/** Up and down move between rows, and stay in the same column of buttons. */
function moveBetweenRows(event: KeyboardEvent<HTMLTableSectionElement>): void {
  const button = event.target as HTMLElement;
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step || !button.matches("button")) {
    return; // A list for the status uses these keys itself.
  }
  const rows = [...event.currentTarget.rows];
  const row = button.closest("tr");
  const place = row ? [...row.querySelectorAll(CONTROLS)].indexOf(button) : -1;
  const next =
    row && rows[rows.indexOf(row) + step]?.querySelectorAll<HTMLElement>(CONTROLS)[place];
  if (next) {
    event.preventDefault();
    next.focus();
  }
}

function Row({ job, children }: { job: JobRow; children: ReactNode }) {
  const actions = useJobActions(job);
  const isOpen = useMatch(`/jobs/${String(job.id)}`) !== null;
  const click = (event: MouseEvent<HTMLTableRowElement>) => {
    const isControl = (event.target as Element).closest(CONTROLS) !== null;
    const isSelecting = window.getSelection()?.type === "Range";
    if (!isControl && !isSelecting && !isOpen) {
      actions.showDetails();
    }
  };
  return (
    <JobMenu job={job} actions={actions}>
      <tr role="row" className="job-row" data-open={isOpen} onClick={click}>
        {children}
      </tr>
    </JobMenu>
  );
}

function SortButton(props: {
  column: string;
  label: string;
  sort: Sort;
  onSort: (to: Sort) => void;
}) {
  const { column, sort } = props;
  const isUp = sort === column;
  const isDown = sort === `-${column}`;
  // First this way, then the other way, then back to the usual order.
  const next = isUp ? `-${column}` : isDown ? "best" : column;
  return (
    <button
      type="button"
      className="sort-button"
      title={copy.jobs.sortBy(props.label)}
      onClick={() => {
        props.onSort(next as Sort);
      }}
    >
      {props.label}
      {isUp && <ArrowDown size="1em" aria-hidden="true" />}
      {isDown && <ArrowUp size="1em" aria-hidden="true" />}
    </button>
  );
}

export function JobTable(props: { jobs: JobRow[]; sort: Sort; onSort: (sort: Sort) => void }) {
  const table = useTable({
    features,
    columns,
    data: props.jobs,
    getRowId: (job) => String(job.id),
  });
  const order = (column: string) =>
    props.sort === column ? "ascending" : props.sort === `-${column}` ? "descending" : undefined;
  // Narrow windows show each row as a block. The roles keep it a table for screen readers.
  return (
    <div className="job-list">
      <table className="job-table" role="table" aria-label={copy.jobs.list}>
        <thead role="rowgroup">
          {table.getHeaderGroups().map((group) => (
            <tr key={group.id} role="row">
              {group.headers.map((header) => (
                <th
                  key={header.id}
                  role="columnheader"
                  scope="col"
                  className={`job-col-${header.id}`}
                  aria-sort={order(header.id)}
                >
                  {header.id === "actions" ? (
                    <table.FlexRender header={header} />
                  ) : (
                    <SortButton
                      column={header.id}
                      label={String(header.column.columnDef.header)}
                      sort={props.sort}
                      onSort={props.onSort}
                    />
                  )}
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody role="rowgroup" onKeyDown={moveBetweenRows}>
          {table.getRowModel().rows.map((row) => (
            <Row key={row.id} job={row.original}>
              {row.getAllCells().map((cell) => (
                <td key={cell.id} role="cell" className={`job-col-${cell.column.id}`}>
                  <table.FlexRender cell={cell} />
                </td>
              ))}
            </Row>
          ))}
        </tbody>
      </table>
    </div>
  );
}
