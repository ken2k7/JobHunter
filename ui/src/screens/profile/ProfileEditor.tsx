import { Plus, X } from "lucide-react";
import { useState, type ReactNode } from "react";

import type { Problems } from "../../app/problems";
import { Button } from "../../components/Button";
import { Checkbox } from "../../components/Choices";
import { Field } from "../../components/Field";
import { copy } from "../../copy";
import { DateField } from "./DateField";
import { nextId, replaceItem, type Experience, type Profile } from "./facts";

const words = copy.profile;

type Part = {
  profile: Profile;
  problems: Problems;
  onChange: (profile: Profile) => void;
  /** Like a change, but Dad can undo it. */
  onRemove: (profile: Profile) => void;
};

function Text(props: {
  label: string;
  value: string | null;
  error?: string | undefined;
  hint?: string;
  onChange: (value: string) => void;
}) {
  return (
    <Field label={props.label} hint={props.hint} error={props.error}>
      {(control) => (
        <input
          {...control}
          value={props.value ?? ""}
          onChange={(event) => {
            props.onChange(event.target.value);
          }}
        />
      )}
    </Field>
  );
}

function RemoveButton(props: { what: string; onClick: () => void }) {
  return (
    <Button
      kind="quiet"
      className="icon-button"
      aria-label={words.remove(props.what)}
      title={words.remove(props.what)}
      onClick={props.onClick}
      icon={<X size="1.25em" aria-hidden="true" />}
    />
  );
}

function AddButton(props: { label: string; onClick: () => void }) {
  return (
    <Button
      kind="quiet"
      icon={<Plus size="1.25em" aria-hidden="true" />}
      onClick={(event) => {
        props.onClick();
        // The new row appears just before this button. Start typing there.
        const group = event.currentTarget.parentElement;
        setTimeout(() => {
          const fields = group?.querySelectorAll<HTMLElement>("[data-first]");
          fields?.[fields.length - 1]?.querySelector<HTMLElement>("input, textarea")?.focus();
        });
      }}
    >
      {props.label}
    </Button>
  );
}

type Fact = { id: string; text: string };

/** Short texts, one under the other. The label is only read aloud. */
function FactList(props: {
  facts: readonly Fact[];
  prefix: string;
  what: string;
  add: string;
  problems: Problems;
  onChange: (facts: Fact[]) => void;
  onRemove: (facts: Fact[]) => void;
}) {
  const { facts, problems } = props;
  return (
    <div className="stack">
      {facts.map((fact, index) => {
        const name = `${props.what} ${String(index + 1)}`;
        const error = problems[`${fact.id}.text`];
        return (
          <div className="line-item" key={fact.id} data-first>
            <div>
              <textarea
                className="control"
                rows={1}
                aria-label={error ? `${name}. ${error}` : name}
                aria-invalid={error ? true : undefined}
                value={fact.text}
                onChange={(event) => {
                  props.onChange(replaceItem(facts, { ...fact, text: event.target.value }));
                }}
              />
              {error && <p className="field-error">{error}</p>}
            </div>
            <RemoveButton
              what={name}
              onClick={() => {
                props.onRemove(facts.filter((other) => other.id !== fact.id));
              }}
            />
          </div>
        );
      })}
      <AddButton
        label={props.add}
        onClick={() => {
          props.onChange([...facts, { id: nextId(props.prefix, facts), text: "" }]);
        }}
      />
    </div>
  );
}

function Section(props: { title: string; children: ReactNode }) {
  return (
    <section className="section stack" aria-label={props.title}>
      <h2>{props.title}</h2>
      {props.children}
    </section>
  );
}

function Item(props: { title: string; onRemove: () => void; children: ReactNode }) {
  return (
    <div className="item" role="group" aria-label={props.title} data-first>
      <div className="item-header">
        <h3>{props.title}</h3>
        <Button kind="quiet" aria-label={words.remove(props.title)} onClick={props.onRemove}>
          {words.removeItem}
        </Button>
      </div>
      {props.children}
    </div>
  );
}

