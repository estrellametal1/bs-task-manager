"""Generate the optional NSIS setup directly from the fully listed portable tree."""
from pathlib import Path
import hashlib, json, subprocess

def item(p):
    return dict(name=p.name,bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
def write(p,data):
    p.write_bytes((json.dumps(data,indent=2,sort_keys=True)+'\n').encode())
def package(release, nsis):
    release=Path(release).resolve()
    app=release/'BSTaskManager'
    manifest=release/'RELEASE_MANIFEST.json'
    mf=json.loads(manifest.read_bytes())
    ver=mf['version']
    if not all(n.isdigit() for n in ver.split('.')): raise ValueError(ver)
    files={p.relative_to(app).as_posix():p for p in app.rglob('*') if p.is_file()}
    if set(files)!=set(mf['bundled_files']): raise RuntimeError('Unlisted application files')
    for n,p in files.items():
        if item(p)['sha256']!=mf['bundled_files'][n]['sha256']:raise RuntimeError(n)
        if any(k in n for k in ('$', '"', '\n','..')): raise ValueError(n)
    output=release/f'BS-Task-Manager-{ver}-Windows-x64-Setup.exe'
    if output.exists():raise FileExistsError(output)
    script=Path(__file__).resolve().parent/'build'/'Setup.nsi'
    script.parent.mkdir(exist_ok=True)
    names=[p.relative_to(app) for p in files.values() if p.name!='BS Task Manager.exe']
    dirs=sorted({d for n in names for d in n.parents if d!=Path('.')},key=lambda d:(-len(d.parts),str(d)))
    purge='\n'.join('  Delete "$INSTDIR\\'+str(n)+'"' for n in names)
    purge+='\n'+'\n'.join('  RMDir "$INSTDIR\\'+str(d)+'"' for d in dirs)
    template=r'''# -*- coding: utf-8 -*-
Unicode True
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

Name "BS Task Manager (Standalone)"
OutFile "@OUT@"
InstallDir "$LOCALAPPDATA\Programs\EMP.BSTaskManager"
InstallDirRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "InstallLocation"
RequestExecutionLevel user
ManifestSupportedOS all
SetCompressor /SOLID lzma
SetDatablockOptimize on
ShowInstDetails show
ShowUninstDetails show
VIProductVersion "@V@.0"
VIAddVersionKey /LANG=1033 "ProductName" "BS Task Manager (Standalone)"
VIAddVersionKey /LANG=1033 "FileDescription" "Per-user setup for BS Task Manager (Standalone)"
VIAddVersionKey /LANG=1033 "FileVersion" "@V@"
VIAddVersionKey /LANG=1033 "ProductVersion" "@V@"
VIAddVersionKey /LANG=1033 "LegalCopyright" "EMP Software"
Var Extract
Var NoIcons
Var Params

!define MUI_ICON "@APP@\_internal\ancilla_bin\bs_task_manager.ico"
!define MUI_UNICON "@APP@\_internal\ancilla_bin\bs_task_manager.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "Install the portable Windows x64 hardware dashboard for your user account.$\r$\n$\r$\nPython is included. Project connections start unconfigured. NVIDIA tuning and ASUS fan controls require supported vendor software. No drivers or scheduled tasks are installed."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\BS Task Manager.exe"
!define MUI_FINISHPAGE_RUN_PARAMETERS '--data-dir $\"$LOCALAPPDATA\EMP.BSTaskManager$\"'
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_RUN_TEXT "Open BS Task Manager (Standalone)"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetShellVarContext current
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "This package requires Windows x64."
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "This release targets Windows 10 or newer."
    Abort
  ${EndIf}
  StrCpy $NoIcons "0"
  ${GetParameters} $Params
  StrCpy $Extract "0"
  ClearErrors
  ${GetOptions} $Params "/EXTRACTONLY" $0
  ${IfNot} ${Errors}
    StrCpy $Extract "1"
    StrCpy $NoIcons "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $Params "/NOICONS" $0
  ${IfNot} ${Errors}
    StrCpy $NoIcons "1"
  ${EndIf}
FunctionEnd

Section "Application (required)" Main
  SectionIn RO
  SetShellVarContext current
  IfFileExists "$INSTDIR\*.*" 0 empty
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "InstallLocation"
  ${If} $0 != $INSTDIR
    MessageBox MB_ICONSTOP "Choose an empty directory." /SD IDOK
    Abort
  ${EndIf}
  empty:
  SetOutPath "$INSTDIR"
  File /r "@APP@\*.*"
  ${If} $Extract == "1"
    Return
  ${EndIf}
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "DisplayName" "BS Task Manager (Standalone)"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "DisplayVersion" "@V@"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "DisplayIcon" "$INSTDIR\BS Task Manager.exe,0"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "NoRepair" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "EstimatedSize" @SIZE@
  ${If} $NoIcons != "1"
    CreateDirectory "$SMPROGRAMS\BS Task Manager (Standalone)"
    CreateShortcut "$SMPROGRAMS\BS Task Manager (Standalone)\BS Task Manager (Standalone).lnk" "$INSTDIR\BS Task Manager.exe" '--data-dir "$LOCALAPPDATA\EMP.BSTaskManager"'
    CreateShortcut "$SMPROGRAMS\BS Task Manager (Standalone)\Uninstall.lnk" "$INSTDIR\Uninstall.exe"
  ${EndIf}
SectionEnd

Section /o "Desktop shortcut" Desktop
  ${If} $NoIcons != "1"
    IfFileExists "$DESKTOP\BS Task Manager (Standalone).lnk" desk_done 0
    ClearErrors
    CreateShortcut "$DESKTOP\BS Task Manager (Standalone).lnk" "$INSTDIR\BS Task Manager.exe" '--data-dir "$LOCALAPPDATA\EMP.BSTaskManager"'
    ${IfNot} ${Errors}
      WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "DesktopShortcut" 1
    ${EndIf}
    desk_done:
  ${EndIf}
SectionEnd

Function un.onInit
  SetShellVarContext current
FunctionEnd

Section "Uninstall"
  SetShellVarContext current
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "InstallLocation"
  ${If} $0 != $INSTDIR
    Abort
  ${EndIf}
  IfFileExists "$INSTDIR\PACKAGE_MANIFEST.json" +3 0
    MessageBox MB_ICONSTOP "Package manifest is missing. No files were removed."
    Abort
  ; The app verifies executable/build/process/data identity before honoring --stop.
  ExecWait '"$INSTDIR\BS Task Manager.exe" --stop --data-dir "$LOCALAPPDATA\EMP.BSTaskManager"' $0
  ClearErrors
  Delete "$INSTDIR\BS Task Manager.exe"
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "Use Settings > Exit this Task Manager, then run Uninstall again. No remaining application files were removed."
    Abort
  ${EndIf}
@PURGE@
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "InstallLocation"
  ${If} $0 == $INSTDIR
    Delete "$SMPROGRAMS\BS Task Manager (Standalone)\BS Task Manager (Standalone).lnk"
    Delete "$SMPROGRAMS\BS Task Manager (Standalone)\Uninstall.lnk"
    RMDir "$SMPROGRAMS\BS Task Manager (Standalone)"
    ReadRegDWORD $1 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager" "DesktopShortcut"
    ${If} $1 == 1
      Delete "$DESKTOP\BS Task Manager (Standalone).lnk"
    ${EndIf}
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\EMP.BSTaskManager"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  ; Remove only empty directories; user-created files and data are retained.
  RMDir "$INSTDIR"
SectionEnd
'''
    for k,v in {'OUT':output,'APP':app,'V':ver,'PURGE':purge,'SIZE':sum(f.stat().st_size for f in files.values())//1024}.items():
        template=template.replace('@'+k+'@',str(v))
    script.write_bytes(template.encode('utf-8-sig'))
    subprocess.run([str(nsis),'/V2',str(script)],check=True)
    mf['installer']=item(output)
    write(manifest,mf)
    receipt=release/'BUILD_RECEIPT.json'
    rc=json.loads(receipt.read_bytes())
    rc['outputs'].append(mf['installer'])
    write(receipt,rc)
    print('Setup compiled',mf['installer'])

if __name__=='__main__':
    import sys
    package(Path(sys.argv[1]),Path(sys.argv[2]))
