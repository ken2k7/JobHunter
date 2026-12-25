import { Plus, X } from "lucide-react";
import { useId, useRef, useState } from "react";

import { copy } from "../copy";
import { Button } from "./Button";

const same = (one: string, two: string) => one.toLowerCase() === two.toLowerCase();

/** A short list of words. Enter, the button or leaving the field adds what was typed. */
export function WordList(props: {
  label: string;
  hint?: string;
  item: string;
  add: string;
  values: readonly string[];
  error?: string | undefined;
  onChange: (values: string[]) => void;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [typed, setTyped] = useState("");
  const add = () => {
    const word = typed.trim();
    if (word && !props.values.some((value) => same(value, word))) {
      props.onChange([...props.values, word]);
    }
    setTyped("");
  };
  return (
    <div className="field" role="group" aria-labelledby={`${id}-label`}>
      <p className="field-label" id={`${id}-label`}>
        {props.label}
      </p>
      {props.hint && (
        <p className="field-hint" id={`${id}-hint`}>
          {props.hint}
        </p>
      )}
      {props.values.length > 0 && (
        <ul className="words">
          {props.values.map((value) => (
            <li className="word" key={value}>
              {value}
              <button
                type="button"
                className="word-remove"
                aria-label={copy.profile.remove(value)}
                onClick={() => {
                  props.onChange(props.values.filter((other) => other !== value));
                  input.current?.focus(); // The pressed button is gone.
                }}
              >
                <X size="1.1em" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="word-entry">
        <input
          ref={input}
          className="control"
          aria-label={props.item}
          aria-describedby={props.hint ? `${id}-hint` : undefined}
          aria-invalid={props.error ? true : undefined}
          maxLength={200}
          value={typed}
          onBlur={add}
          onChange={(event) => {
            setTyped(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
        />
        <Button icon={<Plus size="1.25em" aria-hidden="true" />} onClick={add}>
          {props.add}
        </Button>
      </div>
      {props.error && <p className="field-error">{props.error}</p>}
    </div>
  );
}
