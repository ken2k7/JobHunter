---
name: fix_lines
version: 2
---
These sentences of a resume or a cover letter failed a truth check. Rewrite only
these sentences. "problem" says what is wrong.
Use only the facts given for each sentence. Remove every claim that the facts do
not state. Do not add or strengthen anything. Keep everything else that the
sentence says, with all its numbers, names and details.
If a sentence cannot be fixed, return the original fact without changes.
Keep each sentence_id and list the IDs of the facts that support the new text.
<facts>{cited_facts}</facts>
<sentences>{failing_sentences}</sentences>