function Job(props: {
  job: Experience;
  problems: Problems;
  onChange: (job: Experience) => void;
  onRemove: (job: Experience) => void;
}) {
  const { job, problems, onChange } = props;
  const isCurrent = job.end === null;
  return (
    <>
      <div className="field-grid">
        <Text
          label={words.jobTitle}
          value={job.title}
          error={problems[`${job.id}.title`]}
          onChange={(title) => {
            onChange({ ...job, title });
          }}
        />
        <Text
          label={words.employer}
          value={job.employer}
          error={problems[`${job.id}.employer`]}
          onChange={(employer) => {
            onChange({ ...job, employer });
          }}
        />
        <Text
          label={words.location}
          value={job.location}
          error={problems[`${job.id}.location`]}
          onChange={(location) => {
            onChange({ ...job, location });
          }}
        />
        <DateField
          label={words.from}
          value={job.start}
          empty={null}
          error={problems[`${job.id}.start`]}
          onChange={(start) => {
            onChange({ ...job, start });
          }}
        />
        {!isCurrent && (
          <DateField
            label={words.to}
            value={job.end}
            empty="unknown"
            error={problems[`${job.id}.end`]}
            onChange={(end) => {
              onChange({ ...job, end });
            }}
          />
        )}
      </div>
      <Checkbox
        label={words.current}
        checked={isCurrent}
        onChange={(checked) => {
          onChange({ ...job, end: checked ? null : "unknown" });
        }}
      />
      <p className="field-label">{words.points}</p>
      <FactList
        facts={job.bullets}
        prefix={`${job.id}B`}
        what={words.point}
        add={words.addPoint}
        problems={problems}
        onChange={(bullets) => {
          onChange({ ...job, bullets });
        }}
        onRemove={(bullets) => {
          props.onRemove({ ...job, bullets });
        }}
      />
    </>
  );
}

function ExperiencePart({ profile, problems, onChange, onRemove }: Part) {
  const jobs = profile.experience;
  return (
    <Section title={words.experience}>
      {jobs.map((job) => (
        <Item
          key={job.id}
          title={[job.title, job.employer].filter(Boolean).join(", ") || words.newExperience}
          onRemove={() => {
            onRemove({ ...profile, experience: jobs.filter((other) => other.id !== job.id) });
          }}
        >
          <Job
            job={job}
            problems={problems}
            onChange={(changed) => {
              onChange({ ...profile, experience: replaceItem(jobs, changed) });
            }}
            onRemove={(changed) => {
              onRemove({ ...profile, experience: replaceItem(jobs, changed) });
            }}
          />
        </Item>
      ))}
      <AddButton
        label={words.addExperience}
        onClick={() => {
          const added: Experience = {
            id: nextId("E", jobs),
            employer: "",
            title: "",
            location: null,
            start: null,
            end: "unknown",
            bullets: [],
          };
          onChange({ ...profile, experience: [...jobs, added] });
        }}
      />
    </Section>
  );
}

/** Projects, awards and everything else that has a heading of its own in Dad's resume. */
function OtherPart({ profile, problems, onChange, onRemove }: Part) {
  const sections = profile.other_sections ?? [];
  return (
    <Section title={words.otherSections}>
      {sections.map((section) => {
        const withLines = (items: Fact[]) => ({
          ...profile,
          other_sections: replaceItem(sections, { ...section, items }),
        });
        return (
          <Item
            key={section.id}
            title={section.title || words.newSection}
            onRemove={() => {
              const others = sections.filter((other) => other.id !== section.id);
              onRemove({ ...profile, other_sections: others });
            }}
          >
            <Text
              label={words.sectionTitle}
              value={section.title}
              error={problems[`${section.id}.title`]}
              onChange={(title) => {
                onChange({
                  ...profile,
                  other_sections: replaceItem(sections, { ...section, title }),
                });
              }}
            />
            <p className="field-label">{words.sectionLines}</p>
            <FactList
              facts={section.items}
              prefix={`${section.id}I`}
              what={words.sectionLine}
              add={words.addSectionLine}
              problems={problems}
              onChange={(items) => {
                onChange(withLines(items));
              }}
              onRemove={(items) => {
                onRemove(withLines(items));
              }}
            />
          </Item>
        );
      })}
      <AddButton
        label={words.addSection}
        onClick={() => {
          const added = { id: nextId("O", sections), title: "", items: [] };
          onChange({ ...profile, other_sections: [...sections, added] });
        }}
      />
    </Section>
  );
}

