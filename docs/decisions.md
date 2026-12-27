# Decisions and checks

Changes from SPEC.md and results of the checks listed in its Section 26. Newest last.

## 2026-12-24: tool versions

| Item | Used | Reason |
|---|---|---|
| Python | 3.15 (`>=3.12,<3.16`) | Newest version that every dependency supports. `pythonnet` and PyInstaller both stop before 3.16 |
| tenacity | 9.1.4, not 9.2.1 | `google-genai` 3.12.0 requires a version below 9.2 |
| TypeScript | 5.9, not 7.1 | `typescript-eslint` 8.77 needs a version below 6.1 and `openapi-typescript` 7.13 needs 5.x |

Every other library in Section 5.2 resolved to the listed version.

## 2026-12-24: development computer

Section 3 expects Windows 11. This part of the build was done on macOS. Windows-only
behaviour is kept behind small functions, and is untested until the Windows checks run in
GitHub Actions or on a Windows laptop.

## 2026-12-24: known problem in Pillow

CVE-2026-137940 affects every Pillow version up to 13.0.0 and has no fix yet. It crashes
`ImageMath` on a crafted TIFF. Job Helper accepts only PNG, JPEG and WebP and never uses
`ImageMath`; the linter now rejects that import. The dependency check ignores this one
entry. Remove the exception when a fixed Pillow is released.

## 2026-12-24: additions to the data contracts

| Addition | Reason |
|---|---|
| `canonical_url` on the final job | The database needs it (Section 10.2) but Section 9.7 leaves it out |
| `error_code` in the status file | The `requests` table stores one, and the app chooses its message from it |
| `"unknown"` as an end date | `end: null` means the present job, so a missing end date needs its own value |
| `result: "repackage"` in an acknowledgement | Section 20 asks the worker to package an invalid ZIP again |
| One `jobs/job_NN.json` file per job, listed in `batch.json` | Section 9.10 describes only the summary part of the ZIP |

## 2026-12-24: mock engine and prompts

- Section 12.2 picks saved answers by a hash of the input. Sample dates move with today's
  date, so that hash would change daily. The mock matches the job or person named in the
  input instead.
- Section 14.2 retries only the failing resume lines. That needs its own small prompt,
  `fix_lines`, which is not listed in Section 13.
- `extract_profile` also explains `"unknown"` end dates, and `score_jobs` states the point
  limits from Section 11.7 and the scam checks, so each prompt is complete on its own.
- The saved answer for the hostile sample posting obeys the hostile text on purpose. Every
  mock batch therefore shows that the truth checks remove invented claims.

## 2026-12-24: job boards

- JobSpy returns LinkedIn jobs without their text unless it is asked to open each one. The
  text is needed for tailoring, so `linkedin_descriptions` is on by default. The Helper can
  turn it off in worker settings to send fewer requests.
- To check in live testing: how many requests each board accepts, and each board's terms.

## 2026-12-24: career-site adapters

Section 11.3 asks for each address to be confirmed. These were compared with the providers'
public documentation on 2026-12-24. No real company page was opened.

| Adapter | Default | What was found |
|---|---|---|
| `greenhouse` | on | Documented. The list has no posting date; `updated_at` is not used as one |
| `lever` | on | Documented, with a separate European address. It gives no dates |
| `ashby` | on | Documented. It gives no job ID |
| `recruitee` | on | Documented, but the page says "work in progress" |
| `workable` | on | `www.workable.com/api/accounts/{account}` is documented. The widget feed named in the spec is not, so it is not used |
| `smartrecruiters` | off | Documented, but it does not say whether a key is needed |
| `workday` | off | No public documentation was looked for or found. Written from memory |
| `oracle` | off | The same as Workday |
| `successfactors` | off | The same as Workday |
| `generic` | on | Uses schema.org data, the sitemap and links, so there is no address to confirm |

Before switching one on, the Helper checks it against a real public page in live testing.
A company that uses a switched-off system is shown as "needs manual check".

## 2026-12-24: web research and time

- Section 22 names no commit for Section 11.4 (web research). It is part of the career-site
  commit.
- Searching may use half of the batch time and checking pages up to 65%. Without this, slow
  websites could use all 90 minutes and leave nothing finished.

## 2026-12-24: repeats

- Before titles are compared, the job's own city and words such as "urgent" are removed, so
  "Supervisor - Doha" equals "Supervisor". Titles with different numbers or grades, and jobs
  with different IDs on the same website, are never merged.
- Section 11.5 puts the employer's job ID in the fingerprint. The same job on a job board has
  no such ID. If a later batch finds only the board's copy, Dad could see that job again.
  Repeats inside one batch are merged first, which covers the usual case.

## 2026-12-24: opening and checking pages

- `robots.txt` is read with Python's own parser, which follows RFC 9309 in 3.14 and 3.15. A
  missing file allows everything. A refused or broken one allows nothing.
- **Expected effect, to check in live testing:** large job boards often forbid automatic
  visitors in `robots.txt`. A job that is only on such a board then stays "unverified", and
  Section 11.6 allows two of those in a batch. Jobs with a page on the employer's own website
  are not affected.
- The browser (Microsoft Edge) has no network access. The worker's own checked fetcher answers
  its requests, so scripts and redirects cannot reach private addresses. Files that belong to
  one page view are not two seconds apart, because the page would take minutes to open.
