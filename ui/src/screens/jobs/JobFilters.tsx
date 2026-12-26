import { Search } from "lucide-react";
import { useEffect, useId, useState, type ReactNode } from "react";

import { useBatches, useStatuses } from "../../app/data";
import { shortDay } from "../../app/dates";
import type { useJobFilters } from "../../app/jobs";
import { Button } from "../../components/Button";
import { copy } from "../../copy";

type Filters = ReturnType<typeof useJobFilters>;
const TYPING_PAUSE = 250;

/** "14 to apply": small buttons that show only these jobs. */
export function StatusCounts(props: { counts: Record<string, number>; filters: Filters }) {
  const statuses = useStatuses().data?.statuses ?? [];
  const { values, set } = props.filters;
  const used = statuses.filter((status) => props.counts[status.id]);
  return used.length ? (
    <ul className="status-counts" aria-label={copy.jobs.counts}>
      {used.map((status) => {
        const isOn = values.status === status.id;
        return (
          <li key={status.id}>
            <button
              type="button"
              className={`status-count status-${status.color}`}
              aria-pressed={isOn}
              onClick={() => {
                set({ status: isOn ? "" : status.id });
              }}
            >
              <strong>{props.counts[status.id]}</strong>{" "}
              {status.is_builtin ? status.label.toLowerCase() : status.label}
            </button>
          </li>
        );
      })}
    </ul>
  ) : null;
}

function Choice(props: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <div className="filter">
      <label htmlFor={id}>{props.label}</label>
      <select
        className="control"
        id={id}
        value={props.value}
        onChange={(event) => {
          props.onChange(event.target.value);
        }}
      >
        <option value="">{copy.jobs.all}</option>
        {props.children}
      </select>
    </div>
  );
}

function SearchField({ filters }: { filters: Filters }) {
  const id = useId();
  const saved = filters.values.search;
  const [text, setText] = useState(saved);
  const [seen, setSeen] = useState(saved);
  if (seen !== saved) {
    setSeen(saved);
    // "Clear filters" or the Back button changed it, and not the typing.
    if (saved !== text.trim()) {
      setText(saved);
    }
  }
  const { set } = filters;
  useEffect(() => {
    if (text.trim() === saved) {
      return undefined;
    }
    const timer = setTimeout(() => {
      set({ search: text.trim() });
    }, TYPING_PAUSE);
    return () => {
      clearTimeout(timer);
    };
  }, [text, saved, set]);
  return (
    <div className="filter filter-search">
      <label htmlFor={id}>{copy.jobs.search}</label>
      <div className="search-box">
        <Search size="1.2em" aria-hidden="true" />
        <input
          className="control"
          id={id}
          type="search"
          autoComplete="off"
          maxLength={200}
          value={text}
          onChange={(event) => {
            setText(event.target.value);
          }}
        />
      </div>
    </div>
  );
}

export function JobFilters(props: { filters: Filters; matching: number; all: number }) {
  const { filters } = props;
  const statuses = useStatuses().data?.statuses ?? [];
  const batches = (useBatches().data?.batches ?? []).filter((batch) => batch.job_count);
  const many = (day: string) => batches.filter((batch) => batch.local_date === day).length > 1;
  return (
    <div className="stack filter-area">
      <div className="filters">
        <SearchField filters={filters} />
        <Choice
          label={copy.jobs.status}
          value={filters.values.status}
          onChange={(status) => {
            filters.set({ status });
          }}
        >
          {statuses
            .filter((status) => !status.is_archived || status.job_count)
            .map((status) => (
              <option key={status.id} value={status.id}>
                {status.label}
              </option>
            ))}
        </Choice>
        <Choice
          label={copy.jobs.match}
          value={filters.values.match}
          onChange={(match) => {
            filters.set({ match });
          }}
        >
          {(["strong", "good", "stretch"] as const).map((match) => (
            <option key={match} value={match}>
              {copy.jobs.matches[match]}
            </option>
          ))}
        </Choice>
        <Choice
          label={copy.jobs.batch}
          value={String(filters.values.batch ?? "")}
          onChange={(batch) => {
            filters.set({ batch });
          }}
        >
          {batches.map((batch) => (
            <option key={batch.id} value={batch.id}>
              {copy.batches.name(
                shortDay(batch.local_date),
                many(batch.local_date) ? batch.day_number : null,
              )}
            </option>
          ))}
        </Choice>
      </div>
      <div className="row filter-result">
        <p role="status">{copy.jobs.showing(props.matching, props.all)}</p>
        {filters.isFiltered && (
          <Button kind="quiet" onClick={filters.clear}>
            {copy.jobs.clear}
          </Button>
        )}
      </div>
    </div>
  );
}
