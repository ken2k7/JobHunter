import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Schema } from "../../api/client";
import { useAutosave } from "../../app/autosave";
import { keys, usePreferences } from "../../app/data";
import { problemIn, problemsOf } from "../../app/problems";
import { Button } from "../../components/Button";
import { Checkbox, OneChoice } from "../../components/Choices";
import { Field } from "../../components/Field";
import { Banner, ErrorBanner, SaveNote } from "../../components/Messages";
import { WordList } from "../../components/WordList";
import { copy } from "../../copy";

const words = copy.lookingFor;
type Preferences = Schema["Preferences"];
type Place = { country: string; cities: string };
/** The form is not finished at first, so its countries and cities are kept as typed. */
type Form = Required<Omit<Preferences, "locations">> & { places: Place[] };

const EMPTY: Form = {
  target_roles: [],
  places: [{ country: "", cities: "" }],
  open_to_relocation: false,
  work_types: ["full_time"],
  remote: "any",
  minimum_salary: { amount: null, currency: "QAR", period: "month" },
  work_authorization: "",
  avoid_companies: [],
  avoid_keywords: [],
  must_have: [],
  posted_within_days: 30,
  batch_size: 10,
};
const CURRENCIES = ["QAR", "AED", "SAR", "KWD", "BHD", "OMR", "USD", "EUR", "GBP", "INR"];
const WORK_TYPES = ["full_time", "part_time", "contract", "temporary", "internship"] as const;
const REMOTE = ["any", "on_site", "hybrid", "remote"] as const;
const PERIODS = ["hour", "day", "week", "month", "year"] as const;
const DAYS = [7, 14, 30, 60, 90];
const SIZES = ([5, 10, 15] as const).map((value) => ({ value, label: words.jobs(value) }));

function toForm(saved: Preferences | null): Form {
  if (!saved) {
    return EMPTY;
  }
  const { locations, ...rest } = saved;
  const places = locations.map(({ country, cities }) => ({
    country,
    cities: (cities ?? []).join(", "),
  }));
  return { ...EMPTY, ...rest, places };
}

function toPreferences({ places, ...rest }: Form): Preferences {
  return {
    ...rest,
    locations: places
      .filter((place) => place.country.trim())
      .map((place) => ({
        country: place.country.trim(),
        cities: place.cities
          .split(",")
          .map((city) => city.trim())
          .filter(Boolean),
      })),
  };
}

function isComplete(preferences: Preferences): boolean {
  return preferences.target_roles.length > 0 && preferences.locations.length > 0;
}

function Places(props: {
  places: Place[];
  error: string | undefined;
  onChange: (places: Place[]) => void;
}) {
  const { places, onChange } = props;
  const change = (index: number, changed: Place) => {
    onChange(places.map((place, at) => (at === index ? changed : place)));
  };
  return (
    <fieldset className="stack">
      <legend className="field-label">{words.places}</legend>
      {places.map((place, index) => (
        // Rows have no ID of their own, and only change by editing.
        <div className="line-item" key={index}>
          <div className="field-grid">
            <Field label={words.country}>
              {(control) => (
                <input
                  {...control}
                  maxLength={100}
                  value={place.country}
                  onChange={(event) => {
                    change(index, { ...place, country: event.target.value });
                  }}
                />
              )}
            </Field>
            <Field label={words.cities}>
              {(control) => (
                <input
                  {...control}
                  value={place.cities}
                  onChange={(event) => {
                    change(index, { ...place, cities: event.target.value });
                  }}
                />
              )}
            </Field>
          </div>
          {places.length > 1 && (
            <Button
              kind="quiet"
              aria-label={copy.profile.remove(words.place(place.country))}
              onClick={() => {
                onChange(places.filter((_, at) => at !== index));
              }}
            >
              {copy.profile.removeItem}
            </Button>
          )}
        </div>
      ))}
      <p className="field-hint">{words.citiesHint}</p>
      {props.error && <p className="field-error">{props.error}</p>}
      <Button
        onClick={() => {
          onChange([...places, { country: "", cities: "" }]);
        }}
      >
        {words.addCountry}
      </Button>
    </fieldset>
  );
}

function Salary(props: {
  salary: Form["minimum_salary"];
  error: string | undefined;
  onChange: (salary: Form["minimum_salary"]) => void;
}) {
  const { salary, onChange } = props;
  const currency = salary.currency ?? "QAR";
  return (
    <fieldset className="stack">
      <legend className="field-label">{words.salary}</legend>
      <p className="field-hint">{words.salaryHint}</p>
      <div className="salary">
        <Field label={words.amount} error={props.error}>
          {(control) => (
            <input
              {...control}
              type="number"
              min={0}
              step="any"
              defaultValue={salary.amount ?? ""}
              onChange={(event) => {
                const amount = event.target.valueAsNumber;
                onChange({ ...salary, amount: Number.isNaN(amount) ? null : amount });
              }}
            />
          )}
        </Field>
        <Field label={words.currency}>
          {(control) => (
            <select
              {...control}
              value={currency}
              onChange={(event) => {
                onChange({ ...salary, currency: event.target.value });
              }}
            >
              {[...new Set([currency, ...CURRENCIES])].map((code) => (
                <option key={code}>{code}</option>
              ))}
            </select>
          )}
        </Field>
        <Field label={words.period}>
          {(control) => (
            <select
              {...control}
              value={salary.period}
              onChange={(event) => {
                const period = PERIODS.find((name) => name === event.target.value) ?? "month";
                onChange({ ...salary, period });
              }}
            >
              {PERIODS.map((name) => (
                <option key={name} value={name}>
                  {words.periods[name]}
                </option>
              ))}
            </select>
          )}
        </Field>
      </div>
    </fieldset>
  );
}

