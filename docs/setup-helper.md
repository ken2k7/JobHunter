# Setup for the Helper

You do this once. It takes about an hour, plus the first search. Do the steps in this order.

There are two programs:

| Program | Where | What it does |
|---|---|---|
| **Job Helper Worker** | your laptop | finds jobs and writes resumes with AI |
| **Job Helper** | Dad's laptop | shows the jobs, keeps the files, answers questions |

They never talk to each other directly. They only share one private folder.

**Try it first without any account.** Install the worker (step 3) and leave **AI** on
**Sample data**. Everything works with made-up jobs.

## 1. Make the shared folder

1. In your **personal** OneDrive or Google Drive, make a folder with the name `JobHelperExchange`.
   Do not use the drive of your university. Its administrators may be able to see the files.
2. Share it with Dad's account only. He needs the right to edit.
3. Keep it offline on both laptops:
   - OneDrive: right-click the folder and choose **Always keep on this device**.
   - Google Drive: right-click the folder and choose **Offline access > Available offline**.
4. Put a small text file in it. Wait until it appears on the other laptop. Then delete it.

The folder gets Dad's work history without his name, phone, email, address and links. A work
history can still show who somebody is, so keep the folder private.

## 2. Connect your ChatGPT account (Codex)

The worker uses **Codex**, a program from OpenAI. Codex signs in with your ChatGPT account, so no
API key is needed. Your university can switch Codex off for its accounts, and it has rules for the
use of the account. Check both first.

1. Install Codex.

   Windows, in PowerShell:

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"
   ```

   Mac, in Terminal:

   ```bash
   brew install --cask codex
   ```

   Or, on both, with Node.js 22 or newer:

   ```bash
   npm install -g @openai/codex
   ```

2. Close the terminal and open a new one. Then sign in:

   ```bash
   codex login
   ```

   Your browser opens. Choose **Sign in with ChatGPT** and use the ChatGPT Edu account. If it asks
   for a workspace, choose the one of the university.

3. Check it:

   ```bash
   codex login status
   ```

   It must say that you are logged in with ChatGPT.

The sign-in stays on your laptop. Never copy the folder `.codex` to Dad's laptop, and never put it
in the shared folder.

**If the university blocks Codex,** choose **Gemini** in the worker (step 3). It needs a paid Google
key and a monthly limit that you set.

## 3. Set up the worker

**Windows:** open `JobHelperWorker-Setup-….exe`. If Windows says "Windows protected your PC", press
**More info**, then **Run anyway**. The program has no paid signature, so Windows does not know it.

**Mac:** there is no installer. Run it from the project folder. You need
[uv](https://docs.astral.sh/uv/) once (`brew install uv`):

```bash
uv sync --extra worker
```

```bash
uv run jobhelper-worker
```

Then, in the window of the worker:

1. Press **Choose folder** and select `JobHelperExchange`.
2. Under **AI**, choose **Codex (your ChatGPT account)**.
3. Press **Test connection**. Every line must be right. A line that is not right says what to do.
4. Leave **Automatically run requests** on.
5. Leave **Start with Windows** off until the first real search has worked.

The worker must be open, and the laptop awake and online, while Dad's searches run. On Windows,
closing the window keeps the worker beside the clock. **Quit** ends it.

## 4. Get a key for Dad's chat (optional)

The chat on Dad's laptop cannot use your ChatGPT account. That account must stay on your laptop, and
it has no key for other programs. The chat uses Google Gemini. Everything else works without it.

1. Open <https://aistudio.google.com/api-keys> and sign in with a **personal** Google account.
2. Press **Create API key** and copy it. Do not send it by email or chat.
3. Choose the kind of use:

   | | Free | Paid |
   |---|---|---|
   | Cost | nothing | a few QAR a month. Google can ask for a first payment of about 5 US dollars |
   | Your text | Google may use it to improve its products, and people may read it | Google says that it is not used for this |
   | In Job Helper | tick "This key uses Google's free tier" | leave that box empty |

   Dad's questions contain parts of his resume, so the paid kind is the more private one. Read
   Google's terms before you choose.
4. For the paid kind: in AI Studio, open **Projects > Set up billing**. Then set a limit under
   **Spend > Monthly spend cap**. Job Helper also stops by itself at 20 QAR a month.

You enter the key on Dad's laptop, in **Settings > AI chat**. See [setup-dad.md](setup-dad.md).

## 5. Set up Dad's laptop

Follow [setup-dad.md](setup-dad.md) together with him.

## 6. The first real search

1. In Job Helper, open **My profile > What I'm looking for > More choices**. Choose **Up to 5 jobs**.
2. Press **Find new jobs**, then **Start the search**. The worker shows the request in less than a minute.
3. When it is finished, check each job together:
   - Does the link open the right job, and is it still open?
   - Is **every** line of the resume true? If one is not, stop and look at the profile first.
   - Would Dad want this job?
4. If the result is good, set the number of jobs back and turn on **Start with Windows**.

A search can use much of the limit of your ChatGPT account. If the limit is reached, the worker
pauses and goes on later.

If research finds too little, look in this order: companies, job titles, sources in the worker.
Never change the truth checks.

## Updates

With two laptops, install the new version over the old one on both. Update your laptop first. Nothing is
lost. The button for new versions is only in the program for [one laptop](setup-one-laptop.md).

### Publish a new version for the button

1. Change the version in `pyproject.toml` and `src/jobhelper/__init__.py`, such as `1.0.1`, and run
   `uv lock`. Write what is new in `CHANGELOG.md`. Save the sample records of this version with
   `uv run python -m tests.old_data save`. Never change the files of older versions in `tests/old_versions`.
2. Push the tag `v1.0.1`. The *Installers* workflow builds everything. It also installs the new version
   over the older published ones with data, and checks that nothing is lost. Wait until it is green.
3. Download its files and open the folder `release`. Make a release on GitHub for this tag with both files:
   `Install-Job-Helper.exe` and `SHA256SUMS.txt`. The names must stay the same.
4. Choose **Set as the latest release**, and not **pre-release**. Dad's app shows it within a day.
5. Add the version and the checksum of its installer to `packaging/test-installers.ps1`, for the next time.

If a version has a problem, delete its release or make a newer one. Apps that did not install it yet then
do not offer it any more. Turn on two-factor sign-in for the GitHub account, because Dad's app trusts it.

## Build the installers yourself

On Windows with [uv](https://docs.astral.sh/uv/), Node.js 22 and
[Inno Setup 6](https://jrsoftware.org/isdl.php):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

The files are then in `dist\installers`, and the two files for a release in
`dist\installers\release`. On GitHub: **Actions > Installers > Run workflow**. The files are at the bottom
of the finished run.
