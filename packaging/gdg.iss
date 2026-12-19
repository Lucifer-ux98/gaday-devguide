; Gaday DevGuide installer (Inno Setup 6): a separate program from Gaday AI, with no licence key and no licence page.
; Built by scripts/build_gdg.py, which passes:
;   /DAppVersion=1.1.0   /DSourceDir=<full path of dist\Gaday DevGuide>   /DOutputDir=<full path of dist\installer>
; Compile by hand with:  ISCC.exe /DAppVersion=1.1.0 packaging\gdg.iss

#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Gaday DevGuide"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist\installer"
#endif
#define AppName "Gaday DevGuide"
#define AppExe "Gaday DevGuide.exe"
; Identifies DevGuide to Windows so a newer installer upgrades the old one. NEVER change it (and never use Gaday AI's).
#define AppGuid "C5AD7CDA-8DC7-4FD5-8460-09288D9E44FC"
#define AppModelId "Gaday.DevGuide.Desktop"
#define DataDirName "Gaday DevGuide"

[Setup]
#ifdef SignIt
SignTool=gadaysign
SignedUninstaller=yes
#endif
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Gaday
AppComments=Learns a project folder or a program on this PC and answers questions about it, with Ollama's local models.
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Installs just for the current user by default, so no administrator password is needed.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=GadayDevGuide-Setup-{#AppVersion}
SetupIconFile=..\assets\gdg.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0.17763
#if Ver >= 0x06030000
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#else
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
#endif
CloseApplications=yes
RestartApplications=no
InfoAfterFile=gdg_after_install.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
#if FileExists(AddBackslash(CompilerPath) + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; AppUserModelID: "{#AppModelId}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; AppUserModelID: "{#AppModelId}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
// Uninstalling removes the program but KEEPS what it learnt and the conversations unless you say otherwise.
// (A silent uninstall always keeps them.)
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\{#DataDirName}');
    if DirExists(DataDir) then
    begin
      if SuppressibleMsgBox('Also delete what {#AppName} learnt about your projects and its conversations?' + #13#10 + #13#10 +
           DataDir + #13#10 + #13#10 +
           'Your projects and programs themselves are never touched. Choose No to keep them (recommended if you may reinstall).',
           mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;