function LookingForForm({ saved }: { saved: Preferences | null }) {
  const client = useQueryClient();
  const [form, setForm] = useState(() => toForm(saved));
  const autosave = useAutosave(async (body: Preferences) => {
    client.setQueryData(keys.preferences, await api("put", "/api/preferences", { body }));
  });
  const change = (part: Partial<Form>) => {
    const changed = { ...form, ...part };
    setForm(changed);
    const preferences = toPreferences(changed);
    if (isComplete(preferences)) {
      autosave.change(preferences);
    } else {
      autosave.cancel(); // An older choice must not be saved after this one.
    }
  };
  const problems = problemsOf(autosave.error);
  const complete = isComplete(toPreferences(form));
  const days = [...new Set([...DAYS, form.posted_within_days])].sort((a, b) => a - b);
  return (
    <div className="stack form-gaps">
      {!complete && <Banner>{words.needed}</Banner>}
      <WordList
        label={words.roles}
        hint={words.rolesHint}
        item={words.role}
        add={words.addRole}
        values={form.target_roles}
        error={problemIn(problems, "target_roles")}
        onChange={(target_roles) => {
          change({ target_roles });
        }}
      />
      <Places
        places={form.places}
        error={problemIn(problems, "locations")}
        onChange={(places) => {
          change({ places });
        }}
      />
      <Checkbox
        label={words.relocation}
        checked={form.open_to_relocation}
        onChange={(open_to_relocation) => {
          change({ open_to_relocation });
        }}
      />
      <fieldset className="choices">
        <legend>{words.workTypes}</legend>
        <p className="field-hint">{words.workTypesHint}</p>
        {WORK_TYPES.map((name) => (
          <Checkbox
            key={name}
            label={words.workTypeNames[name]}
            checked={form.work_types.includes(name)}
            onChange={(checked) => {
              change({
                work_types: WORK_TYPES.filter((other) =>
                  other === name ? checked : form.work_types.includes(other),
                ),
              });
            }}
          />
        ))}
      </fieldset>
      <OneChoice
        legend={words.remote}
        options={REMOTE.map((value) => ({ value, label: words.remoteNames[value] }))}
        value={form.remote}
        onChange={(remote) => {
          change({ remote });
        }}
      />
      <Salary
        salary={form.minimum_salary}
        error={problems["minimum_salary.amount"]}
        onChange={(minimum_salary) => {
          change({ minimum_salary });
        }}
      />
      <Field
        label={words.authorization}
        hint={words.authorizationHint}
        error={problems.work_authorization}
      >
        {(control) => (
          <textarea
            {...control}
            maxLength={2000}
            value={form.work_authorization}
            onChange={(event) => {
              change({ work_authorization: event.target.value });
            }}
          />
        )}
      </Field>
      <WordList
        label={words.avoidCompanies}
        hint={words.avoidCompaniesHint}
        item={words.company}
        add={words.addCompany}
        values={form.avoid_companies}
        error={problemIn(problems, "avoid_companies")}
        onChange={(avoid_companies) => {
          change({ avoid_companies });
        }}
      />
      <details className="more">
        <summary>{words.more}</summary>
        <div className="stack form-gaps">
          <WordList
            label={words.mustHave}
            item={words.word}
            add={words.addWord}
            values={form.must_have}
            error={problemIn(problems, "must_have")}
            onChange={(must_have) => {
              change({ must_have });
            }}
          />
          <WordList
            label={words.avoidWords}
            item={words.word}
            add={words.addWord}
            values={form.avoid_keywords}
            error={problemIn(problems, "avoid_keywords")}
            onChange={(avoid_keywords) => {
              change({ avoid_keywords });
            }}
          />
          <OneChoice
            legend={words.age}
            options={days.map((value) => ({ value, label: words.days(value) }))}
            value={form.posted_within_days}
            onChange={(posted_within_days) => {
              change({ posted_within_days });
            }}
          />
          <OneChoice
            legend={words.batchSize}
            options={SIZES}
            value={form.batch_size}
            onChange={(batch_size) => {
              change({ batch_size });
            }}
          />
        </div>
      </details>
      <div
        className="save-bar"
        data-empty={!complete || (autosave.state === "idle" && !autosave.error)}
      >
        {autosave.error ? (
          <ErrorBanner error={autosave.error} onRetry={() => void autosave.flush()} />
        ) : null}
        <SaveNote state={complete ? autosave.state : "idle"} />
      </div>
    </div>
  );
}

export function LookingFor() {
  const preferences = usePreferences();
  if (!preferences.data) {
    return preferences.error ? (
      <ErrorBanner error={preferences.error} onRetry={() => void preferences.refetch()} />
    ) : null;
  }
  return <LookingForForm saved={preferences.data.preferences} />;
}
