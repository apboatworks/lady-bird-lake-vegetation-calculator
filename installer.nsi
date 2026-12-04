; Package the PyInstaller one-directory build as an offline, per-user setup.
!define APP_NAME "Lady Bird Lake Vegetation Calculator"
!define APP_EXE "${APP_NAME}.exe"

!ifndef APP_DIR
  !define APP_DIR "build\public-release\dist\${APP_NAME}"
!endif
!ifndef SETUP_EXE
  !define SETUP_EXE "build\public-release\LadyBirdLakeVegetationCalculator-Setup.exe"
!endif

!if ! /FileExists "${APP_DIR}\${APP_EXE}"
  !error "Build the Windows application before compiling setup."
!endif
!if ! /FileExists "${APP_DIR}\_internal\*"
  !error "Setup requires the Windows application's _internal folder."
!endif

!include "MUI2.nsh"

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
