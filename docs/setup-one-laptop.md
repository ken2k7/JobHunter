# Setup with everything on Dad's laptop

One installer, no shared folder, and no second laptop. Dad presses **Find new jobs**, and his own
laptop does the searching. It takes about 30 minutes. Do it together.

The other way is in [setup-helper.md](setup-helper.md): the searching runs on your laptop, and the two
laptops share a folder.

## Before you start

The searching needs an AI account that is signed in **on Dad's laptop**. Think about this first:

- Everyone who uses his laptop can then use that account and its limit.
- OpenAI does not allow sharing an account, and a university has its own rules for its accounts. It can
  switch Codex off, or close the account. An account of Dad's own does not have this risk.

You need the file `JobHelper-OneLaptop-Setup-….exe`, Dad's resume as a Word file, and the internet.
Windows 10 must have version 1809 or newer (press **Windows + R** and type `winver`).

## 1. Sign in to the AI

1. Open **PowerShell** from the Start menu and install Codex:

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"
   ```

2. Close PowerShell and open it again. Then sign in:

   ```powershell
   codex login
   ```

   The browser opens. Choose **Sign in with ChatGPT**. Do not save the password in Dad's browser.

3. Check it. It must say that you are logged in with ChatGPT:

   ```powershell
   codex login status
   ```

## 2. Install Job Helper

1. Open `JobHelper-OneLaptop-Setup-….exe`. If Windows shows a blue warning, press **More info**, then
   **Run anyway**. The program has no paid signature, so Windows does not know it.
2. Tick **Put an icon on the desktop**, press **Install**, then **Finish**. Job Helper opens.
3. Open **Job Helper Worker** from the Start menu and press **Test connection**. Every line must be
   right. A line that is not right says what to do. Then close the window. It goes on beside the clock.

## 3. Go through the setup

Follow step 4 of [setup-dad.md](setup-dad.md). The step with the shared folder is not there. **Read every
line of the profile before you approve it**, because every resume is made from it.

For the first search, open **My profile > What I'm looking for > More choices** and choose **Up to 5
jobs**. Then press **Find new jobs**, and check each link and each resume together.

## What Dad needs to know

- He opens **Job Helper** and presses **Find new jobs**. That is all.
- He can close Job Helper while it searches. The laptop must stay **on, open and online**. It does not go
  to sleep by itself during a search.
- After a restart of the laptop, a search goes on when he opens Job Helper again. To make it go on by
  itself, turn on **Start with Windows** in Job Helper Worker.

## Updates and removing it

Install the new version over the old one. It stops the worker by itself, and nothing is lost.

**Settings > Apps > Job Helper > Uninstall** removes both programs. The sign-in to ChatGPT belongs to
Codex and stays. Before the laptop goes to somebody else, sign out:

```powershell
codex logout
```
