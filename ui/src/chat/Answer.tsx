/** One answer. It comes from an AI, so nothing in it can run or load (SPEC.md Section 18.3). */
import { Copy } from "lucide-react";
import { useState, type ReactNode } from "react";
import Markdown from "react-markdown";

import { Button } from "../components/Button";
import { Dialog } from "../components/Dialog";
import { useToast } from "../components/Toast";
import { copy } from "../copy";

const words = copy.chat;

function webAddress(link: string | undefined): string | null {
  try {
    const address = new URL(link ?? "");
    return ["http:", "https:"].includes(address.protocol) ? address.href : null;
  } catch {
    return null;
  }
}

/** The words of a link can hide where it goes, so Dad sees the address first. */
function SafeLink({ href, children }: { href?: string | undefined; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const address = webAddress(href);
  if (!address) {
    return <>{children}</>;
  }
  const close = () => {
    setOpen(false);
  };
  return (
    <>
      <button
        type="button"
        className="chat-link"
        onClick={() => {
          setOpen(true);
        }}
      >
        {children}
      </button>
      <Dialog title={words.linkTitle} text={words.linkText} open={open} onClose={close}>
        <p className="chat-address">{address}</p>
        <div className="dialog-actions">
          <Button onClick={close}>{copy.cancel}</Button>
          <a
            className="button button-primary"
            href={address}
            target="_blank"
            rel="noreferrer"
            onClick={close}
          >
            {words.openLink}
          </a>
        </div>
      </Dialog>
    </>
  );
}

export function AnswerText({ text }: { text: string }) {
  return (
    <div className="chat-text">
      <Markdown
        skipHtml
        disallowedElements={["img"]}
        components={{
          a: ({ href, children }) => <SafeLink href={href}>{children}</SafeLink>,
          // The window has its own headings.
          h1: ({ children }) => <p className="chat-heading">{children}</p>,
          h2: ({ children }) => <p className="chat-heading">{children}</p>,
          h3: ({ children }) => <p className="chat-heading">{children}</p>,
          h4: ({ children }) => <p className="chat-heading">{children}</p>,
          h5: ({ children }) => <p className="chat-heading">{children}</p>,
          h6: ({ children }) => <p className="chat-heading">{children}</p>,
        }}
      >
        {text}
      </Markdown>
    </div>
  );
}

export function CopyButton({ text }: { text: string }) {
  const toast = useToast();
  return (
    <Button
      kind="quiet"
      icon={<Copy size="1.1em" aria-hidden="true" />}
      onClick={() => {
        navigator.clipboard.writeText(text).then(
          () => {
            toast.say(words.copied);
          },
          () => {
            toast.say(words.notCopied);
          },
        );
      }}
    >
      {words.copy}
    </Button>
  );
}
