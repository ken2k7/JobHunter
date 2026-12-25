import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Plus, Search, TriangleAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, type Schema } from "../../api/client";
import { keys, useEmployers, usePreferences, useProfile } from "../../app/data";
import { problemsOf } from "../../app/problems";
import { Button } from "../../components/Button";
import { Checkbox } from "../../components/Choices";
import { ConfirmDialog } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Banner, ErrorBanner } from "../../components/Messages";
import { RequestPanel } from "../../components/RequestPanel";
import { copy } from "../../copy";

const words = copy.companies;
type Employer = Schema["Employer"];
type Info = Schema["EmployersInfo"];

/** Every change answers with the whole list, so the screen always shows what is saved. */
function useChange<Input>(send: (input: Input) => Promise<Info>, onDone?: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSuccess: (info) => {
      client.setQueryData(keys.employers, info);
      onDone?.();
    },
  });
}

function CompanyForm(props: {
  start: { name: string; careers_url: string };
  save: (values: { name: string; careers_url: string }) => Promise<Info>;
  onClose: () => void;
}) {
  const [values, setValues] = useState(props.start);
  const save = useChange(props.save, props.onClose);
  const problems = problemsOf(save.error);
  const isMarked = Object.keys(problems).length > 0;
  return (
    <form
      className="panel stack"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate(values);
      }}
    >
      <Field label={words.name} error={problems.name}>
        {(control) => (
          <input
            {...control}
            // The form opens because Dad pressed a button to fill it in.
            autoFocus
            maxLength={200}
            autoComplete="off"
            value={values.name}
            onChange={(event) => {
              setValues({ ...values, name: event.target.value });
            }}
          />
        )}
      </Field>
      <Field label={words.careers} hint={words.careersHint} error={problems.careers_url}>
        {(control) => (
          <input
            {...control}
            inputMode="url"
            autoComplete="off"
            value={values.careers_url}
            onChange={(event) => {
              setValues({ ...values, careers_url: event.target.value });
            }}
          />
        )}
      </Field>
      {save.error && !isMarked && <ErrorBanner error={save.error} />}
      <div className="row">
        <Button kind="primary" type="submit" busy={save.isPending}>
          {words.save}
        </Button>
        <Button onClick={props.onClose}>{copy.cancel}</Button>
      </div>
    </form>
  );
}

function Company({ employer }: { employer: Employer }) {
  const [editing, setEditing] = useState(false);
  const [wasEdited, setWasEdited] = useState(false);
  const [asking, setAsking] = useState(false);
  const path = { employer_id: employer.id };
  const toggle = useChange((enabled: boolean) =>
    api("patch", "/api/employers/{employer_id}", { path, body: { enabled } }),
  );
  const remove = useChange(() => api("delete", "/api/employers/{employer_id}", { path }));
  const { name } = employer;
  const page = employer.careers_url ?? employer.website;
  if (editing) {
    return (
      <li>
        <CompanyForm
          start={{ name, careers_url: employer.careers_url ?? "" }}
          save={(body) => api("patch", "/api/employers/{employer_id}", { path, body })}
          onClose={() => {
            setEditing(false);
            setWasEdited(true);
          }}
        />
      </li>
    );
  }
  return (
    <li className="company">
      <div>
        <h3>{name}</h3>
        <p className="muted small">{[employer.country, employer.why].filter(Boolean).join(". ")}</p>
        {employer.last_result === "needs_manual_check" && (
          <p className="company-manual">
            <TriangleAlert size="1.2em" aria-hidden="true" />
            {words.manual}
          </p>
        )}
      </div>
      <div className="company-actions">
        <Checkbox
          label={words.check}
          name={words.checkName(name)}
          checked={employer.enabled ?? true}
          onChange={(enabled) => {
            toggle.mutate(enabled);
          }}
        />
        {page && (
          <a
            className="button button-quiet"
            href={page}
            target="_blank"
            rel="noreferrer"
            aria-label={employer.careers_url ? words.openName(name) : words.openSiteName(name)}
          >
            <ExternalLink size="1.2em" aria-hidden="true" />
            {employer.careers_url ? words.open : words.openSite}
          </a>
        )}
        <Button
          kind="quiet"
          aria-label={words.editName(name)}
          autoFocus={wasEdited} // Back to where Dad was before the form opened.
          onClick={() => {
            setEditing(true);
          }}
        >
          {words.edit}
        </Button>
        <Button
          kind="quiet"
          aria-label={copy.profile.remove(name)}
          onClick={() => {
            setAsking(true);
          }}
        >
          {words.remove}
        </Button>
      </div>
      {(toggle.error ?? remove.error) && <ErrorBanner error={toggle.error ?? remove.error} />}
      <ConfirmDialog
        open={asking}
        title={words.removeTitle(name)}
        text={words.removeText}
        confirm={words.remove}
        danger
        busy={remove.isPending}
        onClose={() => {
          setAsking(false);
        }}
        onConfirm={() => {
          remove.mutate(undefined);
        }}
      />
    </li>
  );
}

