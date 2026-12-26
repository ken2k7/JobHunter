; Job Helper for Dad's laptop.
#define Title "Job Helper"
#define Program "JobHelper"
#define OutputName "JobHelper-Setup"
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

[Messages]
ConfirmUninstall=Do you want to remove %1?%n%nYour jobs, resumes and notes stay on this laptop. To delete them too, press No. Then open %1 and choose Settings, Delete data.
