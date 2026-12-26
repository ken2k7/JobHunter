; Job Helper Worker for the Helper's laptop.
#define Title "Job Helper Worker"
#define Program "JobHelperWorker"
#define OutputName "JobHelperWorker-Setup"
#define Mark "JobHelperWorkerIsOpen"
#define HowToClose "Right-click its icon beside the clock and choose Quit."

#include "common.iss"

[Setup]
AppId={{5B1F6B0E-0C53-4C0D-8C55-2E3C0D7C9A64}

[Registry]
; "Start with Windows" is turned on inside the program. It must not stay after the program.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "JobHelperWorker"; Flags: uninsdeletevalue dontcreatekey

[Messages]
ConfirmUninstall=Do you want to remove %1?%n%nThe shared folder and the settings of the worker stay on this laptop.
