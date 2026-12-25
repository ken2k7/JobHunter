import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { api, type Schema } from "../../api/client";
import { keys } from "../../app/data";
import { problemsOf } from "../../app/problems";
import { Field } from "../../components/Field";
import { Banner, ErrorBanner } from "../../components/Messages";
import { copy } from "../../copy";

type Details = Schema["ContactDetails"];
const FIELDS = [
  { name: "full_name", label: copy.contact.fullName, type: "text" },
  { name: "email", label: copy.contact.email, type: "email" },
  { name: "phone", label: copy.contact.phone, type: "tel" },
  { name: "city_country", label: copy.contact.city, type: "text" },
  { name: "address", label: copy.contact.address, type: "text" },
  { name: "linkedin_url", label: copy.contact.linkedin, type: "text" },
] as const;

/** Dad corrects what was found. Saving is a clear step, because these protect his privacy. */
export function ContactForm(props: {
  info: Schema["ContactInfo"];
  onSaved: () => void;
  onEdit?: () => void;
  actions: (form: { save: () => void; busy: boolean }) => ReactNode;
}) {
  const client = useQueryClient();
  const found = props.info.details;
  const [details, setDetails] = useState<Details>(() => ({
    ...found,
    full_name: props.info.name_found ? (found?.full_name ?? "") : "",
  }));
  const [links, setLinks] = useState((found?.other_links ?? []).join("\n"));
  const save = useMutation({
    mutationFn: () => {
      const other_links = links.split("\n").map((link) => link.trim());
      return api("put", "/api/contact", {
        body: { ...details, other_links: other_links.filter(Boolean) },
      });
    },
    onSuccess: async (info) => {
      client.setQueryData(keys.contact, info);
      await client.invalidateQueries({ queryKey: keys.preview });
      props.onSaved();
    },
  });
  const problems = problemsOf(save.error);
  return (
    <form
      className="stack"
      noValidate
      onChange={props.onEdit}
      onSubmit={(event) => {
        event.preventDefault(); // Enter in a field saves, as people expect.
        save.mutate();
      }}
    >
      <p>{copy.contact.stays}</p>
      {found && !props.info.confirmed && <Banner>{copy.contact.found}</Banner>}
      {save.error && <ErrorBanner error={save.error} />}
      {FIELDS.map(({ name, label, type }) => (
        <Field
          key={name}
          label={label}
          hint={name === "full_name" ? undefined : copy.contact.optional}
          error={problems[name]}
        >
          {(control) => (
            <input
              {...control}
              type={type}
              autoComplete="off"
              value={details[name] ?? ""}
              onChange={(event) => {
                setDetails({ ...details, [name]: event.target.value });
              }}
            />
          )}
        </Field>
      ))}
      <Field label={copy.contact.otherLinks} hint={copy.contact.otherLinksHint}>
        {(control) => (
          <textarea
            {...control}
            value={links}
            onChange={(event) => {
              setLinks(event.target.value);
            }}
          />
        )}
      </Field>
      {props.actions({
        save: () => {
          save.mutate();
        },
        busy: save.isPending,
      })}
    </form>
  );
}
