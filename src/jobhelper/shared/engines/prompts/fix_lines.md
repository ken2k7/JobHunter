---
name: fix_lines
version: 1
---
These resume sentences failed a truth check. Rewrite only these sentences.
Use only the profile facts given for each sentence. Remove every claim that the
facts do not state. Do not add or strengthen anything.
If a sentence cannot be fixed, return the original fact without changes.
Keep each sentence_id and list the profile IDs that support the new text.
<facts>{cited_facts}</facts>
<sentences>{failing_sentences}</sentences>
