import { copy } from "../../copy";

const PLACEHOLDER = /(\[(?:NAME|EMAIL|PHONE|ADDRESS|LINK)\])/;

/** Exactly the text that will be sent. What was taken out is easy to see. */
export function SentText({ text }: { text: string }) {
  return (
    <div className="sent-text" role="region" aria-label={copy.preview.label} tabIndex={0}>
      {text
        .split(PLACEHOLDER)
        .map((part, index) => (PLACEHOLDER.test(part) ? <mark key={index}>{part}</mark> : part))}
    </div>
  );
}
