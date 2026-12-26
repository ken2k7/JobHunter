/** Dad's own details, to copy into an application form. They never leave this laptop. */
import { Check, Copy } from "lucide-react";
import { useState } from "react";

import type { Schema } from "../../api/client";
import { useContact } from "../../app/data";
import type { JobDetails } from "../../app/jobs";
import { Button } from "../../components/Button";
import { Dialog } from "../../components/Dialog";
import { Banner, ErrorBanner } from "../../components/Messages";
import { copy } from "../../copy";

const words = copy.job;

function linesOf(contact: Schema["ContactDetails"]): [string, string][] {
  const lines: [string, string | null | undefined][] = [
    [words.name, contact.full_name],
    [words.email, contact.email],
    [words.phone, contact.phone],
    [words.city, contact.city_country],
    [words.address, contact.address],
    [words.linkedin, contact.linkedin_url],
    ...(contact.other_links ?? []).map((link, index): [string, string] => [
      words.link(index + 1),
      link,
    ]),
  ];
  return lines.filter((line): line is [string, string] => Boolean(line[1]));
}

type CopyButtonProps = {
  children: string;
  /** What a screen reader says, if the text alone is not enough. */
  name?: string;
  isCopied: boolean;
  onClick: () => void;
};

function CopyButton({ children, name, isCopied, onClick }: CopyButtonProps) {
  const Icon = isCopied ? Check : Copy;
  return (
    <Button
      aria-label={isCopied ? undefined : name}
      icon={<Icon size="1.2em" aria-hidden="true" />}
      onClick={onClick}
    >
      {isCopied ? words.copied : children}
    </Button>
  );
}

/** Why there is no file to choose in the "upload" window of a website. */
function whyNoResume(job: JobDetails): string {
  const reasons = {
    pending: words.noResume,
    failed: words.resumeFailed,
    ready: words.resumeGone,
  };
  return reasons[job.files_state];
}

type Props = { job: JobDetails; open: boolean; onClose: () => void };

export function ContactDrawer({ job, open, onClose }: Props) {
  const contact = useContact();
  const [copied, setCopied] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const details = contact.data?.details;
  const copyText = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
      setFailed(false);
    } catch {
      setCopied(null);
      setFailed(true);
    }
  };
  const close = () => {
    setCopied(null);
    setFailed(false);
    onClose();
  };
  return (
    <Dialog
      kind="drawer"
      title={words.details}
      text={words.copyExplain}
      open={open}
      onClose={close}
    >
      {contact.error && <ErrorBanner error={contact.error} />}
      {contact.data && !details && <Banner kind="warning">{words.noContact}</Banner>}
      {failed && (
        <Banner kind="error" announce>
          {words.notCopied}
        </Banner>
      )}
      {details && (
        <dl className="copy-list">
          {linesOf(details).map(([label, text]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{text}</dd>
              <dd>
                <CopyButton
                  name={words.copyName(label)}
                  isCopied={copied === label}
                  onClick={() => void copyText(label, text)}
                >
                  {words.copy}
                </CopyButton>
              </dd>
            </div>
          ))}
        </dl>
      )}
      <p className="visually-hidden" role="status">
        {copied && `${words.copied}: ${copied}`}
      </p>
      <div className="stack">
        {job.resume_path ? (
          <CopyButton
            isCopied={copied === words.resumeFile}
            onClick={() => void copyText(words.resumeFile, job.resume_path ?? "")}
          >
            {words.copyResume}
          </CopyButton>
        ) : (
          <Button unavailable aria-describedby="no-resume">
            {words.copyResume}
          </Button>
        )}
        <p className="muted small" id="no-resume">
          {job.resume_path ? words.useLocation : whyNoResume(job)}
        </p>
      </div>
      <div className="dialog-actions">
        <Button kind="primary" onClick={close}>
          {copy.close}
        </Button>
      </div>
    </Dialog>
  );
}
