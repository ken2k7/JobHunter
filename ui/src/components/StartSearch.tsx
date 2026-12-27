/** What Dad wants from this search only. He can also leave it empty (SPEC.md Section 17.4). */
import { useState } from "react";

import { useBatches } from "../app/data";
import { useStartSearch } from "../app/search";
import { copy } from "../copy";
import { Button } from "./Button";
import { Dialog } from "./Dialog";
import { Field } from "./Field";
import { SearchProblem } from "./Search";

const words = copy.search.ask;
/** The same limit is in ``shared/models.py``. */
const MOST_LETTERS = 1000;

export function StartSearch(props: { open: boolean; onClose: () => void; onStarted?: () => void }) {
  const [text, setText] = useState("");
  const start = useStartSearch();
  const last = useBatches().data?.batches.find((batch) => batch.instructions)?.instructions;
  const close = () => {
    start.reset();
    props.onClose();
  };
  return (
    <Dialog title={copy.jobs.find} text={words.text} open={props.open} onClose={close}>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          start.mutate(text, {
            onSuccess: () => {
              setText("");
              props.onClose();
              props.onStarted?.();
            },
          });
        }}
      >
        <Field label={words.label} hint={words.hint}>
          {(control) => (
            <textarea
              {...control}
              rows={4}
              maxLength={MOST_LETTERS}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          )}
        </Field>
        {last && last !== text && (
          <div>
            <Button
              kind="quiet"
              onClick={() => {
                setText(last);
              }}
            >
              {words.again}
            </Button>
          </div>
        )}
        {start.error && <SearchProblem error={start.error} />}
        <div className="dialog-actions">
          <Button onClick={close}>{copy.cancel}</Button>
          <Button kind="primary" type="submit" busy={start.isPending}>
            {words.start}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
