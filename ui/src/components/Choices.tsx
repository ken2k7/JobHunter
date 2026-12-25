import { useId } from "react";

type Option<T extends string | number> = { value: T; label: string };

type OneProps<T extends string | number> = {
  legend: string;
  options: readonly Option<T>[];
  value: T;
  onChange: (value: T) => void;
};

/** One answer out of a few. All of them are visible, which is easier than a closed list. */
export function OneChoice<T extends string | number>(props: OneProps<T>) {
  const name = useId();
  return (
    <fieldset className="choices">
      <legend>{props.legend}</legend>
      {props.options.map((option) => (
        <label className="choice" key={option.value}>
          <input
            type="radio"
            name={name}
            checked={option.value === props.value}
            onChange={() => {
              props.onChange(option.value);
            }}
          />
          {option.label}
        </label>
      ))}
    </fieldset>
  );
}

export function Checkbox(props: {
  label: string;
  /** Read aloud instead of the label, when many rows have the same one. */
  name?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="choice">
      <input
        type="checkbox"
        aria-label={props.name}
        checked={props.checked}
        onChange={(event) => {
          props.onChange(event.target.checked);
        }}
      />
      {props.label}
    </label>
  );
}
