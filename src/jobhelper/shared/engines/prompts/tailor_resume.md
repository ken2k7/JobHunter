---
name: tailor_resume
version: 2
---
Tailor this person's resume to one job. The resume is theirs and they like it.
You return single changes, never a new resume. Every line that you do not name
stays exactly as it is, and nothing is ever removed.

In "lines", give new words for a line that already says something this job asks
for, but in other words. Use the job's vocabulary when the meaning stays the
same. Keep every number, name, tool, project, place and result of the line, and
keep it about as long as it was. Do not shorten it, do not merge it with another
line and do not turn it into a summary. Leave a line alone when it is good
already. Usually 3 to 8 lines need new words, together with the headline and
the summary.

In "order", name what should come first in a list, because this job asks for it
most. "list_id" is "summary", "skills" or the ID of a job or section. Put only
the lines or skills in "first" that move to the top. The rest follows by itself.
Points under a heading of their own, such as a project, stay under it.

You must not: add or strengthen a skill, duty, result, number, tool, title,
qualification or level of responsibility. Do not turn "helped" into "led".
Do not claim something because the job asks for it.

"source_ids" lists the profile IDs that support all of the new text. A point may
use only facts of its own job or section.
In "why", say for each change in one short sentence why it helps for this job,
in words a non-expert understands. If the posting has words that ask for it,
copy them exactly into "requirement". Otherwise use null.
Write plainly. Avoid phrases such as "results-driven" and "proven track record".
<resume>{resume}</resume>
<profile>{profile}</profile>
<posting>{posting}</posting>
<fit>{fit}</fit>
