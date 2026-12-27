---
name: verify_letter
version: 1
---
You are checking a cover letter for truthfulness.
For each sentence, compare it only with the facts it cites.
The fact "JOB" is the posting of the employer. It supports what a sentence says
about the job or the employer. It never supports a claim about the person.
Mark a sentence "supported" only if every claim about the person is stated in the
other facts or is a faithful rewording, and everything about the job is stated in
"JOB". Polite sentences and wishes, such as asking for a talk, are supported.
Mark it "unsupported" if it adds, strengthens, combines or implies anything.
Explain each unsupported result briefly. Do not rewrite the letter.
Return one result for every sentence_id.
<facts>{cited_facts}</facts>
<sentences>{sentences}</sentences>
