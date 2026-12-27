# Job Helper

Job Helper finds real, open jobs. It makes a resume for each job from your own resume, and it keeps track
of your applications. It works on Windows 10 and Windows 11.

## [Download Job Helper](https://github.com/ken2k7/JobHunter/releases/latest/download/Install-Job-Helper.exe)

### The first time

It takes about 30 minutes. You do this only once.

1. **Get Claude Pro.** Open [claude.ai](https://claude.ai), make an account, and choose **Upgrade** and
   **Pro**. Claude reads your resume and finds the jobs. It costs about 20 US dollars a month. Job Helper
   itself is free.
2. **Download Job Helper** with the link above. If the browser says that the file is not commonly
   downloaded, press the three dots beside it and choose **Keep**, then **Keep anyway**.
3. **Open the file.** If a blue window says "Windows protected your PC", press **More info**, then
   **Run anyway**. Windows shows this because the program has no paid signature. Then press **Install**
   and **Finish**.
4. **Press Connect Claude** when Job Helper asks for it. Your browser opens. Sign in and press
   **Authorize**.
5. **Add your resume** as a Word file (`.docx`), and answer the other questions. Your new resumes then keep
   its look. Read every line of your profile before you approve it, because every resume is made from it.
6. **Press Find new jobs**, then **Start the search**.

### Every time after that

Open **Job Helper** from your desktop and press **Find new jobs**.

- Job Helper asks if you want anything special this time. You can write it in your own words, for
  example "Jobs in Germany, in English, where the company helps with the visa". It counts for this search
  only. You can also leave it empty.
- Each new resume is a copy of your own Word file. The words and the order fit the job, but every project and
  every point stays. Job Helper never adds something that you have not done. **Resume changes** shows exactly
  what is different, and why.
- Each job also has a **cover letter** that is ready to send. Your name, address, phone and email are in it.
- Press **Ask about this job** to ask anything, or to change the resume or the letter in your own words, for
  example "Put my warehouse project first". You can take every change back with **Undo**.
- **Change resumes** makes the same change in several resumes at once.
- A search can take a few hours. You can close Job Helper, but leave the laptop on, open and online.
- Claude Pro has a limit. When it is reached, the search waits and goes on by itself.
- Claude can ask you to sign in again one day. Then press **Connect Claude**.
- Job Helper never applies for you. You open the website, add the resume and the letter, and apply yourself.

### New versions

Your jobs, resumes, notes, settings and your Claude sign-in stay as they are.

- When there is a new version, Job Helper says so. Press **Install the new version**. Job Helper closes for
  a few minutes and opens again by itself.
- **Version 0.10.0 does not have this button yet.** For this one time, close Job Helper, download it again
  with the link above, and open the file. Do not remove the old version first.
- **After the update from 0.10.0:** open **My profile**, press **Use a new resume** and add your Word file
  again. Then Job Helper also knows your projects. Jobs from before can get back what was left out: open
  **Resume changes** and press **Put everything back**.
- To see your version, open **Settings** and look at **About**.

If something does not work, look at [this page](docs/troubleshooting.md).

---

## For the Helper and developers

This is a private family project made of two Windows programs: `jobhelper` (the window, the records, Word
and Excel files, the chat) and `jobhelper-worker` (finds jobs and writes the resumes). The download above
has both of them. There is no server.

- [Everything on Dad's laptop](docs/setup-one-laptop.md): more about the download above
- [If something does not work](docs/troubleshooting.md)
- With two laptops and a shared folder instead: [setup for the Helper](docs/setup-helper.md) and
  [setup on Dad's laptop](docs/setup-dad.md)
- [SPEC.md](SPEC.md) is the source of truth for the whole build.
  [docs/decisions.md](docs/decisions.md) lists the changes from it.

### Status

Everything in SPEC.md Section 22 up to step 40 is built and tested with fictional sample data. The
live tests with real accounts (Section 23) come next, and then version 1.0.0.

### Try it with sample data

This needs [uv](https://docs.astral.sh/uv/) and Node.js 22, but no account and no internet later on:

```bash
uv sync --all-extras
npm --prefix ui ci
npm --prefix ui run build
```

| Command | What it shows |
|---|---|
| `uv run jobhelper --look-around` | Eight finished sample jobs |
| `uv run jobhelper --mode standalone --engine mock` | The whole way, from the setup to a search |
| `uv run jobhelper-worker` | The window of the worker |
| `uv run jobhelper doctor` | What is set up, and how to fix what is missing |

### Checks

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest
npm --prefix ui run lint && npm --prefix ui run typecheck && npm --prefix ui run test
```

GitHub Actions runs them on Windows for every push. The *Installers* workflow builds the installers,
then installs, uses and removes them.

### Private data

This repository is public. Never commit a real resume, contact details, keys or results.
Development uses the fictional person in `fixtures/sample_person` only.