function EducationPart({ profile, problems, onChange, onRemove }: Part) {
  const items = profile.education;
  type Education = (typeof items)[number];
  const change = (item: Education) => {
    onChange({ ...profile, education: replaceItem(items, item) });
  };
  return (
    <Section title={words.education}>
      {items.map((item) => (
        <Item
          key={item.id}
          title={item.qualification || item.institution || words.newEducation}
          onRemove={() => {
            onRemove({ ...profile, education: items.filter((other) => other.id !== item.id) });
          }}
        >
          <div className="field-grid">
            <Text
              label={words.qualification}
              value={item.qualification}
              error={problems[`${item.id}.qualification`]}
              onChange={(qualification) => {
                change({ ...item, qualification });
              }}
            />
            <Text
              label={words.institution}
              value={item.institution}
              error={problems[`${item.id}.institution`]}
              onChange={(institution) => {
                change({ ...item, institution });
              }}
            />
            <DateField
              label={words.from}
              value={item.start}
              empty={null}
              error={problems[`${item.id}.start`]}
              onChange={(start) => {
                change({ ...item, start });
              }}
            />
            <DateField
              label={words.to}
              value={item.end}
              empty={null}
              error={problems[`${item.id}.end`]}
              onChange={(end) => {
                change({ ...item, end });
              }}
            />
          </div>
        </Item>
      ))}
      <AddButton
        label={words.addEducation}
        onClick={() => {
          const added: Education = {
            id: nextId("D", items),
            institution: "",
            qualification: "",
            start: null,
            end: null,
          };
          onChange({ ...profile, education: [...items, added] });
        }}
      />
    </Section>
  );
}

/** Keeps the text as Dad types it, so a comma or a space does not disappear. */
function Aliases(props: {
  aliases: readonly string[];
  error: string | undefined;
  onChange: (aliases: string[]) => void;
}) {
  const [text, setText] = useState(props.aliases.join(", "));
  return (
    <Text
      label={words.aliases}
      value={text}
      error={props.error}
      onChange={(typed) => {
        setText(typed);
        props.onChange(typed.split(",").map((alias) => alias.trim()));
      }}
    />
  );
}

function SkillsPart({ profile, problems, onChange, onRemove }: Part) {
  const skills = profile.skills;
  return (
    <Section title={words.skills}>
      {skills.map((skill, index) => (
        <div className="line-item" key={skill.id} data-first>
          <div className="field-grid">
            <Text
              label={`${words.skill} ${String(index + 1)}`}
              value={skill.name}
              error={problems[`${skill.id}.name`]}
              onChange={(name) => {
                onChange({ ...profile, skills: replaceItem(skills, { ...skill, name }) });
              }}
            />
            <Aliases
              aliases={skill.aliases}
              error={problems[`${skill.id}.aliases`]}
              onChange={(aliases) => {
                onChange({ ...profile, skills: replaceItem(skills, { ...skill, aliases }) });
              }}
            />
          </div>
          <RemoveButton
            what={skill.name || words.skill}
            onClick={() => {
              onRemove({ ...profile, skills: skills.filter((other) => other.id !== skill.id) });
            }}
          />
        </div>
      ))}
      <AddButton
        label={words.addSkill}
        onClick={() => {
          const added = { id: nextId("K", skills), name: "", aliases: [] };
          onChange({ ...profile, skills: [...skills, added] });
        }}
      />
    </Section>
  );
}

