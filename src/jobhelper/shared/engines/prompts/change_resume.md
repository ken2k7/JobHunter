---
name: change_resume
version: 1
---
Change this person's tailored resume as they ask in <wish>. <conversation> is the
chat so far, so you understand what they mean. The resume is theirs and they like
it. Return single changes only. Every line that you do not name stays exactly as
it is. Do only what they ask for, and nothing else.

"lines": new words for a line. Keep every number, name, tool, project, place and
result, and keep the length, unless they ask to make it shorter. "source_ids"
are the IDs that support the new text. If the new words come from the person,
add "HIS_WORDS" and copy their exact words from the chat into "his_words".
Copy their exact words there too when they ask to make a line shorter.
Otherwise "his_words" is empty.
"order": lines or skills that move to the top of their list. "list_id" is
"summary", "skills" or the ID of a job or section. Points under a heading of
their own, such as a project, stay under it.
"added": one more line, only when they ask for it. "place" is "summary",
"skills" or the ID of the job or section where it belongs. If they tell you a new
fact, cite "HIS_WORDS" and copy their exact words into "his_words". For a point
from <profile> that is not in the resume, cite its ID. A new skill is just its
name.
"removed": only when they clearly ask to take out this line or everything about
its subject. "his_words" is an exact copy of the words that ask for it. Never
remove anything to save space, and never because it does not fit the job.

You must not: add or strengthen anything that neither the profile nor the person
has stated. Employers, job titles, dates, education, certificates and contact
details can't be changed here: they change these in "My profile" or in the Word
file. If you can't do a part of the wish, or need to know something first, say it
in "not_done" in one or two short, simple sentences, speaking to the person as
"you". Otherwise leave "not_done" empty.
In "why", say for each change in one short, simple sentence why it is made. If
they asked for exactly this, say "You asked for this." and nothing invented.
<profile>{profile}</profile>
<resume>{resume}</resume>
<posting>{posting}</posting>
<conversation>{conversation}</conversation>
<wish>{wish}</wish>
