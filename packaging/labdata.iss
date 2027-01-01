; Windowsのインストーラー（Inno Setup 6.7）。先に tools/make_kit.py で導入一式を作る。
;   iscc /DAppVersion=1.0.0 /DKit=..\generated\kit\labdata-1.0.0 packaging\labdata.iss
; - 管理者の権限は要らない。今のWindowsの利用者だけに入る。
; - データ（%LOCALAPPDATA%\labdata）には触らない。アプリを消しても残る。

#ifndef AppVersion
  #error AppVersion を指定してください
#endif
#ifndef Kit
  #error Kit を指定してください
#endif
#define AppName "ラボのデータ管理"
#define Home "https://github.com/HMYamano/labdata-catalog"

[Setup]
AppId={{7C0B6B1E-52B5-4D0B-9C39-6E0E5B8F2A41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=HMYamano
AppPublisherURL={#Home}
DefaultDirName={localappdata}\Programs\labdata
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
CloseApplications=no
LicenseFile=..\LICENSE
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\icon.ico
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputDir=..\generated\installer
OutputBaseFilename=labdata-setup-{#AppVersion}

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "デスクトップにアイコンを作る"

[InstallDelete]
; 前の版のプログラムだけを消す。このアプリが入っている場所でなければ、何もしない
Type: filesandordirs; Name: "{app}\app"; Check: IsOurs
Type: filesandordirs; Name: "{app}\python"; Check: IsOurs
Type: filesandordirs; Name: "{app}\scanner"; Check: IsOurs
Type: filesandordirs; Name: "{app}\licenses"; Check: IsOurs

[Files]
Source: "{#Kit}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Flags: runminimized
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Flags: runminimized; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppName}.cmd"; Description: "アプリを開く"; WorkingDir: "{app}"; Flags: postinstall shellexec nowait skipifsilent runminimized

[Code]
var
  Ours: Integer;  // 0=まだ調べていない、1=このアプリがある、2=ない

function IsOurs: Boolean;
begin
  if Ours = 0 then
    if FileExists(ExpandConstant('{app}\version.json')) and FileExists(ExpandConstant('{app}\app\desktop.py')) then
      Ours := 1
    else
      Ours := 2;
  Result := Ours = 1;
end;

{ 動いているプログラムのファイルは、書き込みでは開けない。それを使って、アプリか共有が動いているかを見る }
function Running: Boolean;
var
  F: TFileStream;
  Name: String;
begin
  Result := False;
  Name := ExpandConstant('{app}\python\pythonw.exe');
  if FileExists(Name) then
  begin
    try
      F := TFileStream.Create(Name, fmOpenReadWrite or fmShareDenyNone);
      F.Free;
    except
      Result := True;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if Running then
    Result := 'アプリか共有が動いています。「共有」の画面で共有を止め、アプリの窓を閉じてから、もう一度行ってください。';
end;

function InitializeUninstall: Boolean;
begin
  Result := not Running;
  if not Result then
    SuppressibleMsgBox('アプリか共有が動いています。「共有」の画面で共有を止め、アプリの窓を閉じてから、もう一度行ってください。',
      mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    SuppressibleMsgBox('登録したデータは消していません。' + #13#10 + ExpandConstant('{localappdata}\labdata') + #13#10 +
      '要らなくなったときは、このフォルダを消してください。', mbInformation, MB_OK, IDOK);
end;