function CertificatesPart({ profile, problems, onChange, onRemove }: Part) {
  const items = profile.certifications;
  type Certificate = (typeof items)[number];
  const change = (item: Certificate) => {
    onChange({ ...profile, certifications: replaceItem(items, item) });
  };
  return (
    <Section title={words.certifications}>
      {items.map((item) => (
        <Item
          key={item.id}
          title={item.name || words.certificate}
          onRemove={() => {
            const others = items.filter((other) => other.id !== item.id);
            onRemove({ ...profile, certifications: others });
          }}
        >
          <div className="field-grid">
            <Text
              label={words.certificate}
              value={item.name}
              error={problems[`${item.id}.name`]}
              onChange={(name) => {
                change({ ...item, name });
              }}
            />
            <Text
              label={words.issuer}
              value={item.issuer}
              error={problems[`${item.id}.issuer`]}
              onChange={(issuer) => {
                change({ ...item, issuer });
              }}
            />
            <DateField
              label={words.year}
              value={item.year}
              empty={null}
              error={problems[`${item.id}.year`]}
              onChange={(year) => {
                change({ ...item, year });
              }}
            />
            <DateField
              label={words.expires}
              value={item.expires}
              empty={null}
              error={problems[`${item.id}.expires`]}
              onChange={(expires) => {
                change({ ...item, expires });
              }}
            />
          </div>
        </Item>
      ))}
      <AddButton
        label={words.addCertification}
        onClick={() => {
          const id = nextId("C", items);
          const added: Certificate = { id, name: "", issuer: null, year: null, expires: null };
          onChange({ ...profile, certifications: [...items, added] });
        }}
      />
    </Section>
  );
}

function LanguagesPart({ profile, problems, onChange, onRemove }: Part) {
  const items = profile.languages;
  return (
    <Section title={words.languages}>
      {items.map((item, index) => (
        <div className="line-item" key={item.id} data-first>
          <div className="field-grid">
            <Text
              label={`${words.language} ${String(index + 1)}`}
              value={item.name}
              error={problems[`${item.id}.name`]}
              onChange={(name) => {
                onChange({ ...profile, languages: replaceItem(items, { ...item, name }) });
              }}
            />
            <Text
              label={words.level}
              value={item.level}
              error={problems[`${item.id}.level`]}
              onChange={(level) => {
                onChange({ ...profile, languages: replaceItem(items, { ...item, level }) });
              }}
            />
          </div>
          <RemoveButton
            what={item.name || words.language}
            onClick={() => {
              onRemove({ ...profile, languages: items.filter((other) => other.id !== item.id) });
            }}
          />
        </div>
      ))}
      <AddButton
        label={words.addLanguage}
        onClick={() => {
          const added = { id: nextId("L", items), name: "", level: null };
          onChange({ ...profile, languages: [...items, added] });
        }}
      />
    </Section>
  );
}

export function ProfileEditor(part: Part) {
  const { profile, problems, onChange, onRemove } = part;
  return (
    <>
      <div className="section">
        <Text
          label={words.headline}
          hint={words.headlineHint}
          value={profile.headline}
          error={problems.headline}
          onChange={(headline) => {
            onChange({ ...profile, headline });
          }}
        />
      </div>
      <Section title={words.summary}>
        <FactList
          facts={profile.summary_facts}
          prefix="S"
          what={words.summaryPoint}
          add={words.addSummaryPoint}
          problems={problems}
          onChange={(summary_facts) => {
            onChange({ ...profile, summary_facts });
          }}
          onRemove={(summary_facts) => {
            onRemove({ ...profile, summary_facts });
          }}
        />
      </Section>
      <ExperiencePart {...part} />
      <OtherPart {...part} />
      <EducationPart {...part} />
      <SkillsPart {...part} />
      <CertificatesPart {...part} />
      <LanguagesPart {...part} />
    </>
  );
}
