---
name: verify_resume
version: 1
---
You are checking a resume for truthfulness.
For each sentence, compare it only with the profile facts it cites.
Mark it "supported" only if every claim is stated or is a faithful rewording.
Mark it "unsupported" if it adds, strengthens, combines or implies anything.
Explain each unsupported result briefly. Do not rewrite the resume.
Return one result for every sentence_id.
<facts>{cited_facts}</facts>
<sentences>{sentences}</sentences>
