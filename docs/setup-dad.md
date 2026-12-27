# Setup on Dad's laptop

For Windows 10 (version 1809 or newer) and Windows 11. It takes about 30 minutes. Do it together.

You need:

- the file `JobHelper-Setup-….exe`, for example on a USB stick
- Dad's resume as a Word file (`.docx`). New resumes then keep its look. A PDF that was saved from Word
  works too, but then new resumes get the look of Job Helper
- the shared folder `JobHelperExchange` (see [setup-helper.md](setup-helper.md))
- an internet connection

You do not need the administrator password.

## 1. Check Windows

1. Press the **Windows key** and **R**. Type `winver` and press **Enter**.
2. The window must say version **1809** or a higher one, such as **22H2**. If not, open
   **Settings > Update & Security > Windows Update** and install the updates first.

Microsoft ended the normal updates for Windows 10 in October 2025. Job Helper works on it, but the
laptop is safer with Windows 11 or with Microsoft's extended security updates.

## 2. Connect the shared folder

1. Windows 10 has OneDrive already. Open **OneDrive** from the Start menu and sign in with Dad's
   Microsoft account.
2. Open <https://onedrive.live.com> in the browser. Under **Shared**, open `JobHelperExchange` and
   press **Add shortcut to My files**.
3. Open **File Explorer > OneDrive**. Right-click `JobHelperExchange` and choose
   **Always keep on this device**.
4. Wait for the green tick beside the folder.

For Google Drive: install *Google Drive for desktop*, sign in, right-click the folder and choose
**Offline access > Available offline**.

## 3. Install Job Helper

1. Double-click `JobHelper-Setup-….exe`.
2. If a blue window says **Windows protected your PC**: press **More info**, then **Run anyway**. The
   program has no paid signature, so Windows does not know it.
3. Tick **Put an icon on the desktop** and press **Install**.
4. On some Windows 10 laptops, Setup also downloads a part of Microsoft Edge. This can take a minute.
5. Press **Finish**. Job Helper opens.

## 4. Go through the setup

Job Helper asks one thing at a time. You can stop and go on later.

| Step | What to do |
|---|---|
| Welcome | Read it together |
| Shared folder | Press **Choose folder** and select `JobHelperExchange` |
| Resume | Choose Dad's resume |
| Contact details | Correct everything. They stay on this laptop |
| What will be sent | **Read all of it.** No name, phone, email or address may be there. Then press **Send this text** |
| Profile | Wait until your laptop has read the resume. **Read and correct every line**, then press **Approve profile** |
| What are you looking for? | At least one job title and one country |
| Companies | Press **Find companies for me**, and add companies that Dad knows |
| AI chat | Paste the Gemini key, or press **Skip for now** |
| Ready | Press **Find new jobs**, then **Start the search** |

The profile is the most important step. Every resume is made from it. Something wrong here is wrong in
every resume.

With a key: open **Settings > AI chat > For Helper**. Choose the kind of key and check the limits (a
warning at 15 QAR and a stop at 20 QAR).

## 5. Show Dad the main things

1. **Find new jobs** starts a search. You can first write what you want from this search only. The laptop can be closed. It usually takes one to two hours, sometimes longer.
2. **Open** shows a job. **Open posting and apply** opens the website.
3. **Copy resume file location**, then **Ctrl+V** in the website's window, adds the right resume.
4. The status can be changed in the list or in the Excel file.
5. A right-click on a job, then **Ask about this job**, opens the chat of this job. It knows the posting, the
   resume, the letter and all that was said there before. It can also change the resume and the letter.
6. **Resume changes** shows exactly what is different from his own resume, and why.
7. **Cover letter** has a letter that is ready to send.
8. **Change resumes** makes the same change in several resumes at once.

Dad always applies himself. Job Helper never sends anything to an employer.

## Where the files are

Everything is in **Documents > Job Helper**: one folder for each search, the Excel file, the original
resume and the backups. If OneDrive saves the Documents folder, these files are in OneDrive too.

## Remove it

**Settings > Apps**, choose **Job Helper**, then **Uninstall**. The jobs and files stay. To delete them
too, first open Job Helper and choose **Settings > Delete all Job Helper data**.
