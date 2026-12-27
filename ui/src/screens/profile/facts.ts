/** Small changes to a profile. Every fact keeps its ID, because resumes refer to it. */
import type { Schema } from "../../api/client";

export type Profile = Schema["Profile"];
export type Experience = Schema["Experience"];
type WithId = { id: string };

/** The next free ID: after "E1B2" comes "E1B3". */
export function nextId(prefix: string, items: readonly WithId[]): string {
  const numbers = items
    .filter((item) => item.id.startsWith(prefix))
    .map((item) => Number.parseInt(item.id.slice(prefix.length), 10))
    .filter((number) => !Number.isNaN(number));
  return `${prefix}${String(Math.max(0, ...numbers) + 1)}`;
}

export function replaceItem<T extends WithId>(items: readonly T[], changed: T): T[] {
  return items.map((item) => (item.id === changed.id ? changed : item));
}

const filled = (text: string | null | undefined) => Boolean(text?.trim());

/** Without rows that are still empty. A row with only some fields stays, to be corrected. */
export function withoutEmptyRows(profile: Profile): Profile {
  return {
    ...profile,
    summary_facts: profile.summary_facts.filter((fact) => filled(fact.text)),
    experience: profile.experience
      .map((job) => ({ ...job, bullets: job.bullets.filter((bullet) => filled(bullet.text)) }))
      .filter((job) => filled(job.employer) || filled(job.title) || job.bullets.length > 0),
    other_sections: (profile.other_sections ?? [])
      .map((section) => ({ ...section, items: section.items.filter((item) => filled(item.text)) }))
      .filter((section) => filled(section.title) || section.items.length > 0),
    education: profile.education.filter(
      (item) => filled(item.institution) || filled(item.qualification),
    ),
    skills: profile.skills
      .map((skill) => ({ ...skill, aliases: skill.aliases.filter(filled) }))
      .filter((skill) => filled(skill.name)),
    certifications: profile.certifications.filter((item) => filled(item.name)),
    languages: profile.languages.filter((item) => filled(item.name)),
  };
}
