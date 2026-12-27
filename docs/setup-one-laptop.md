# Everything on Dad's laptop

One download, no shared folder, and no second laptop. The steps for Dad are on the
[first page](../README.md). This page has the details.

## What it needs

- Windows 10 (version 1809 or newer) or Windows 11, and the internet. An administrator password is not
  needed. To see the version, press **Windows + R** and type `winver`.
- Dad's own Claude account with the **Claude Pro** plan. A free account does not work. Dad makes the
  account and pays for it himself, on [claude.ai](https://claude.ai). Please do not share one account:
  Anthropic does not allow it, and everyone would use up the same limit.
- Dad's resume as a Word file (`.docx`). New resumes then keep its look. A PDF that was saved from Word
  works too, but then new resumes get the look of Job Helper.

## What "Connect Claude" does

1. It gets **Claude Code**, a program from Anthropic, if it is not on the laptop yet. This is Anthropic's
   own installer, and it takes a few minutes.
2. It opens Anthropic's sign-in page in the browser. Job Helper never sees the password.
3. It asks Claude one tiny question, to be sure that everything works.

If Claude Code cannot be installed this way, open **PowerShell** from the Start menu, run this line, and
press **Connect Claude** again:

```powershell
irm https://claude.ai/install.ps1 | iex
```

## The setup

| Step | What to do |
|---|---|
| Welcome | Read it |
| Connect Claude | Press **Connect Claude**, sign in, and press **Authorize** |
| Resume | Choose the resume. The Word file is best |
| Contact details | Correct everything. They stay on this laptop |
| What will be sent | **Read all of it.** No name, phone, email or address may be there. Then press **Send this text** |
| Profile | **Read and correct every line**, then press **Approve profile**. The top of the page says if new resumes keep the look of the Word file |
| What are you looking for? | At least one job title and one country |
| Companies | Press **Find companies for me**, and add companies that you know |
| Ready | Press **Find new jobs**, then **Start the search** |

For the first search, open **My profile > What I'm looking for > More choices** and choose **Up to 5
jobs**. Check each link and each resume of it together. It also shows how much of the limit of Claude Pro
a search uses.

## Searches

- Dad can close Job Helper while it searches. The laptop must stay **on, open and online**. It does not
  go to sleep by itself during a search.
- Claude Pro has a limit for every five hours and one for every week. A search for ten jobs asks Claude
  about 45 questions. When the limit is reached, the search waits and goes on by itself. The chat uses
  the same limit.
- After a restart of the laptop, a search goes on when Dad opens Job Helper again. To make it go on by
  itself, open **Job Helper Worker** from the Start menu and turn on **Start with Windows**.

## Updates and removing it

Job Helper looks once a day for a new version and shows it above the jobs. **Install the new version** does
the rest: it downloads the installer, checks it, closes both programs, installs, and opens Job Helper
again. In **Settings > About**, **Look for a new version** does it at once.

- **Version 0.10.0 does not have the button yet.** Close Job Helper, download the newest installer from the
  [first page](../README.md) and open it. Do not remove the old version first. After that, the button works.
- Jobs, resumes, notes, settings and the Claude sign-in stay. The installer never touches these folders:
  `%LOCALAPPDATA%\JobHelper`, `%LOCALAPPDATA%\JobHelperWorker` and `Documents\Job Helper`. Before a new
  version changes the records, it saves a copy of them in `Documents\Job Helper\Backups`.
- A search that is running stops for this time and then goes on where it was.
- Windows can show a warning again, because the installer has no paid signature. Press **More info**, then
  **Run anyway**.
- Going back to an older version is not possible when the newer one has changed the records. The old
  version then says so and changes nothing.

Claude Code updates itself.

**Settings > Apps > Job Helper > Uninstall** removes Job Helper. The jobs and files stay. To delete them
too, first open Job Helper and choose **Settings > Delete all Job Helper data**.

Claude Code is a program of its own and stays signed in. Before the laptop goes to somebody else, sign
out in **PowerShell**:

```powershell
claude auth logout
```
