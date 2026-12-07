; Inno Setup script: wraps the frozen PySide6 wizard + offline payload into one signed-able EXE.
; Per-user install (no admin rights). After extracting, it runs the graphical wizard which provisions
; the bundled Python runtime, virtual environment, database and shortcuts.
#define AppName "AI Job Market Intelligence"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceRoot
  #define SourceRoot "..\.."
#endif
#ifndef OutDir
  #define OutDir "out\windows"
#endif

[Setup]
AppId={{8C9B0E1D-5A71-4C3E-9F2B-1B7E3A6D2C41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=JMI Project
DefaultDirName={localappdata}\JobMarketIntel
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename=JobMarketIntel-Setup-{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
UninstallDisplayName={#AppName}
SetupLogging=yes
UninstallDisplayIcon={app}\setup\jmi-setup.exe
#ifdef Sign
SignTool=jmisign
SignedUninstaller=yes
#endif
; an open Control Board / running services lock files: the wizard closes them itself, but let Inno ask too
CloseApplications=yes

[InstallDelete]
; drop the previous version's payload so stale wheels do not pile up on upgrades
Type: filesandordirs; Name: "{app}\setup\payload"

[Files]
Source: "{#OutDir}\dist\jmi-setup\*"; DestDir: "{app}\setup"; Flags: recursesubdirs ignoreversion
Source: "{#OutDir}\payload\*"; DestDir: "{app}\setup\payload"; Flags: recursesubdirs ignoreversion

; Silent / unattended install (IT deployment, CI):
;   JobMarketIntel-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /JMIARGS="--headless --admin-user admin --no-autostart"
;   (administrator password from the JMI_ADMIN_PASSWORD environment variable)
[Run]
Filename: "{app}\setup\jmi-setup.exe"; Parameters: "--target ""{app}"" {param:JMIARGS|}"; Description: "Configure and install"; Flags: waituntilterminated

[UninstallRun]
; interactive: the wizard asks whether to keep the data; silent (/VERYSILENT): headless, data is kept
Filename: "{app}\setup\jmi-setup.exe"; Parameters: "--uninstall --target ""{app}"""; Flags: waituntilterminated; RunOnceId: "jmiuninstall"; Check: not UninstallSilent
Filename: "{app}\setup\jmi-setup.exe"; Parameters: "--uninstall --headless --target ""{app}"""; Flags: waituntilterminated runhidden; RunOnceId: "jmiuninstallsilent"; Check: UninstallSilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\setup"
