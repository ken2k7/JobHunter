import type { Schema } from "../../api/client";
import { Banner } from "../../components/Messages";
import { copy } from "../../copy";

/** Says whether new resumes look like Dad's own file, and what he can do if they don't. */
export function LayoutNote({ layout }: { layout: Schema["LayoutInfo"] | null }) {
  if (!layout) {
    return null;
  }
  if (layout.is_own) {
    return (
      <>
        <Banner>{copy.layout.own}</Banner>
        {layout.not_found.length > 0 && <p>{copy.layout.notFound(layout.not_found)}</p>}
        {layout.not_in_profile.length > 0 && (
          <details>
            <summary>{copy.layout.showLines(layout.not_in_profile.length)}</summary>
            <p>{copy.layout.notInProfile}</p>
            <ul className="points">
              {layout.not_in_profile.map((line, index) => (
                <li key={`${String(index)} ${line}`}>{line}</li>
              ))}
            </ul>
          </details>
        )}
      </>
    );
  }
  const isOtherFile = layout.problems.some(({ kind }) => kind.startsWith("not_"));
  return (
    <div className="stack">
      <Banner kind="warning">{copy.layout.standard}</Banner>
      <ul className="plain-list">
        {layout.problems.map(({ kind, name }) => (
          <li key={`${kind} ${name}`}>{copy.layout.why[kind](name)}</li>
        ))}
      </ul>
      {!isOtherFile && <p>{copy.layout.correct}</p>}
    </div>
  );
}
