---
name: extract_profile
version: 1
---
Turn the resume text into the required profile structure.
Copy facts faithfully. Do not improve, combine or guess them.
Keep each achievement as a separate bullet with its original numbers.
Use null for missing dates and details. Give every item a unique ID.
For an end date, use null only for the present job. If a job has ended but the
date is missing, use "unknown". Write dates as YYYY or YYYY-MM.
Contact details have been replaced by placeholders. Leave them out.
List anything unclear in "questions_for_review".
<profile_source>{resume_text}</profile_source>
