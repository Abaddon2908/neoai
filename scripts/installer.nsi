; Установщик NeoAI (NSIS). Собирается scripts/build-local-exe.sh (Linux, кросс-сборка)
; Ожидает подготовленную папку STAGE: NeoAI.exe, WebView2Loader.dll, папки core и tools
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"

!ifndef STAGE
  !define STAGE "stage"
!endif
!ifndef OUTFILE
  !define OUTFILE "NeoAI-Setup.exe"
!endif
!define APPNAME "NeoAI"
!define VERSION "0.1.4"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\NeoAI"
!define WV2KEY "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\NeoAI"
InstallDirRegKey HKCU "Software\NeoAI" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
BrandingText "NeoAI ${VERSION}"
VIProductVersion "0.1.4.0"
VIAddVersionKey "ProductName" "NeoAI"
VIAddVersionKey "FileDescription" "Установщик NeoAI"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "NeoAI"

!define MUI_ICON "${STAGE}\icon.ico"
!define MUI_UNICON "${STAGE}\icon.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\NeoAI.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Запустить NeoAI"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

Function .onInit
  ; закрыть запущенную копию, чтобы файлы можно было заменить
  nsExec::Exec 'taskkill /IM NeoAI.exe /F'
  Sleep 2500
FunctionEnd

Section "NeoAI" SecMain
  SetOutPath "$INSTDIR"
  ; старая версия ядра удаляется целиком, данные пользователя (%LOCALAPPDATA%\NeoAI) не затрагиваются
  RMDir /r "$INSTDIR\core"
  File /r "${STAGE}\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\NeoAI" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "NeoAI"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "NeoAI"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\NeoAI.exe"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  CreateDirectory "$SMPROGRAMS\NeoAI"
  CreateShortcut "$SMPROGRAMS\NeoAI\NeoAI.lnk" "$INSTDIR\NeoAI.exe"
  CreateShortcut "$SMPROGRAMS\NeoAI\Удалить NeoAI.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\NeoAI.lnk" "$INSTDIR\NeoAI.exe"

  ; WebView2 есть в Windows 11 и в обновлённой Windows 10
  ReadRegStr $0 HKLM "${WV2KEY}" "pv"
  ReadRegStr $1 HKCU "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
  ${If} $0 == ""
  ${AndIf} $1 == ""
    MessageBox MB_YESNO|MB_ICONINFORMATION "Для работы интерфейса NeoAI нужен компонент Microsoft Edge WebView2, он не найден.$\n$\nОткрыть страницу загрузки Microsoft (бесплатно)?" IDNO +2
      ExecShell "open" "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
  ${EndIf}
SectionEnd

Section "Uninstall"
  nsExec::Exec 'taskkill /IM NeoAI.exe /F'
  Sleep 3000 ; ядро само завершается через 2 с после закрытия NeoAI.exe
  RMDir /r "$INSTDIR\core"
  RMDir /r "$INSTDIR\tools"
  Delete "$INSTDIR\*.*"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\NeoAI\*.lnk"
  RMDir "$SMPROGRAMS\NeoAI"
  Delete "$DESKTOP\NeoAI.lnk"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\NeoAI"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "NeoAI"
  MessageBox MB_YESNO "Удалить также модели, чаты и настройки (%LOCALAPPDATA%\NeoAI)?" IDNO +2
    RMDir /r "$LOCALAPPDATA\NeoAI"
SectionEnd
