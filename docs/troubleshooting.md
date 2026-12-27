# If something does not work

## First

**On Dad's laptop:** open **Settings** in Job Helper and press **Test the connection**.

**On your laptop:** press **Test connection** in Job Helper Worker.

Each line says what is right, or how to fix it. If the window does not open at all, use PowerShell:

```powershell
& "$env:LOCALAPPDATA\Programs\Job Helper\JobHelper.exe" doctor
```

```powershell
& "$env:LOCALAPPDATA\Programs\Job Helper Worker\JobHelperWorker.exe" doctor
```

On a Mac: `uv run jobhelper-worker doctor`.

## Installing

| What you see | What to do |
|---|---|
| The browser does not keep the file | Press the three dots beside it and choose **Keep**, then **Keep anyway** |
| "Windows protected your PC" | Press **More info**, then **Run anyway** |
| "A part of Microsoft Edge (WebView2) could not be downloaded" | Check the internet and run the setup again. Or install the *Evergreen Bootstrapper* from <https://developer.microsoft.com/microsoft-edge/webview2/> |
| "Job Helper is open now" | Close Job Helper and press **OK**. For the worker: right-click its icon beside the clock and choose **Quit** |
| The antivirus program removes a file | Allow the folder `%LOCALAPPDATA%\Programs\Job Helper` in it. Then install again |
| Setup says that this Windows is too old | Install the Windows updates. Version 1809 or newer is needed |

## New versions

| What you see | What to do |
|---|---|
| "The new version could not be downloaded" | Check the internet and press **Install the new version** again. Or press **Open the download page**, download it there, close Job Helper and open the file |
| "The download was damaged" | Press **Install the new version** again. If it stays, an antivirus program or the network changes the file. Use the download page |
| "The search program did not close" | Restart the laptop and try again. Nothing was changed |
| "The new version could not be installed" | Windows or an antivirus program stopped the installer. Open Job Helper again. The old version still works. Then install it from the download page |
| Job Helper did not open again | Open it from the desktop. If that does not work, install it again from the first page. The data stays |
| A new version is out, but no notice comes | Open **Settings** and press **Look for a new version**. Version 0.10.0 has no such button. Install the new version once by hand |

## Claude

| What you see | What to do |
|---|---|
| "Claude is not connected" | Press **Connect Claude**. It is also in **Settings** |
| No sign-in page opens | Click the Claude icon at the bottom of the screen. Its window shows the link. Or press **Open the sign-in page again** |
| The page asks to paste a code | Copy the code. Click the Claude icon at the bottom of the screen, paste the code into its window and press **Enter** |
| "This Claude account has no Claude Pro plan" | Get Claude Pro at [claude.ai](https://claude.ai), or sign in with the account that has it |
| "Claude Code could not be installed" | Check the internet and try again. If it stays, see [setup-one-laptop.md](setup-one-laptop.md) |
| "Claude asks you to sign in again" | Press **Connect Claude**. Waiting searches go on after that |
| A search waits because of the limit | Nothing. It goes on by itself when Claude allows it |

## Dad's laptop

| What you see | What to do |
|---|---|
| "…'s laptop is off" | Turn on your laptop and open Job Helper Worker. The request waits and starts by itself |
| "The shared folder can't be found" | Open OneDrive or Google Drive and sign in. If it was moved, choose it again in Settings |
| "… needs to check their laptop" | Open the worker. It says what is wrong, usually the sign-in |
| "Job Helper needs an update" | Install the newest version on both laptops |
| "Excel is open. I'll update the file when you close it." | Close the Excel file. Nothing is lost |
| "This laptop is almost full" | Delete files that are not needed, and empty the Recycle Bin |
| Job Helper asks to use a backup | Your data is damaged. Press **Yes** to go back to the time that it names. The damaged file is kept |
| "Google doesn't accept this key" | Copy the key again, or make a new one in Google AI Studio |
| "AI chat has reached its monthly limit" | It starts again on the 1st. The limits are in **Settings > AI chat > For Helper** |
| "New resumes get the look of Job Helper, not of your own file" | **My profile** says why. Correct that in the Word file and add it again with **Use a new resume**. It does not have to be sent again |
| "Your resume was not changed" | The reason is below it. For example, the new words were not true for his profile, or his Word file has no place for them |
| "Some lines of your own resume are not in this one." | Press **Put everything back** in **Resume changes**. The file from before stays |
| A project is in the resume but is never reworded | Add the resume again in **My profile** with **Use a new resume**. Older versions did not read projects |
| "There is no cover letter for this job yet" | Jobs from older versions have none. Press **Ask for one in the chat** |
| "Open as PDF" is missing | It needs Microsoft Word on the laptop |

## Your laptop

| What you see | What to do |
|---|---|
| Codex is not installed | See [setup-helper.md](setup-helper.md), step 2. Close the worker and open it again after that |
| Codex is not signed in | Run `codex login` in a terminal and choose **Sign in with ChatGPT** |
| "The ChatGPT workspace does not allow Codex" | The university has switched it off. Ask its IT service, or use Gemini |
| The use of your account is finished | The worker pauses and goes on when the limit is over. **Retry** tries it now |
| A search stays in "Waiting requests" | **AI** is on **Sample data**, or **Automatically run requests** is off. Press **Start**, or change it |
| A search finds few jobs | Look at the warnings in the worker. Then add companies and job titles in Dad's app |
| One website often fails | Turn it off under **Job websites**. The others go on |
| Files arrive late | The shared folder must be offline on both laptops. Look at the icon of OneDrive or Google Drive |

If your laptop stops during a search, open the worker again. It goes on from the last finished step.

## Send a problem report

1. In Job Helper, open **Settings** and press **Make a problem report**.
2. Read it with **Show what is in it**. It has no names, jobs, notes, chats or resume.
3. Send the file yourself. Job Helper never sends it.

Logs without personal text are in `%LOCALAPPDATA%\JobHelper\logs` and
`%LOCALAPPDATA%\JobHelperWorker\logs`.

## Move to a new laptop

1. On the old laptop, close Job Helper. Copy these two folders to a USB stick:
   `Documents\Job Helper` and `%LOCALAPPDATA%\JobHelper`.
2. Install Job Helper on the new laptop, but do not open it yet.
3. Copy both folders to the same places. Then open Job Helper.
4. Choose the shared folder again, and enter the Gemini key again.
