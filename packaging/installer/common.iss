; Shared by both installers. Inno Setup 6.3 or newer.
; Nothing here needs an administrator. Everything goes into the user's own folders.

#ifndef Version
  #error Run packaging\build.ps1, which gives the version.
#endif
#define Root AddBackslash(SourcePath) + "..\.."

[Setup]
AppName={#Title}
AppVersion={#Version}
AppVerName={#Title} {#Version}
AppPublisher=Job Helper
VersionInfoVersion={#Version}
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#Title}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
WizardStyle=modern
SetupIconFile={#Root}\build\{#Program}.ico
UninstallDisplayName={#Title}
UninstallDisplayIcon={app}\{#Program}.exe
OutputDir={#Root}\dist\installers
OutputBaseFilename={#OutputName}-{#Version}
Compression=lzma2/max
SolidCompression=yes
; Windows 10 version 1809. Both laptops are 64-bit.
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; The program sets this mark while it is open. See src/jobhelper/shared/running.py.
AppMutex={#Mark}
CloseApplications=yes
RestartApplications=no

[InstallDelete]
; Old parts of an earlier version must not stay beside the new ones.
Type: filesandordirs; Name: "{app}\_internal"
#ifdef Complete
Type: filesandordirs; Name: "{app}\worker\_internal"
#endif

[Files]
Source: "{#Root}\dist\{#Program}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\build\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

#ifdef Complete
; The worker is a program of its own beside the app, which starts it.
Source: "{#Root}\dist\JobHelperWorker\*"; DestDir: "{app}\worker"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Icons]
Name: "{autoprograms}\{#Title}"; Filename: "{app}\{#Program}.exe"
Name: "{autodesktop}\{#Title}"; Filename: "{app}\{#Program}.exe"; Tasks: desktop

[Tasks]
Name: desktop; Description: "Put an icon on the desktop"

[Run]
Filename: "{app}\{#Program}.exe"; Description: "Open {#Title} now"; Flags: nowait postinstall skipifsilent
; After the button for a new version in the app, nobody sees a last page that could open it.
Filename: "{app}\{#Program}.exe"; Flags: nowait; Check: OpensAgain

[Messages]
SetupAppRunningError=%1 is open now.%n%n{#HowToClose} Then press OK to go on, or Cancel to stop.
UninstallAppRunningError=%1 is open now.%n%n{#HowToClose} Then press OK to go on, or Cancel to stop.

[Code]
const
  WebViewKey = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

{ The app starts this setup with this option when Dad presses its button for a new version.
  See src/jobhelper/app/services/updates.py. }
function OpensAgain(): Boolean;
begin
  Result := ExpandConstant('{param:OPENAGAIN|0}') = '1';
end;

{ The app is then still closing. Windows removes its mark together with the program. After a minute,
  the usual question to close it comes. }
function InitializeSetup(): Boolean;
var
  Tries: Integer;
begin
  Tries := 0;
  while OpensAgain() and CheckForMutexes('{#Mark}') and (Tries < 240) do
  begin
    Sleep(250);
    Tries := Tries + 1;
  end;
  if OpensAgain() then
    Sleep(1000);
  Result := True;
end;

function HasVersion(RootKey: Integer; Key: String): Boolean;
var
  Found: String;
begin
  Result := RegQueryStringValue(RootKey, Key, 'pv', Found) and (Found <> '') and (Found <> '0.0.0.0');
end;

function HasWebView(): Boolean;
begin
  Result := HasVersion(HKLM32, 'SOFTWARE\' + WebViewKey) or HasVersion(HKCU, 'Software\' + WebViewKey);
end;

{ Windows 11 always has this part of Microsoft Edge. On Windows 10 it can be missing. }
procedure InstallWebView();
var
  Code: Integer;
begin
  WizardForm.StatusLabel.Caption := 'Installing the part of Microsoft Edge that shows the window...';
  ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
  if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '',
      SW_HIDE, ewWaitUntilTerminated, Code) or not HasWebView() then
    SuppressibleMsgBox('A part of Microsoft Edge (WebView2) could not be downloaded. {#Title} needs it '
      + 'to show its window.' + #13#10#13#10 + 'Check the internet connection. Then run this setup again.',
      mbError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not HasWebView() then
    InstallWebView();
end;
