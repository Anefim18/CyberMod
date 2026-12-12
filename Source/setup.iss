[Setup]
AppId={{0B6574E6-E9D2-4FD9-B50E-F77FB500A5E3}
AppName=CyberMod Desktop
AppVersion={#ReleaseVersion}
AppVerName=CyberMod Desktop {#ReleaseVersion}
AppPublisher=CyberMod
DefaultDirName={localappdata}\Programs\CyberMod Desktop
DefaultGroupName=CyberMod Desktop
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=10.0
ArchitecturesAllowed=x64compatible
OutputBaseFilename=Setup
VersionInfoVersion={#ReleaseVersion}
SetupIconFile=cybermod.ico
UninstallDisplayIcon={app}\CyberMod Desktop.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal\tkinterweb"
Type: filesandordirs; Name: "{app}\_internal\tkinterweb_tkhtml"
Type: files; Name: "{app}\_internal\_brotli.cp312-win_amd64.pyd"
; Remove obsolete speech components shipped with CyberMod Desktop 3.4.0.
Type: files; Name: "{app}\_internal\_miniaudio.pyd"
Type: files; Name: "{app}\_internal\_cffi_backend.cp312-win_amd64.pyd"
Type: filesandordirs; Name: "{app}\_internal\miniaudio-1.73.dist-info"
Type: filesandordirs; Name: "{app}\_internal\cffi-2.1.1.dist-info"
Type: filesandordirs; Name: "{app}\_internal\pycparser-3.12.dist-info"

[Icons]
Name: "{userprograms}\CyberMod Desktop"; Filename: "{app}\CyberMod Desktop.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\CyberMod Desktop.exe"; Description: "CyberMod Desktop"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\CyberMod Desktop.exe"; Parameters: "--detach-nxm"; Flags: runhidden waituntilterminated; RunOnceId: "CyberModRestoreNexus"
