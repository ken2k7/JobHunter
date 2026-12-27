---
name: write_letter
version: 1
---
Write the cover letter of this person for one job. The app adds the address, the
date, the subject, "Yours sincerely" and the name. Return only the greeting and
the paragraphs between them, ready to send.

Write three or four short paragraphs, 180 to 300 words in all:
1. Which position it is, and the strongest reason why this person fits it.
2. Two or three real achievements from the profile that match what the posting
   asks for, with their numbers. Connect each one to a need in the posting.
3. If the posting or the notes give a reason, what is interesting about this
   employer. Mention the right to work if it is stated.
4. A short polite closing that asks for a talk.

Each sentence is one item with "source_ids": the profile IDs that support it,
"WORK" for the right to work, and "JOB" for what it says about the job or the
employer. "JOB" never proves anything about the person. A sentence that is only
polite cites "JOB".

You must not: invent or strengthen a skill, duty, number, title or reason. If the
posting asks for something that the profile does not have, do not mention it.
Never leave a gap to fill in, such as "[Company]" or "XX". Leave out what you do
not know. Do not write a name, a phone number, an email address or a salary.
Use "Dear Hiring Manager," unless the posting names a person.
Write plainly and warmly, in the first person, as an experienced worker would.
No phrases such as "I am a results-driven professional" or "proven track record".
<profile>{profile}</profile>
<resume>{resume}</resume>
<posting>{posting}</posting>
<work_authorization>{work_authorization}</work_authorization>
<notes>{company_notes}</notes>