function FindCompanies({ info }: { info: Info }) {
  const profile = useProfile();
  const preferences = usePreferences();
  const find = useChange(() => api("post", "/api/employers/find"));
  const canFind = Boolean(profile.data?.approved && preferences.data?.preferences);
  if (info.request?.active) {
    return <RequestPanel request={info.request} title={words.findingTitle} />;
  }
  return (
    <div className="stack">
      {info.request?.state === "failed" && <Banner kind="error">{words.failed}</Banner>}
      <p>{words.findHint}</p>
      <Button
        kind={info.employers.length > 0 ? "secondary" : "primary"}
        icon={<Search size="1.25em" aria-hidden="true" />}
        busy={find.isPending}
        unavailable={!canFind}
        aria-describedby={canFind ? undefined : "find-needs"}
        onClick={() => {
          find.mutate(undefined);
        }}
      >
        {info.employers.length > 0 ? words.findMore : words.find}
      </Button>
      {!canFind && profile.data && preferences.data && (
        <p className="muted" id="find-needs">
          {words.needsProfile}
        </p>
      )}
      {find.error && <ErrorBanner error={find.error} />}
    </div>
  );
}

export function Companies() {
  const employers = useEmployers();
  const [adding, setAdding] = useState(false);
  const [wasAdding, setWasAdding] = useState(false);
  const status = useRef<HTMLParagraphElement>(null);
  const count = employers.data?.employers.length ?? 0;
  const before = useRef(count);
  useEffect(() => {
    if (count < before.current) {
      status.current?.focus(); // The pressed button went away with its company.
    }
    before.current = count;
  }, [count]);
  if (!employers.data) {
    return employers.error ? (
      <ErrorBanner error={employers.error} onRetry={() => void employers.refetch()} />
    ) : null;
  }
  const list = employers.data.employers;
  return (
    <div className="stack form-gaps">
      <p>{words.explain}</p>
      <FindCompanies info={employers.data} />
      <section className="section stack" aria-labelledby="company-list">
        <h2 id="company-list">{words.list}</h2>
        {adding ? (
          <CompanyForm
            start={{ name: "", careers_url: "" }}
            save={(body) => api("post", "/api/employers", { body })}
            onClose={() => {
              setAdding(false);
              setWasAdding(true);
            }}
          />
        ) : (
          <Button
            autoFocus={wasAdding}
            icon={<Plus size="1.25em" aria-hidden="true" />}
            onClick={() => {
              setAdding(true);
            }}
          >
            {words.add}
          </Button>
        )}
        <p role="status" ref={status} tabIndex={-1}>
          {list.length > 0
            ? words.count(list.filter((employer) => employer.enabled).length, list.length)
            : words.empty}
        </p>
        <ul className="companies">
          {list.map((employer) => (
            <Company key={employer.id} employer={employer} />
          ))}
        </ul>
      </section>
    </div>
  );
}
