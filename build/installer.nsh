; Proxima - custom NSIS installer/uninstaller behavior.
;
; Wired via package.json -> build.nsis.include.

!macro customUnInstall
  ; An update runs the old uninstaller first; skip the data prompt.
  ${if} ${isUpdated}
    Goto proxima_done
  ${endif}
  ; Ask once. /SD IDNO => silent uninstall keeps data by default.
  MessageBox MB_YESNO|MB_ICONQUESTION \
    "Also remove all Proxima data and settings?$\r$\n$\r$\nThis deletes your settings, saved API keys, the downloaded Python runtime, and the agent's memory and browser logins. Choose No to keep them for a future reinstall.$\r$\n$\r$\n(Files the agent created in your home 'Proxima' folder are NOT touched.)" \
    /SD IDNO IDYES proxima_purge IDNO proxima_keep
  proxima_purge:
    DetailPrint "Removing Proxima data..."
    ; In all-users mode $APPDATA and $LOCALAPPDATA point at ProgramData.
    SetShellVarContext current
    ; Electron userData (Roaming): settings, py-env, py-runtime, API keys, CLI bin.
    RMDir /r "$APPDATA\Proxima"
    ; Any local-appdata footprint (defensive; normally unused).
    RMDir /r "$LOCALAPPDATA\Proxima"
    ; Defensive: cover a lowercase app-name folder (dev/name variance).
    RMDir /r "$APPDATA\proxima"
    RMDir /r "$LOCALAPPDATA\proxima"
    ; Agent data.
    RMDir /r "$PROFILE\.proxima-agent"
    ; Legacy agent files; the folder is removed only if empty.
    Delete "$PROFILE\.proxima\skills.db"
    Delete "$PROFILE\.proxima\skills.db-wal"
    Delete "$PROFILE\.proxima\skills.db-shm"
    RMDir /r "$PROFILE\.proxima\telemetry"
    RMDir "$PROFILE\.proxima"
    ${if} $installMode == "all"
      SetShellVarContext all
    ${endif}
    DetailPrint "Proxima data removed."
    Goto proxima_done
  proxima_keep:
    DetailPrint "Proxima data preserved for a future reinstall."
  proxima_done:
!macroend