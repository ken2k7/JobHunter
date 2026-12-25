import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";

import { keys, useContact, useProfile } from "../../app/data";
import { Button } from "../../components/Button";
import { ErrorBanner, SaveNote } from "../../components/Messages";
import { Page } from "../../components/Page";
import { copy } from "../../copy";
import { resumeSteps, ProfileState } from "../setup/resumeSteps";
import { Wizard } from "../setup/Wizard";
import { ContactForm } from "./ContactForm";
import { ProfileReview } from "./ProfileReview";

const TABS = [
  { to: "/profile", label: copy.profile.details },
  { to: "/profile/looking-for", label: copy.profile.lookingFor },
  { to: "/profile/companies", label: copy.profile.companies },
  { to: "/profile/contact", label: copy.profile.contact },
];

export function ProfileLayout() {
  return (
    <Page title={copy.profile.title}>
      <nav aria-label={copy.profile.tabs}>
        <ul className="tabs">
          {TABS.map(({ to, label }) => (
            <li key={to}>
              <NavLink className="tab" to={to} end>
                {label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <Outlet />
    </Page>
  );
}

export function ResumeDetails() {
  const profile = useProfile();
  const navigate = useNavigate();
  const info = profile.data;
  if (!info) {
    return profile.error ? <ErrorBanner error={profile.error} /> : null;
  }
  const hasProfile = Boolean(info.draft ?? info.approved);
  const isReading = info.request?.active ?? false;
  const useNewResume = () => {
    void navigate("/profile/resume");
  };
  return (
    <>
      <ProfileState onRetry={useNewResume} />
      {!isReading && (
        <div className="row">
          {!hasProfile && <p>{copy.profile.none}</p>}
          <Button kind={hasProfile ? "secondary" : "primary"} onClick={useNewResume}>
            {hasProfile ? copy.profile.replace : copy.profile.add}
          </Button>
        </div>
      )}
      {!isReading && <ProfileReview info={info} />}
    </>
  );
}

export function ContactDetails() {
  const contact = useContact();
  const client = useQueryClient();
  const [saved, setSaved] = useState(false);
  if (!contact.data) {
    return contact.error ? <ErrorBanner error={contact.error} /> : null;
  }
  return (
    <ContactForm
      info={contact.data}
      onEdit={() => {
        setSaved(false);
      }}
      onSaved={() => {
        setSaved(true);
        void client.invalidateQueries({ queryKey: keys.profile });
      }}
      actions={({ busy }) => (
        <div className="row">
          <Button kind="primary" type="submit" busy={busy}>
            {copy.contact.save}
          </Button>
          <SaveNote state={busy ? "saving" : saved ? "saved" : "idle"} />
        </div>
      )}
    />
  );
}

/** The same steps as in the first setup, without the parts that are already done. */
export function NewResume() {
  const navigate = useNavigate();
  const [step, setStep] = useState("resume");
  return (
    <Wizard
      steps={resumeSteps}
      current={step}
      onStep={setStep}
      onLast={() => {
        void navigate("/profile");
      }}
    />
  );
}
