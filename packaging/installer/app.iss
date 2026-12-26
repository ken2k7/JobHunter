; Job Helper for Dad's laptop.
#define Title "Job Helper"
#define Program "JobHelper"
#ifdef Complete
  #define OutputName "JobHelper-OneLaptop-Setup"
#else
  #define OutputName "JobHelper-Setup"
#endif
#define Mark "JobHelperIsOpen"
#define HowToClose "Please close it."

#include "common.iss"

[Setup]
AppId={{EDC6C0A5-4E30-4F0B-9C6E-6B8D8B0F2A71}
ChangesAssociations=yes

[Registry]
; Links in Excel open the job in the app (SPEC.md Section 15).
Root: HKCU; Subkey: "Software\Classes\jobhelper"; ValueType: string; ValueData: "URL:Job Helper"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\jobhelper"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\jobhelper\DefaultIcon"; ValueType: string; ValueData: """{app}\{#Program}.exe"",0"
Root: HKCU; Subkey: "Software\Classes\jobhelper\shell\open\command"; ValueType: string; ValueData: """{app}\{#Program}.exe"" ""%1"""

#ifdef Complete
; "Start with Windows" can be turned on in the worker. It must not stay after the program.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "JobHelperWorker"; Flags: uninsdeletevalue dontcreatekey

[Icons]
Name: "{autoprograms}\Job Helper Worker"; Filename: "{app}\worker\JobHelperWorker.exe"

[UninstallRun]
Filename: "{app}\worker\JobHelperWorker.exe"; Parameters: "--quit"; RunOnceId: "StopWorker"

[Code]
{ The worker goes on in the background, so nobody can be asked to close it. It saves its place. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Worker: String;
begin
  Worker := ExpandConstant('{app}\worker\JobHelperWorker.exe');
  if FileExists(Worker) and (not Exec(Worker, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code)
      or (Code <> 0)) then
    Result := 'Job Helper Worker is still open. Right-click its icon beside the clock and choose Quit. '
      + 'Then run this setup again.';
end;
#endif

[Messages]
ConfirmUninstall=Do you want to remove %1?%n%nYour jobs, resumes and notes stay on this laptop. To delete them too, press No. Then open %1 and choose Settings, Delete data.
