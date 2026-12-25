import { createContext, use, type ReactNode } from "react";

import { Button } from "../../components/Button";
import { Page } from "../../components/Page";
import { copy } from "../../copy";

export type WizardStep = { id: string; title: string; content: ReactNode };

type Moves = { back: (() => void) | null; next: () => void };
const MovesContext = createContext<Moves>({ back: null, next: () => undefined });

/** One step at a time. The steps are the same in the first setup and for a new resume. */
export function Wizard(props: {
  steps: readonly WizardStep[];
  current: string;
  onStep: (id: string) => void;
  onLast: () => void;
}) {
  const found = props.steps.findIndex((step) => step.id === props.current);
  const index = Math.max(found, 0);
  const step = props.steps[index];
  if (!step) {
    return null;
  }
  const previous = props.steps[index - 1];
  const following = props.steps[index + 1];
  const moves: Moves = {
    back: previous
      ? () => {
          props.onStep(previous.id);
        }
      : null,
    next: () => {
      if (following) {
        props.onStep(following.id);
      } else {
        props.onLast();
      }
    },
  };
  return (
    <MovesContext value={moves}>
      <p className="muted">{copy.setup.step(index + 1, props.steps.length)}</p>
      {/* A new page for each step, so the heading takes the focus and old errors are gone. */}
      <Page key={step.id} title={step.title}>
        {step.content}
      </Page>
    </MovesContext>
  );
}

export function useMoves(): Moves {
  return use(MovesContext);
}

/** Back on the left, the one main action on the right. */
export function StepActions(props: {
  label?: string;
  kind?: "primary" | "secondary";
  busy?: boolean;
  unavailable?: boolean;
  onNext?: () => void;
  children?: ReactNode;
}) {
  const { back, next } = useMoves();
  return (
    <div className="step-actions">
      {back && <Button onClick={back}>{copy.setup.back}</Button>}
      {props.children}
      <Button
        kind={props.kind ?? "primary"}
        busy={props.busy ?? false}
        unavailable={props.unavailable ?? false}
        onClick={props.onNext ?? next}
      >
        {props.label ?? copy.setup.next}
      </Button>
    </div>
  );
}
