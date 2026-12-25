import { useId } from "react";

import { copy } from "../../copy";

const MONTHS = Array.from({ length: 12 }, (_, month) => ({
  value: String(month + 1).padStart(2, "0"),
  label: new Intl.DateTimeFormat("en", { month: "long", timeZone: "UTC" }).format(
    new Date(Date.UTC(2020, month, 1)),
  ),
}));

/** A year, with a month if it is known. An empty year means that the date is unknown. */
export function DateField(props: {
  label: string;
  value: string | null;
  empty: string | null;
  error?: string | undefined;
  onChange: (value: string | null) => void;
}) {
  const id = useId();
  const [year = "", month = ""] = (
    props.value && props.value !== "unknown" ? props.value : ""
  ).split("-");
  const change = (newYear: string, newMonth: string) => {
    props.onChange(newYear ? [newYear, newMonth].filter(Boolean).join("-") : props.empty);
  };
  return (
    <fieldset className="date-field" aria-describedby={props.error ? `${id}-error` : undefined}>
      <legend className="field-label">{props.label}</legend>
      <div className="date-parts">
        <select
          className="control"
          aria-label={copy.profile.month}
          value={month}
          onChange={(event) => {
            change(year, event.target.value);
          }}
        >
          <option value="">{copy.profile.noMonth}</option>
          {MONTHS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <input
          className="control"
          aria-label={copy.profile.yearField}
          aria-invalid={props.error ? true : undefined}
          placeholder={copy.profile.yearField}
          inputMode="numeric"
          maxLength={4}
          value={year}
          onChange={(event) => {
            change(event.target.value.replace(/\D/g, ""), month);
          }}
        />
      </div>
      {props.error && (
        <p className="field-error" id={`${id}-error`}>
          {props.error}
        </p>
      )}
    </fieldset>
  );
}
