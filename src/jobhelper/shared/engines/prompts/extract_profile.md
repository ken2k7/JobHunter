---
name: extract_profile
version: 2
---
Turn the resume text into the required profile structure.
Copy everything. Nothing in the resume may be missing in the profile: every job,
every point, every project, course, award and membership.
Copy each point and each sentence word for word, as a whole, with its original
numbers and names. Do not improve, shorten, combine or guess anything.
Points about a project that belongs to a job go into "bullets" of this job. If
the project has a name, start the first of its points as the resume does.
Projects, awards, courses, publications, volunteer work and everything else with
a heading of its own go into "other_sections", with the heading as "title" and
one item for each line. Use an empty list if there are none.
Use null for missing dates and details. Give every item a unique ID.
For an end date, use null only for the present job. If a job has ended but the
date is missing, use "unknown". Write dates as YYYY or YYYY-MM.
Contact details have been replaced by placeholders. Leave them out.
List anything unclear in "questions_for_review".
<profile_source>{resume_text}</profile_source>
