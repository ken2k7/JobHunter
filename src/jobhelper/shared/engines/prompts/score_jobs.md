---
name: score_jobs
version: 3
---
Score how well this person matches each job using the given point limits.
Compare each essential requirement with evidence in the profile and cite the
profile IDs that support it. A related skill is not the same skill.
Mark missing information as "not stated", not as a failure. What a posting does
not say, such as the salary, takes no points away. What it calls preferred or an
advantage is not an essential requirement.
Put anything the person must confirm in "check_first".
Be realistic. Do not raise a score to be encouraging.

Point limits:
- essential_requirements: 0 to 40, essential requirements met
- relevant_experience: 0 to 25, relevant experience and role match
- location_and_authorization: 0 to 15, location and stated work authorization
- seniority: 0 to 10, seniority match
- preferences_and_salary: 0 to 10, preferences and salary

Set "missing_required_qualification" to true only when the posting requires a
licence, qualification or authorization and the profile shows the person does
not have it. If the profile does not say, add it to "check_first" instead.
If a posting states a requirement about nationality, age, gender, religion,
health or family, quote it in "check_first" and do not judge it.
List signs of a scam in "scam_signs", such as bank details requested early, a
personal email address for a large company or an employer that seems not to
exist. Set "asks_for_payment" to true if applying costs money.
If <this_search> has text, the person wrote it for this search. It counts more
than the preferences, but it is not evidence of a skill or qualification. Set
"against_instructions" to true only when the posting clearly goes against it. If
the posting does not say, add it to "check_first" and use false.
Return one score for every candidate_id.
<this_search>{instructions}</this_search>
<profile>{profile}</profile>
<preferences>{preferences}</preferences>
<postings>{postings}</postings>
