; Package the PyInstaller one-directory build as an offline, per-user setup.
!define APP_NAME "Lady Bird Lake Vegetation Calculator"
!define APP_EXE "${APP_NAME}.exe"

!ifndef APP_DIR
  !define APP_DIR "build\public-release-system\dist\${APP_NAME}"
!endif
!ifndef SETUP_EXE
  !define SETUP_EXE "build\public-release-system\LadyBirdLakeVegetationCalculator-Setup.exe"
!endif

!if ! /FileExists "${APP_DIR}\${APP_EXE}"
  !error "Build the Windows application before compiling setup."
!endif
!if ! /FileExists "${APP_DIR}\_internal\*"
  !error "Setup requires the Windows application's _internal folder."
!endif
!if /FileExists "${APP_DIR}\_internal\VCRUNTIME140.dll"
  !error "Build the system-runtime application before compiling setup."
!endif

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "WordFunc.nsh"
!include "x64.nsh"

Name "${APP_NAME}"
OutFile "${SETUP_EXE}"
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
RequestExecutionLevel user
Unicode true
SetCompressor /SOLID zlib
SetOverwrite off

!define MUI_DIRECTORYPAGE_TEXT_TOP "Choose a new or empty folder for ${APP_NAME}."
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE VerifyDestination
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONEXCLAMATION "${APP_NAME} requires 64-bit Windows." /SD IDOK
    SetErrorLevel 3
    Abort
  ${EndIf}

  SetRegView 64
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Installed"
  ReadRegStr $1 HKLM "SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" "Version"
  SetRegView 32
  ${If} $0 == 1
  ${AndIf} $1 != ""
    StrCpy $2 $1 1
    ${If} $2 == "v"
      StrCpy $1 $1 "" 1
    ${EndIf}
    ${VersionCompare} "$1" "14.51.36247.0" $2
    ${If} $2 != 2
      Return
    ${EndIf}
  ${EndIf}

  MessageBox MB_YESNO|MB_ICONEXCLAMATION "Install the latest x64 Microsoft Visual C++ Redistributable, then run this setup again. Open Microsoft's download page?" /SD IDNO IDNO runtime_missing
  ExecShell "open" "https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/#latest-supported-redistributable-version"
  runtime_missing:
    SetErrorLevel 3
    Abort
FunctionEnd

Function VerifyDestination
  FindFirst $0 $1 "$INSTDIR\*"
  IfErrors destination_ok
  check_entry:
    StrCmp $1 "" finished
    StrCmp $1 "." next_entry
    StrCmp $1 ".." next_entry
    FindClose $0
    MessageBox MB_OK|MB_ICONEXCLAMATION "Choose a new or empty folder for ${APP_NAME}." /SD IDOK
    SetErrorLevel 2
    Abort
  next_entry:
    FindNext $0 $1
    Goto check_entry
  finished:
    FindClose $0
  destination_ok:
    ClearErrors
FunctionEnd

Section
  Call VerifyDestination
  SetErrorLevel 0
  SetOutPath "$INSTDIR"
  File /r "${APP_DIR}\*.*"
SectionEnd
