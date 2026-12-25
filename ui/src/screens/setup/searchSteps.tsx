import { useEmployers, usePreferences } from "../../app/data";
import { copy } from "../../copy";
import { Companies } from "../profile/Companies";
import { LookingFor } from "../profile/LookingFor";
import { StepActions, type WizardStep } from "./Wizard";

function LookingForStep() {
  const isSaved = Boolean(usePreferences().data?.preferences);
  return (
    <>
      <LookingFor />
      <StepActions
        kind={isSaved ? "primary" : "secondary"}
        label={isSaved ? copy.setup.next : copy.setup.doLater}
      />
    </>
  );
}

function CompaniesStep() {
  const hasCompanies = (useEmployers().data?.employers.length ?? 0) > 0;
  return (
    <>
      <Companies />
      <StepActions
        kind={hasCompanies ? "primary" : "secondary"}
        label={hasCompanies ? copy.setup.next : copy.setup.chat.skip}
      />
    </>
  );
}

export const searchSteps: readonly WizardStep[] = [
  { id: "looking_for", title: copy.setup.lookingFor.title, content: <LookingForStep /> },
  { id: "companies", title: copy.setup.companies.title, content: <CompaniesStep /> },
];
