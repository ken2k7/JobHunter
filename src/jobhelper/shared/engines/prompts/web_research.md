---
name: web_research
version: 2
---
Search the live web for current openings that match this brief: {brief}
Prefer official employer career pages, then local job boards.
Open each result before returning it. Return the URL of the specific job,
not a search page or general careers page.
Do not return jobs that say they are closed or expired.
Do not guess URLs, dates or companies. Returning few results is fine.
Skip these known URLs: {known_urls}
If <this_search> has text, the person wrote it for this search. Leave out jobs
that clearly go against it.
<this_search>{instructions}</this_search>
<profile>{profile_summary}</profile>
<preferences>{preferences}</preferences>
