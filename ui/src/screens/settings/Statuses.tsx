/** Dad's own words for the state of a job (Section 10.3). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Plus } from "lucide-react";
import { useState } from "react";

import { api, type Schema } from "../../api/client";
import { keys, useStatuses } from "../../app/data";
import type { Status } from "../../app/jobs";
import { problemsOf } from "../../app/problems";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ErrorBanner } from "../../components/Messages";
import { copy } from "../../copy";

const COLORS = ["blue", "amber", "teal", "purple", "green", "red", "grey"] as const;
type Color = (typeof COLORS)[number];

function useSaveStatuses<Values>(send: (values: Values) => Promise<Schema["StatusList"]>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSuccess: (statuses) => {
      client.setQueryData(keys.statuses, statuses);
    },
  });
}

function StatusForm(props: {
  start?: Status;
  busy: boolean;
  error: unknown;
  onSave: (values: { label: string; color: Color }) => void;
  onCancel: () => void;
}) {
  const [label, setLabel] = useState(props.start?.label ?? "");
  const [color, setColor] = useState<Color>(props.start?.color ?? "blue");
  const problem = problemsOf(props.error).label;
  return (
    <form
      className="panel stack"
      onSubmit={(event) => {
        event.preventDefault();
        props.onSave({ label, color });
      }}
    >
      <Field label={copy.statuses.name} error={problem}>
        {(control) => (
          <input
            {...control}
            value={label}
            maxLength={30}
            autoComplete="off"
            autoFocus
            onChange={(event) => {
              setLabel(event.target.value);
            }}
          />
        )}
      </Field>
      <fieldset className="choices">
        <legend>{copy.statuses.color}</legend>
        <div className="colors">
          {COLORS.map((name) => (
            <label key={name} className={`color-choice status-${name}`}>
              <input
                type="radio"
                name="status-color"
                checked={color === name}
                onChange={() => {
                  setColor(name);
                }}
              />
              {copy.statuses.colors[name]}
            </label>
          ))}
        </div>
      </fieldset>
      {Boolean(props.error) && !problem && <ErrorBanner error={props.error} />}
      <div className="row">
        <Button type="submit" kind="primary" busy={props.busy}>
          {copy.statuses.save}
        </Button>
        <Button onClick={props.onCancel}>{copy.cancel}</Button>
      </div>
    </form>
  );
}

function StatusItem(props: { status: Status; place: number; last: number }) {
  const { status, place } = props;
  const [editing, setEditing] = useState(false);
  const change = useSaveStatuses((body: Schema["StatusChange"]) =>
    api("patch", "/api/statuses/{status_id}", { path: { status_id: status.id }, body }),
  );
  if (editing) {
    return (
      <li>
        <StatusForm
          start={status}
          busy={change.isPending}
          error={change.error}
          onSave={(values) => {
            change.mutate(values, {
              onSuccess: () => {
                setEditing(false);
              },
            });
          }}
          onCancel={() => {
            change.reset();
            setEditing(false);
          }}
        />
      </li>
    );
  }
  return (
    <li className="status-item">
      <span className={`status-name status-${status.color}`}>{status.label}</span>
      {status.is_archived && <span className="muted small">{copy.statuses.archived}</span>}
      {!status.is_builtin && (
        <div className="row">
          {!status.is_archived && (
            <>
              <Button
                className="icon-button"
                icon={<ArrowUp size="1.2em" aria-hidden="true" />}
                aria-label={copy.statuses.up(status.label)}
                busy={change.isPending}
                unavailable={place === 0}
                onClick={() => {
                  change.mutate({ position: place - 1 });
                }}
              />
              <Button
                className="icon-button"
                icon={<ArrowDown size="1.2em" aria-hidden="true" />}
                aria-label={copy.statuses.down(status.label)}
                busy={change.isPending}
                unavailable={place === props.last}
                onClick={() => {
                  change.mutate({ position: place + 1 });
                }}
              />
              <Button
                aria-label={copy.statuses.editName(status.label)}
                onClick={() => {
                  setEditing(true);
                }}
              >
                {copy.statuses.edit}
              </Button>
            </>
          )}
          <Button
            aria-label={(status.is_archived
              ? copy.statuses.restoreName
              : copy.statuses.archiveName)(status.label)}
            busy={change.isPending}
            onClick={() => {
              change.mutate({ is_archived: !status.is_archived });
            }}
          >
            {status.is_archived ? copy.statuses.restore : copy.statuses.archive}
          </Button>
        </div>
      )}
      {change.error && <ErrorBanner error={change.error} />}
    </li>
  );
}

export function Statuses() {
  const statuses = useStatuses();
  const [adding, setAdding] = useState(false);
  const add = useSaveStatuses((body: Schema["NewStatus"]) =>
    api("post", "/api/statuses", { body }),
  );
  const all = statuses.data?.statuses ?? [];
  return (
    <section className="section stack">
      <h2>{copy.statuses.title}</h2>
      <p>{copy.statuses.explain}</p>
      {statuses.error && <ErrorBanner error={statuses.error} />}
      <ul className="statuses">
        {all.map((status, place) => (
          <StatusItem key={status.id} status={status} place={place} last={all.length - 1} />
        ))}
      </ul>
      {adding ? (
        <StatusForm
          busy={add.isPending}
          error={add.error}
          onSave={(values) => {
            add.mutate(values, {
              onSuccess: () => {
                setAdding(false);
              },
            });
          }}
          onCancel={() => {
            add.reset();
            setAdding(false);
          }}
        />
      ) : (
        <Button
          icon={<Plus size="1.25em" aria-hidden="true" />}
          onClick={() => {
            setAdding(true);
          }}
        >
          {copy.statuses.add}
        </Button>
      )}
    </section>
  );
}