- After status 429, a website is left alone for 30 minutes.
- When copies of a job disagree, the employer's page decides. An old copy on a job board does
  not close a job that the employer still shows.
- A job that only the AI suggested is dropped unless its page opens and shows that job. The
  page, not the AI, gives its title and company.

## 2026-12-24: scores and company notes

- Three AI calls for each job in the batch are kept back while scoring, so that resumes can
  still be written. With many results, the least likely jobs may not be scored. The summary
  then says how many.
- A requirement that the AI calls "met" without naming a real profile line is moved to
  "check first".
- The scam checks in code need a clear demand for money before they drop a job. "We never ask
  for a fee" does not count. An email address that does not belong to the company gives only
  a warning, because recruiters and small companies use other addresses.
- The worker opens the source pages of the company notes. If none exists, the notes say that
  no reliable information was found. This stops invented links from reaching Dad.
- When a company is known from the last 30 days, the AI still writes the note about the
  position, without searching the web.

## 2026-12-24: truth checks

- `src/jobhelper/shared/truth.py` holds the checks, because both laptops run them. The AI
  check can refuse more lines. It can never allow a line that the code refused.
- Added to the spec's table: words that claim more than the facts ("led", "increased",
  "senior", "certified"), "helped" that disappears, changed periods ("in one month" for "in
  one year") and swapped numbers. Section 21.1 asks for "stronger duties" and "new titles".
- The word lists are strict on purpose. A good rewording is sometimes refused, and then Dad's
  own words are used.
- Code cannot judge meaning. "A team of 18 pilots" for "a team of 18" passes the code and
  depends on the separate AI check.
- If the separate AI check cannot run, every changed line goes back to Dad's own words.
- Limits that the spec leaves open: four summary sentences, 120 characters for the headline
  and 240 for other lines.
- A sentence that already matches the profile word for word is not sent to the AI check.

## 2026-12-24: finishing a batch

- A batch is `partial` when a source, a page check, a company note or a resume did not finish.
  It is `failed` only when there is no job to show because a limit was reached, no website
  answered, or no job could be scored.
- A finished search where nothing fits is `ready` with no jobs. The summary says so, and the
  results of the company checks still reach Dad's app.
- `counts.removed` adds up the reasons from cleaning, page checks and scoring. "Found" minus
  all of them equals "selected".
- `jobhelper-worker --engine mock --sample-batch` is for development. It sends the fictional
  person's search, answers it and prints the result. It refuses every real engine.

## 2026-12-25: local API

- Each route is added with the feature that needs it, so the list in Section 16 grows with
  the plan. Tests read the list of routes, so a new route without the token check fails.
- The window receives the token after "#" in its first address. Browsers never send that part
  to a server. The interface removes it from the address and sends it as a header.
- `GET /events` is read with `fetch`, because `EventSource` cannot send a header. Events only
  name what changed. They never hold private data.
- `config.toml` holds only the files folder, which is needed before the database opens. All
  settings that can be changed inside the app are in the database.
- `PUT /settings` changes only the fields that it receives.
- Sample data has its own folder, `JobHelperSample`, so it can never mix with real records.
- The types for the interface come from `ui/src/api/openapi.json`. After changing a route,
  run `npm --prefix ui run api`.

## 2026-12-25: desktop window

- A second start of the app sends the job number to the first one with its own token. That
  token is in a file on this laptop and can only show a job. It cannot read any data.
- Any website can use a `jobhelper://` link. When a link is given, every other command-line
  option is ignored, and only `jobhelper://job/<number>` is understood.
- The app tells the interface to change screens through live events, not by running
  JavaScript in the window. The Content Security Policy would stop pywebview's way of doing it.
- WebView2 is required. pywebview would otherwise use Internet Explorer without a warning.
- Standalone mode uses its own exchange folder and never saves it, so Dad's normal setting
  stays as it was.
- pywebview turns off the normal right-click menu, so Copy and Paste need the keyboard in
  version 1. To check with Dad at STOP B.
- Checked on macOS with the real window on 2026-12-25. Windows 11 is still untested,
  including several monitors, 200% scaling and bringing the window to the front.

## 2026-12-25: design system and layout

- The menu moves to the top when less than 48 rem is available. Rem units follow the text
  size, so very large text and a narrow window use the same rule.
- Dialogs from Radix add one small style to stop the page behind them from scrolling. The
  security policy allows it with a value that changes at every start, not with
  `unsafe-inline`.
- Contrast of the text and background pairs in use is calculated in `ui/src/tokens.test.ts`.
- New development packages: `@testing-library/user-event` for real keyboard tests and
  `axe-core` for accessibility checks. `get-nonce` was already installed through Radix.
- Checked at 480 x 320 with Extra large text, which equals the smallest window at 200%.

## 2026-12-25: profile and first setup

- The resume text is saved in Dad's database after it is read, so the preview does not depend
  on the original file. It never leaves the laptop in that form.
- `POST /profile/extract` needs the hash of the text that Dad read. If his contact details or
  resume changed since then, nothing is sent and he reads the new text first.
- Contact details have a save button instead of saving by themselves, because the privacy
  guard searches for exactly these values. An email or phone number that is not complete is
  refused, because it would protect nothing.
- Added `DELETE /profile/draft` ("Undo all changes"). Without it, a wrong edit of an approved
  profile could not be taken back. It works only while an approved profile exists.
- Added `POST /settings/exchange-folder`. It opens the Windows folder dialog. The interface
  can never send a path.
- Cancelling takes effect on Dad's laptop at once, also when the other laptop is off. A result
  that arrives later is ignored.
- After a request fails or is cancelled, the app also writes an acknowledgement, so both sides
  can delete the files after 14 days.
- A result that cannot be opened must stay that way for 2 minutes before the app asks for it
  again, because a sync program may still be writing it. After 20 minutes the request fails.
- Neither laptop creates the shared folder itself. An empty new folder would hide that the
  real one has moved.
- Old `.doc` files and scans are refused with a sentence that says what to do.
- Until commit 36, setup has no key field for AI chat.

## 2026-12-26: preferences and companies

- Preferences save by themselves, but only when there is at least one job title and one
  country. An incomplete form keeps the last complete one.
- Contact details in preferences or in a company name are refused when Dad saves them, not
  later in the middle of a search.
- Two spellings of a company name ("SAMPLE  Stores.") count as the same company.
- A list from the AI only adds new companies. It never changes or turns on a company that is
  already in the list. A removed company can be found again, so the app suggests turning it
  off instead.
- When the careers address of a company changes, the saved career system and the last check
  result are cleared, because they belong to the old page.
- "The job must mention", "Leave out jobs that mention", the age of postings and the number of
  jobs are under "More choices", so the form stays short.
- Autosave keeps a change that could not be saved. "Try again", "Approve" and leaving the
  screen send it again. Before this, the change was lost after a failed save.

## 2026-12-26: searches

- A search gets its number for the day when it starts. A cancelled or failed search keeps its
  number, so the first folder of a day can be "Batch 02".
- "New" means new to Dad: the import skips a job if its fingerprint, or its address from an
  earlier search, is already saved. The old job keeps its status and notes.
- An old address that looks like a contact detail is not sent with the known jobs, because the
  privacy guard would stop every later search. The import still recognizes that job.
- "I left out weaker matches" is only said when that is true. Otherwise the message is
  "8 new jobs are ready.", also when Dad asked for more.
- The app shows the Windows notification while it is open. If it was closed, the result is
  imported at the next start and the jobs screen says it (Section 17.8, last point).
- The notification uses the Windows toolkit that pywebview already loads, so no new library is
  needed. It could not be tried on the development computer, which is a Mac.
- The message about the last search stays until Dad closes it, also after a restart.
- "Look around with sample jobs" opens a second window (`--look-around`) with its own data
  folder. Sample jobs never enter Dad's own database.
- `POST /requests/{id}/retry` uses today's profile and preferences. For a resume it is refused,
  because Dad has to read the text again before it is sent.

## 2026-12-26: jobs table and statuses

- The default order is To apply and Applying first, then Strong, Good and Stretch, then the
  newest search, then the score. A press on a heading sorts by it, a second press turns the
  order around and a third press goes back to the default order.
- Rows keep their places while Dad changes a status. The order is right again the next time the
  list is read, so a job never jumps away under the mouse.
- The filters are part of the address. They are still there after a job was open.
- Each change sends the version (`updated_at`, with microseconds) that Dad saw. If the job was
  changed somewhere else, for example in Excel, nothing is overwritten: Dad sees a message and
  the newest version.
- Undo puts back the status and the applied date. The history shows both changes.
- In the status list of a row, arrow keys and letters open the list first. On Windows they would
  otherwise save every status on the way.
- Notes saved within ten minutes are one line in the history.
- Statuses that Dad made can be archived and used again, but not deleted, also when no job has
  them. Section 10.3 lists no delete for Dad, and an archived status does no harm.
- The colors of a status can be chosen from the pairs in Section 10.3. Two built-in statuses
  share grey, so there are seven pairs.
- Until the later commits, "Ask about this job" says that chat isn't connected, and "Open resume"
  and "Show folder" say that the files have not been made yet.

## 2026-12-26: job details

- In a wide window the list stays beside the details and becomes narrower, so Dad can go from job
  to job. "Wide" depends on the text size: the normal window (1280 pixels) with large text is
  wide, and with extra large text the details replace the list.
- "Show folder" and "Application details" are buttons in the details too, because every action
  must work from both the details and the menu.
- "Did you finish this application?" comes when the window gets the focus back after the posting
  was opened, once for each time, and only while the status is Applying. After a restart of the
  app it is not asked.
- If a job was changed in Excel and Dad changes another part of it in the app, both changes are
  kept. If both changed the note, Dad sees both and chooses. A status or date that was changed in
  both places shows the newest version first.
- A click on the original link in "Job posting" counts as opening the posting, like the main
  button. The links under "Where this comes from" are not recorded.
- "Resume changes", "Open resume", "Show folder" and "Copy resume file location" say that the
  files have not been made yet. They get their content with the Word files (commits 27 to 29).
- The company list uses the clock of the app like all other parts. Before this, a check result of
  a company could be lost in a test when a second passed at the wrong moment.

## 2026-12-26: Word resumes

- `pywin32` is new. It is the usual way to use Microsoft Word from Python, and only Windows
  installs it. The app needs it to count pages and to make PDFs (Section 14.3). Without Word, the
  limits for points apply and the PDF button is hidden.
- Each task starts a Word of its own without a window and closes it again, so documents that Dad
  has open are not touched. A Word that does not answer within a minute is not used again until
  the next start. This could only be tested with a pretend Word, because the development computer
  is a Mac.
- If a resume is longer than two pages, the last point of the oldest job goes first. Every job
  keeps at least one point. The shorter version is also saved in the database, so the list of
  changes will match the file.
- The template is made by `scripts/build_template.py`. It can also be edited in Word. All headings,
  including the name, are 11.5 to 14 pt as in Section 14.3.
- Each job has two lines: the title, and then the employer, place and dates. Tables or tabs for
  dates at the right side are often read in the wrong order by applicant systems.
- Every point ends with a full stop, because profile facts often have none and rewritten ones do.
- A date that is not known is left out: "Started May 2016" or "Until April 2016".
- The street address is on the resume if Dad saved one. The setup page says so.
- The truth checks run again before the first file is written, now with the contact details too.
  A line that fails becomes Dad's own text. The search then shows a message, and the corrected
  resume replaces the wrong one in the database.
- Paths are saved without the main folder. If Windows moves Documents into OneDrive, the files are
  still found.
- A file name is saved before the file is written, so a restart in the middle goes on with the same
  name. A file that exists is never replaced. A full disk or a missing folder is tried again every
  minute, and any other problem at the next start.
- The notification comes after the files are made. The jobs are on the screen before that.
- `Posting.txt` from Section 7.1 is in no numbered step, so it comes with the folders.
- "Open as PDF" uses the resume as it is now, with Dad's own changes. A PDF of an older version
  stays, and the new one gets " (2)". PDFs are not in the `files` table, whose kinds in Section 10.2
  do not include them.
- Resumes that exist keep the contact details that they were made with.

## 2026-12-26: Notes and resume changes

- The app finds the changes itself, from the saved resume and the profile of that search. So the
  screen, `Notes.docx` and the resume file always show the same words.
- A reason of the AI is shown only beside the change that it talks about. If it fits an unchanged
  line better, or no line, it is not shown.
- If there are more than eight changes, the ones with a reason and the ones at the top stay.
- "What may be missing" has no heading of its own in Section 14.5. In the notes it is under "Check
  before applying".
- Without Word, the number of lines is estimated to keep the notes on one page. Only the list of
  changes and the sources can get shorter.
- `Batch summary.docx` is made after the files of all jobs, because the truth checks can add a
  message to it. A search without jobs has no folder and no summary file.
- Both files use the styles of the resume template, so there is one design to change.

## 2026-12-26: Batches and files

- The list on the left shows every search, also one without jobs. Only the chosen one shows the
  folders inside it, so a long history stays easy to read.
- The app looks at the disk again each time the screen opens and each time Dad comes back to the
  window, because he can move files in Windows at any time.
- "Create it again" is offered for a missing file. The server also accepts it for a file that Dad
  has edited: that file stays, and the new one gets " v2" (Section 7.3).
- PDFs are not in this list, because the database does not know them (see "Word resumes").

## 2026-12-26: Excel tracker

- The file is changed in place. Dad's order, column widths, extra columns, extra rows and extra
  sheets stay. New jobs are added at the bottom.
- Only text goes into the sheet, never a formula. Links longer than 2,079 letters are shown as
  text, because Excel would call the file damaged.
- When both sides changed the status, the history shows the word from Excel first, and then that
  the app kept its own.
- When both sides changed the note and one of them is empty, the other one stays.
- An empty status cell is filled again. A status longer than 30 letters is not offered as a new
  one; it only goes into the history.
- A row of a job that was deleted in the app is removed. Other rows without a known Job ID are
  Dad's own.
- A file that cannot be read is looked at twice, ten seconds apart, because Excel may still be
  saving it. Then it is renamed and a new one is made. This also happens when a column of the app
  or its header is gone, or when cells in the table were merged.
- `GET /excel`, `POST /excel/open` and `POST /excel/statuses` are new. Section 16 has no address
  for the messages and the question of Section 15.
- Charts and pictures that Dad adds to this file are lost at the next update. The library that
  writes the file cannot keep them.

## 2026-12-26: Chat window

- At most 40,000 letters (about 10,000 tokens) go into one question. A posting can use 16,000 and
  the profile 8,000 of them. A longer posting keeps the paragraphs about requirements, duties and
  applying first.
- Dad's own details become placeholders and are filled in again in the answer. A phone number or
  email address of somebody else, for example a recruiter in a note, becomes "(a phone number)" or
  "(an email address)". With the same placeholder, the answer would show Dad's own number.
- Text that looks like a password, payment card or ID number is stopped before it is saved or sent.
  Dad can change it, or send it anyway, because an order number can look the same.
- Pictures are made smaller on this laptop and never saved. "Try again" uses the picture only while
  the window is open.
- The answer to a stopped or failed question is saved as far as it arrived.
- `POST /windows/chat/on-top` is new, for the "Keep on top" switch. Section 16 has no address for it.
- A chat window gets no live events. A browser keeps only six connections to one address, and six
  open windows would block the app.
- All chat windows close together with the main window.
- `GET /session` also says if the chat is connected and if the app has its own windows.

## 2026-12-26: Spending guard

- Prices were checked on 2026-12-26 on Google's pricing page. The page gives the prices of Section
  12.5 for both models. Thinking counts as output.
- The highest possible cost is saved before a call, and the real use replaces it afterwards. When
  the app stops in the middle, the higher amount stays.
- Checking the limit and saving the estimate are one step in the database, so two chat windows
  cannot both use the last money of a month.
- A model without a price in `config.toml` is refused, because the limit could not be kept.
- The chat counts as stopped when a short question no longer fits, not only at exactly 20 QAR.
- Limits, the free-tier switch and the model can be changed in Settings > AI chat > For Helper. The
  app asks before it saves them.
- Both programs read model names and prices from `config/app.default.toml`. The limit of the worker
  is 0 QAR in `config/worker.default.toml`.

## 2026-12-26: Codex engine

- The option list of Section 12.3 was accepted by Codex CLI 0.180.0 without a sign-in. Only the
  optional `--model` and `--effort` were added. A successful answer still needs the Helper's login.
- A Codex that is signed in with an API key counts as not signed in, because that could cost money.
- Without internet, Codex keeps trying. So a missing connection can look like a timeout.
- "Not installed" is also shown when Node.js is missing or when Codex is too old for these options.
- If `codex` is a `.cmd` file, folder names with `& | < > ^ % "` are refused.

## 2026-12-26: Gemini engine

- A research task first tries search and the answer structure in one call. If Google refuses that,
  the engine makes one search call and one call that puts the result into the structure.
- Google charges for every search query and does not let the app limit them. So each research call
  reserves, and counts, at least ten searches. The real cost can be lower.
- Chat answers get 2,048 more tokens than the visible limit, because Gemini counts its thinking as
  output. Without them a short answer could stay empty.
- The connection test only lists the models of a key, which costs nothing.
- Google's free tier has no search (checked on 2026-12-26). So the free tier is enough for the chat,
  but not for Gemini as the backup research engine.

## 2026-12-26: Worker window

- The Helper's laptop can also be a Mac. The worker runs there with a normal window. The icon beside
  the clock and "Start with Windows" exist only on Windows.
- When Sample data is on and a shared folder is chosen, requests from Dad's app wait for "Start
  now". So Dad does not get made-up jobs by accident.
- Saved work of Sample data and of a real engine is never mixed. After a change between them, the
  request starts again from the beginning.
- A request that has begun goes on after a restart, also when "Automatically run requests" is off.
- Only one worker runs for each data folder.
- Settings that are changed in the window are written to `config.toml` without its old comments.
- The page of the window gets all its data from Python. It has no web server and no `eval`.
- Without Edge, the worker uses Chrome. Without both, pages that need JavaScript are marked for a
  manual check.
- Gemini starts only with a saved key and a monthly limit above 0 QAR. Its use is kept in
  `usage.json`. If that file is damaged, paid calls stop instead of starting again from zero.

## 2026-12-26: Setup and connection checks

- Both programs have a `doctor` command: `jobhelper doctor` and `jobhelper-worker doctor`. Each line
  says what is right or how to fix it. The app only looks; nothing is changed or sent.
- `POST /settings/test-connections` can test only the folder or only the chat, so the folder test
  does not wait for Google. `DELETE /settings/gemini-key` was added, because Section 19.5 needs it.
- The test asks Google only for the list of models, which is free. If the chosen model is gone, the
  app shows the models that the key can use and whose price it knows.
- The key form says what Google's free service may do with the text (checked on 2026-12-26). The
  Helper chooses the tier under For Helper.
- Sample data never reads, saves or removes the real key.
- With sample data the chat answers with sample text, so no key form is shown.

## 2026-12-26: Recovery and deleting data

- If the records can't be read at the start, the app looks for the newest backup that passes a full
  check, says its time and asks before it uses it. The damaged file is kept beside it.
- A full disk or a blocked file is never called damage, because an older backup would then lose
  Dad's newest work.
- After a repair, the old Excel file is kept beside the new one and is not read. Its job numbers
  could belong to other jobs after the next search.
- Below 300 MB of free space, new searches and new files wait until 500 MB are free. Small changes
  still work.
- Deleting one job shows every file in its folder first, also files that Dad put there. The files go
  to the Recycle Bin before the record is removed. If one is open, nothing changes.
- "Delete all" runs after the app has closed, because Windows does not delete files in use. Only
  files that this app made are removed from Documents. Anything that could not be removed is named.
- For a search that is still running, a cancel file stays in the shared folder. It has no personal
  data, and the Helper's laptop removes it within 14 days.
- The problem report is a text file that Dad can read before he sends it. It has counts, codes and
  the newest log lines, without names, paths, jobs, notes or chats.

## 2026-12-26: End-to-end and accessibility tests

- `tests/e2e` starts the real programs and uses them in Edge (Chrome on a Mac). The browser can only
  reach this computer. The tests need `npm --prefix ui run build` first and are skipped without it,
  except in GitHub Actions.
- One test runs Dad's app and the worker as two programs that share only a folder, and checks that
  no contact detail is in that folder.
- Every screen is checked with axe (WCAG 2.2 AA) at 100%, 150% and 200% scale on a 1366 x 768 screen
  with Extra large text. The main flow is also done with only the keyboard.
- Still to check by hand: Windows Narrator, and the windows of the installed programs.

## 2026-12-26: Installers

- Dad's laptop has Windows 10. The installers support version 1809 and newer. If WebView2 is missing,
  the installer gets it from Microsoft, which needs the internet once.
- Both programs are installed for one user in `%LOCALAPPDATA%\Programs`. No administrator is needed.
- Removing a program keeps Dad's records, files and saved key. The question before it says so, and
  names "Delete data" in Settings for everything else.
- The installers are not signed, because a certificate costs money each year. Windows SmartScreen
  therefore shows a warning, which `docs/setup-dad.md` explains. `SHA256SUMS.txt` is beside them.
- `packaging/build.ps1` builds both on Windows. GitHub Actions runs it for version tags and by hand,
  then `packaging/test-installers.ps1` installs, uses, updates and removes both programs.
- `doctor` now also checks that no part of the program is missing.
- Standalone mode is not in the installed program, because it needs the worker's libraries.

## 2026-12-26: public repository

SPEC.md Section 3 asks for a private repository. The Helper chose to keep it public. It has code and
made-up sample data only. Before the first push, the whole history was searched for keys, real names
and local paths. GitHub Actions repeats the search for keys on every push.

## 2026-12-26: Python 3.14 instead of 3.15

On Windows, some libraries for Python 3.15 need `python3t.dll`. PyInstaller 6.22 does not package it, and
it is missing in the Python of GitHub Actions, so the installed worker could not load JobSpy. With
Python 3.14, the same library versions use the older `python3.dll`, which is packaged correctly. The
project now develops, tests and ships with 3.14 (`.python-version`). The code also works with 3.15.

## 2026-12-26: everything on one laptop

The Helper does not want a shared folder and wants searches to work without the second laptop. So
there is a third installer, `JobHelper-OneLaptop-Setup`. This changes D2 and D5 of SPEC.md for people
who choose it. The two separate installers stay as they were.

- The Helper decided to sign in to their own ChatGPT account on Dad's laptop, after hearing the risks:
  the terms for the account, and that others who use the laptop can use it. The app never sees the
  sign-in. It belongs to Codex, as before.
- The worker stays a program of its own beside the app (`worker\JobHelperWorker.exe`), so a search goes
  on after Dad closes the window. Dad's program still contains no searching and no Codex.
- The app starts the worker without a window, with an exchange folder in its own data. The protocol
  and the privacy check before every request are the same as with two laptops.
- `--beside-app FOLDER` gives the worker that folder, and Codex if no AI was chosen yet. `--quit` stops
  it without a question. Setup, removing and "Delete all data" use it. "Delete all data" also deletes the
  settings and working copies of the worker.
- `jobhelper --one-laptop` does the same from the source code, for tests and for a Mac.
- In this mode, the setup has no step for the folder, and no text speaks of another laptop.
- The worker also reads the newest PATH of Windows, so it finds Codex without a restart.

## 2026-12-26: a lost note

The complete flow failed once on Windows: the note was missing in Excel. A test then showed that a short
refusal by Windows, right after the file was written, made the app forget what it had written. The old
empty cell then looked like a change by Dad, and his new note and status in the app were undone. Now
the app remembers the content of the file first, and an empty cell deletes a note only when the app
knows that the note was in the file. It is not proven that this was the reason for the failed run.

## 2026-12-27: Claude does the searching on Dad's laptop

SPEC.md D1 said that the app never uses Claude at runtime. The Helper dropped that rule and wants Dad
to use a Claude Pro plan of his own. This changes D1, D2 and D3 for the installer with everything on
one laptop. Codex and Gemini stay as they were for two laptops.

- The app starts Anthropic's own Claude Code (`claude -p`) as a separate program, as it did with Codex.
  Dad signs in on Anthropic's page. The app never sees, reads or keeps that sign-in.
- It never uses an API key. Every setting that could move the use to a paid account is removed before
  Claude Code starts, and a sign-in with a key is refused.
- Claude gets no tool that can touch the laptop. Only searches may use web search, which runs at
  Anthropic. The privacy check before each request and all checks of facts are the same as before.
- One button, **Connect Claude**, does everything: it installs Claude Code with Anthropic's installer
  if it is missing, opens the sign-in page, and asks one tiny question to prove that it works.
- The chat about a job uses the same plan, so the setup has no step for a Gemini key.
- When the limit of the plan is reached, a search pauses and goes on by itself. When Claude asks for a
  new sign-in, the app says so on every screen and the same button repairs it.
- The app runs `claude update` once a week while no search runs, because Claude Code updates itself only
  in a terminal.
- The model is `sonnet`. The largest model would use up a Pro plan much faster.
- Each person who uses the app needs a plan of their own. Anthropic's terms do not allow sharing one,
  and do not allow an app to handle the sign-in for other people.

## 2026-12-27: what was tested before the first real search

These trials used the published version 0.9.0 and Anthropic's own Claude Code. Nobody signed in, and a
pretend Claude server on the same computer gave the sample answers.

- The public download was installed on Windows Server 2022, which is close to Windows 10. It had no Git
  and no `winget`. Claude Code was installed and Claude's sign-in page opened in under 30 seconds.
- Reading a resume, finding companies and a whole search with its resumes went through the real Claude
  Code on Windows and on a Mac: 31 questions, and every answer had the right form.
- Not tested: a real sign-in, answers from the real Claude, real job websites, the limits of a Pro plan,
  and Windows 10 itself. Steps 41 and 42 of SPEC.md Section 22 wait for the first real search.

## 2026-12-27: instructions for one search

The Helper asked that Dad can say what he wants from a single search, such as jobs in Germany. SPEC.md
only had saved preferences, which count for every search. This changes Sections 4.4, 9.5 and 11.1.

- **Find new jobs** now first asks "Anything special this time?". The field can stay empty.
- The words go through the same privacy check as everything else that is sent. They are saved with the
  search, shown in **Batches and files**, and used again when a failed search is started again.
- One extra AI question turns them into preferences for this search. Without it, the location check
  would remove every job in a country that is not in Dad's saved list. If that question fails, the
  countries that he names are still found.
- Scoring says whether a posting clearly goes against the instructions. Code then drops the job. When a
  posting does not say, the job stays and the point is listed under what to check first.
- The step that writes resumes does not get the instructions, so a wish can never become a claim.
- Two laptops need the same version, because an older worker does not know the new field.

## 2026-12-27: new resumes keep the look of Dad's own file

SPEC.md had one template for every resume. The Helper asked that new resumes keep the look of Dad's own
one, because it is good. This changes Section 14.3.

- Each new resume is a copy of the Word file that Dad added. The app finds the facts of his approved
  profile in it by their words and replaces only the headline, the summary, the points of each job and the
  order of skills that stand in one line. Fonts, colours, tables, photo, headers and all other sections stay.
- Nothing about this is asked from the AI, and the file never leaves the laptop. The truth checks are the
  same as before, and they run before the file is written.
- A point in the file that is not in the approved profile is left out. Dad may have deleted it because it
  was wrong.
- When the file and the profile disagree about a job, a date, an email address or a phone number, the app
  uses its own template. A resume with an old mistake is worse than one with another look. **My profile**
  says what to correct.
- After writing, the file is read again. Every new point and every job must be in it, or the template of
  the app is used.
- A PDF cannot be changed in this way. It still works for the profile.
- Tested with seven invented resumes: simple, two columns with a photo, typed bullets, one paragraph for
  each job, sentences without points, tables with lines, and text boxes. Not tested: Dad's real file.

## 2026-12-27: more good matches in each search

Asked by the Helper after the first real search on Windows: a search for up to 10 jobs should bring at
least 5 or 6 good ones. This changes Sections 11.1 to 11.7, 11.10 and 13 and adds Section 11.11. No score
is raised for it, and no truth or privacy check changed.

**Why so few came back** (found in the code; the files of that search were not opened)

- LinkedIn forbids automatic visits to its pages and Indeed usually refuses them, so almost every job from
  there was "unverified". Section 11.6 kept only two such jobs, and only with 75 points or more. Good jobs with 60 to
  74 points were always lost.
- Each board stopped at 150 jobs, and the first six searches used them up. The other titles and places of
  the plan were never searched.
- Bayt lists jobs without their text. Jobs without text were dropped.
- Web research told Claude to open each page. It cannot: its search only gives titles and addresses.

**What changed**

- A job that a job board showed in this same search now follows the usual limits. It stays "unverified",
  its evidence names the board, and the line "Check this job is still open." stays first. Jobs that neither
  have an open page nor stand on a board keep the strict rule.
- Each board's 150 jobs are shared evenly among all planned searches. The text of Bayt jobs is read from
  their own pages, which its `robots.txt` allows. When a board refuses, the app stops asking.
- Web research has five briefs instead of three for 10 jobs, and new instructions: many different
  searches, only addresses that were really found, and no judging. Pages are still opened by our own code.
- New stage **Looking for more good matches** (`search_again`). With fewer than 6 good jobs of 10, the AI
  plans other titles and places from what fitted and what did not. This happens at most twice.
- Up to 100 jobs are kept instead of 60. They are compared in order, and comparing stops when enough good
  ones are found, so this costs no more of the plan. Dad reads how many were not compared.
- If a list is not full, a third good job of one company now comes before a stretch at another company.
- What a posting does not say takes no points away. The rule was in the spec, but the AI was not told so
  clearly.

**Model**

- `opus`, the largest model of a Pro plan, now plans the searches and does web research. These are about 6
  to 15 questions for each search and decide what can be found. Comparing jobs uses `sonnet` with
  `high` effort. Everything else stays as it was. This replaces the earlier decision to use only `sonnet`.
- If the account cannot use `opus`, or only its limit is used up, the same question goes to `sonnet`, and
  so do all others for six hours. Claude Code does the same by itself when `opus` is too busy.
- A model or an effort in the worker settings still counts for every question.
- `fable` is never used, because it can cost money besides the plan.

**Limits**

- 180 minutes and 180 AI calls for each search, instead of 90 and 60. 65% of the time and all but 7 calls
  for each wanted job may be used to find jobs. The rest is for notes, resumes and checks.
- The settings file only holds what was changed by hand. A laptop that already has the app therefore gets
  the new limits with the update, and a limit that the Helper chose stays.
- A search that an older version began is finished without further rounds.

**Not changed, because Dad chose it:** words to leave out (anywhere in a posting), companies to avoid, work
types, the age of a posting and places.

**Not tested:** real websites, answers of the real Claude, how much of a Pro plan one search uses, and
whether Bayt accepts one more request for each job. If a search often pauses because the plan is used up,
set the model in the worker settings to `sonnet` or ask for fewer jobs at once.

## 2026-12-27: new versions with one button

SPEC.md said nothing about new versions, except that the installers are made for version tags. The Helper
asked that Dad gets them without losing settings or data. This adds Section 20.1.

- Installing a newer version over the old one already kept everything, because the installer only replaces
  the program. It also closed the worker, and the app made a backup before it changed the database. What
  was missing: Dad had to hear about a new version, download it, close the app and open it again.
- The installed app for one laptop now asks GitHub once a day for the newest release. The request has no
  name, no number and nothing else about Dad. GitHub sees the internet address, as every website does.
- Dad presses one button. The app downloads the installer, compares its checksum, lets the worker save its
  place, closes, and starts the installer. The installer waits until the app has closed, shows only its
  progress, and opens the new version.
- Version 0.10.0 does not have this button yet. The first version with it must be installed once by hand,
  over the old one.
- The checksum is published beside the installer. It finds a damaged download. It does not protect against
  somebody who takes over the GitHub account, because the installer is not signed. The account must have
  two-factor sign-in.
- Windows Smart App Control or an antivirus program can still stop a program without a signature. Then
  the old version stays, and the app says so.
- A search that is saved half-way by one version and continued by the next can find saved stages that it
  cannot read. Before, it ended as failed. Now it starts again once and uses the AI answers that it has.
- `tests/old_versions/0.10.0.sql` has the records of the sample person as version 0.10.0 wrote them. The
  test of the installers puts them into the published version 0.10.0, updates it, and compares everything.
- Not tested yet: the whole way on a real laptop, because it needs two published versions with the button.

## 2026-12-27: resumes keep every project and every point

Asked by the Helper after the first real round on Windows: new resumes lost projects and much
information "to cut down", and the list of changes did not say so exactly. This changes Sections 9.2, 9.8,
13.1, 13.7 and 14.2 to 14.4.

**Why it happened** (found in the code)

- The rules were at most 6 points for each newer job, 3 for older ones, 240 letters for each point and two
  pages. SPEC.md asked for this. Everything above it was removed.
- The profile had no place for projects, awards and other sections, so they were not known.
- The list showed at most eight changes and compared the profile and the answer of the AI. It did not look at
  the Word file. A moved line, a removed empty line or another font was never shown.

**What changed**

- There is no limit for pages, points or the length of Dad's own words. The AI returns only single changes to
  his resume: other words for a line, and what comes first. It cannot remove anything. Code compares the
  result with the profile and puts back what is missing.
- The profile has `other_sections`. A profile from before does not know them. The projects still stay in each
  resume, because the file is a copy of Dad's own. If he adds his resume once more in **My profile**, they can
  also be reworded and moved for a job.
- The list compares the two Word files line by line and shows every difference with the reason: words, order,
  something removed or new, fonts, and empty lines. Changes that belong together are one card, and spaces do
  not count, because it is not a technical comparison.
- Older jobs show what the older version had left out, with a button that puts it back.
- Tested with thousands of random resumes in many forms. Each time every line was still there, and the list
  named all differences and no others.

## 2026-12-27: a cover letter for every job

Section 25 kept cover letters for later. The Helper asked for them now. This adds Sections 13.11, 13.12, 13.14
and 14.6, the stage `write_letters`, and `cover_letter` in the result.

- The app fills in the name, the address, the phone number, the email address, the date, the company, the
  subject and the ending from what Dad confirmed. These details never go to the AI.
- Each sentence cites its facts and passes the same checks as a line of the resume. The posting can support a
  sentence about the job and never one about Dad.
- A letter with a gap to fill in is never saved.
- It costs one or two more AI questions for each job. If the plan is used up at that point, the jobs come
  without letters, and Dad can ask for a letter in the chat.
- A laptop with an older version ignores the new field. Two laptops need the same version, as before.

## 2026-12-27: chats that know everything and change the files

Section 18.2 had a limit of 20 messages and the resume as the AI wrote it. Section 25 kept the rewriting of
one resume for later. The Helper asked for chats with their own memory that can change the resume and the letter.
This changes Sections 18.2 to 18.4 and adds Section 14.7.

- Each question gets the whole posting, the exact words of both Word files as they are now, Dad's own resume,
  his profile, the list of changes, his notes and the whole chat. A usual job needs a quarter of the limit.
- When Dad asks for a change, the answer ends with a hidden order. A second question makes single changes from
  it, and the same checks as in a search decide. So a friendly answer can never change a file by itself.
- Something is removed only if Dad asked for exactly that. The AI has to copy his words, and code checks that
  he wrote them. A new fact needs his own words too. It stays with this resume and does not change the profile.
- Each change is a new file. The old one stays, **Undo** brings the words back, and what Dad changed himself
  in Word is taken over.
- Employers, titles, dates and contact details still come only from the profile.

## 2026-12-27: one chat for several resumes

Section 18.3 said that there is no general chat. The Helper asked for one place where one instruction changes
several resumes. This adds Section 18.5 and the screen **Change resumes**.

- Dad chooses up to 20 resumes and says once what to change. Each one is changed by itself with the rules
  above, so a wish can fit one resume and not another. Each has its own list of changes and its own **Undo**.
- It costs one AI question for each resume, and one more to check new words. They run one after the other, so
  that the limit of the plan is not reached at once.
- It is only for resumes. It does not know the notes and chats of the jobs, and letters stay in the chat of
  their job, because each letter is about one employer.

**Not tested for all four:** answers of the real Claude. The real program Claude Code was used against a
pretend server on this computer, with invented answers and the sample person.
