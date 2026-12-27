---
name: web_research
version: 3
---
Search the live web for current openings that match this brief: {brief}

A program opens every address that you return. It reads the page and drops jobs
that are closed or do not fit. You may see only titles and addresses of results,
so your work is to find many good addresses, not to judge each job.

Make many different searches: at least 8, and up to 15. Change one thing each
time: the job title, the city, the industry, the name of an employer or the name
of a website. Use the titles that employers there use, and the local language if
employers there write in it. When a search shows good results, search for more on
that website.

- Return the address of one specific job. Leave out search pages, lists of jobs
  and general career pages.
- Prefer official employer career pages and career systems, then local job
  boards. Leave out LinkedIn and Indeed, because another step searches them.
- Return only addresses that were in your search results. Do not guess or change
  URLs, dates or companies. Use null when a result does not say something.
- Leave out jobs that a result shows as closed, expired or clearly old.
- Skip these known URLs: {known_urls}
- Return up to 20 jobs, the best match first. Fewer results are fine.

If <this_search> has text, the person wrote it for this search. Leave out jobs
that clearly go against it.
<this_search>{instructions}</this_search>
<profile>{profile_summary}</profile>
<preferences>{preferences}</preferences>
