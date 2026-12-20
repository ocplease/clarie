; Clarie for Windows: per-user installer (Inno Setup 6.x or 7). Built by windows\package.ps1, which passes
;   /DAppBuild=<build>  /DAppFiles=<dist-win\Clarie>  /DOutDir=<dist-win>  [/DZhIsl=<ChineseSimplified.isl>]
; The same installer is the in-app full update: backend/updater.py runs it with /VERYSILENT /SUPPRESSMSGBOXES /NORESTART once
; Clarie.exe has quit, and the [Run] entry below reopens Clarie (it is deliberately not skipifsilent).
; /NOLAUNCH (our own switch) installs without starting Clarie, for CI.

#ifndef AppBuild
  #define AppBuild "0"
#endif
#ifndef AppFiles
  #define AppFiles AddBackslash(SourcePath) + "..\dist-win\Clarie"
#endif
#ifndef OutDir
  #define OutDir AddBackslash(SourcePath) + "..\dist-win"
#endif
; Simplified Chinese is an official translation from Inno Setup 7 on; for 6.x package.ps1 downloads it
#ifndef ZhIsl
  #if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
    #define ZhIsl "compiler:Languages\ChineseSimplified.isl"
  #endif
#endif

[Setup]
; never change the AppId: it is how an update finds the installed copy
AppId={{8C1F0E52-4B7A-4E5C-9D3A-6F2B7C1D9E41}
AppName=Clarie
AppVersion=1.0.{#AppBuild}
AppVerName=Clarie
AppPublisher=Clarie
AppPublisherURL=https://clarie.card0.app
AppSupportURL=https://clarie.card0.app
VersionInfoVersion=1.0.{#AppBuild}.0
VersionInfoProductName=Clarie
; per user: no admin prompt, and the app can update itself in place
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Clarie
DisableDirPage=auto
DefaultGroupName=Clarie
DisableProgramGroupPage=yes
UsedUserAreasWarning=no
; the bundled Python is x64 (Arm64 Windows 11 runs it emulated)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=Clarie-Setup
SetupIconFile=shell\Clarie.ico
UninstallDisplayIcon={app}\Clarie.exe
UninstallDisplayName=Clarie
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
LanguageDetectionMethod=uilanguage
; Setup's own "close applications" (Restart Manager) is off: it closes them inside the install step, after [InstallDelete] has
; already removed the old app and Python from under the running Clarie, and its Python is then often still ending when
; python3.dll is replaced ("DeleteFile failed; code 5"). [Code] CurStepChanged ends Clarie itself, before anything changes.
CloseApplications=no
RestartApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
#ifdef ZhIsl
Name: "zh"; MessagesFile: "{#ZhIsl}"
#endif

[CustomMessages]
en.StillRunning=Clarie's files are still in use by another program, so they can't be updated.%n%nWait a moment and click Retry. If it keeps happening, restart the computer and run this installer again before opening Clarie.%n%nNothing has been changed yet.
en.StillRunningBusy=Clarie is recording or processing a meeting.%n%nLet it finish (or stop the recording), then click Retry.%n%nNothing has been changed yet.
#ifdef ZhIsl
zh.StillRunning=Clarie 的文件正被其他程序占用,暂时无法更新。%n%n请稍等片刻再点「重试」。如果一直这样,请重启电脑,先不要打开 Clarie,直接再运行一次安装程序。%n%n目前还没有改动任何文件。
zh.StillRunningBusy=Clarie 正在录制或处理会议。%n%n请等它完成(或先停止录制),然后点「重试」。%n%n目前还没有改动任何文件。
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; the app and its Python are always shipped whole: start clean so no file of an older build lingers (old packages, modules)
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#AppFiles}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; same AppUserModelID as Clarie.exe sets for itself, so the taskbar treats the shortcut and the window as one app
Name: "{autoprograms}\Clarie"; Filename: "{app}\Clarie.exe"; AppUserModelID: "Clarie.App"
Name: "{autodesktop}\Clarie"; Filename: "{app}\Clarie.exe"; AppUserModelID: "Clarie.App"; Tasks: desktopicon

[Run]
Filename: "{app}\Clarie.exe"; Description: "{cm:LaunchProgram,Clarie}"; Flags: nowait postinstall; Check: ShouldLaunch

[UninstallDelete]
; program files only (incl. a hot patch and downloaded updates); meetings in MeetingPilot-Data, models and settings stay
Type: filesandordirs; Name: "{app}"
Type: filesandordirs; Name: "{localappdata}\Clarie\patch"
Type: filesandordirs; Name: "{localappdata}\Clarie\updates"

[Code]
const
  WebView2Client = 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Bootstrapper = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';

function ShouldLaunch: Boolean;
var
  I: Integer;
begin
  Result := True;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/NOLAUNCH') = 0 then Result := False;
end;

function HasVersion(RootKey: Integer): Boolean;
var
  V: String;
begin
  Result := RegQueryStringValue(RootKey, WebView2Client, 'pv', V) and (V <> '') and (V <> '0.0.0.0');
end;

(* An install over an existing copy, done in an order that can't leave a broken Clarie. [InstallDelete] removes the old app and
  Python before the new files are copied, so an install that stops halfway (the old Clarie still running, its Python holding
  python3.dll: "DeleteFile failed; code 5" on a user's PC) left a Clarie that doesn't start, and the user had to download
  the installer again. So before anything is changed (CurStepChanged(ssInstall)):
  1. a recording or a meeting being processed (backend\live.py / post.py running on the installed Python): stop and ask to
     let it finish. Never cut a recording short.
  2. end Clarie.exe and everything else running from {app}: its Python ends with it (a job object), plus any Python that
     outlived it or that an AI agent started (the MCP server runs on the bundled Python).
  3. check the files that are always loaded can be opened for writing, waiting up to 10 s (a process still ending, an
     antivirus scan).
  4. still in use, or busy: ask and retry; a silent install (the in-app update) gives up. Either way nothing has been
     changed, the installed version still works, and the in-app updater shows the failure and retries. *)
function EndClarie: Integer;      { 0 ended (or none running), 2 recording / processing, -1 PowerShell didn't run }
var
  Code: Integer;
  Cmd: String;
begin
  Cmd := '$d = ''' + Lowercase(AddBackslash(ExpandConstant('{app}'))) + '''; ' +
    '$busy = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($d) -and $_.CommandLine -match ''backend.(live|post)\.py'' }); ' +
    'if ($busy.Count -gt 0) { exit 2 }; ' +
    'foreach ($round in 1, 2) { ' +
    '$p = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.ToLower().StartsWith($d) }); ' +
    'if ($p.Count -eq 0) { break }; ' +
    '$p | Sort-Object { $_.ProcessName -ne ''Clarie'' } | Stop-Process -Force -ErrorAction SilentlyContinue; ' +
    '$p | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 300 }; exit 0';
  if Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
          '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Cmd + '"', '', SW_HIDE, ewWaitUntilTerminated, Code) and ((Code = 0) or (Code = 2)) then
    Result := Code
  else begin
    { PowerShell is blocked on this PC: at least end Clarie.exe, which takes its Python with it }
    Log(Format('powershell did not run (%d): taskkill', [Code]));
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Clarie.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Sleep(1500);
    Result := -1;
  end;
  Log(Format('ending Clarie: %d', [Result]));
end;

function InUse(const F: String): Boolean;
begin
  { appending nothing needs write access, which a loaded or open file refuses; the file isn't changed }
  Result := FileExists(F) and not SaveStringToFile(F, '', True);
  if Result then Log('in use: ' + F);
end;

function FilesInUse: Boolean;
var
  A: String;
begin
  A := AddBackslash(ExpandConstant('{app}'));
  Result := InUse(A + 'Clarie.exe') or InUse(A + 'python\python.exe') or InUse(A + 'python\python3.dll') or InUse(A + 'python\python312.dll');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  I: Integer;
  Busy: Boolean;
  Msg: String;
begin
  if CurStep <> ssInstall then Exit;
  if not FileExists(AddBackslash(ExpandConstant('{app}')) + 'Clarie.exe') then Exit;       { a first install }
  while True do begin
    Busy := EndClarie = 2;
    if not Busy then
      for I := 1 to 20 do begin
        if not FilesInUse then Exit;
        Sleep(500);
      end;
    if Busy then Log('a recording or processing is running') else Log('files still in use');
    if Busy then Msg := CustomMessage('StillRunningBusy') else Msg := CustomMessage('StillRunning');
    if SuppressibleMsgBox(Msg, mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then begin
      Log('stopping before anything is changed');
      Abort;
    end;
  end;
end;

{ Uninstalling a running Clarie: end it first, or its files stay behind. }
function InitializeUninstall: Boolean;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Clarie.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(1000);
  Result := True;
end;

{ The WebView2 runtime ships with Windows 11 and current Windows 10, but can be missing on older or trimmed systems.
  Microsoft's documented check: "pv" under the runtime's EdgeUpdate client key, machine-wide (32-bit view) or per user. }
function WebView2Installed: Boolean;
begin
  Result := HasVersion(HKLM32) or HasVersion(HKCU);
  if (not Result) and IsWin64 then Result := HasVersion(HKLM64);
end;

{ Missing: fetch Microsoft's Evergreen bootstrapper and run it silently (per user when not elevated). Failing that,
  install anyway: Clarie itself explains and links to the download when the runtime is absent. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if WebView2Installed then Exit;
  try
    DownloadTemporaryFile(WebView2Bootstrapper, 'MicrosoftEdgeWebview2Setup.exe', '', nil);
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, Code) then
      Log('WebView2 bootstrapper did not start');
    Log(Format('WebView2 bootstrapper exit code %d', [Code]));
  except
    Log('WebView2 runtime not installed: ' + GetExceptionMessage);
  end;
end;
