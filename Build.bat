@echo off
rem Dead Ball Zone Recompiled: one-click builder. Details: docs\builder.md
rem Runs builder\build.ps1 with PowerShell. "Bypass" applies to this one run only
rem and needs no admin rights. Options are passed through (see build.ps1).
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0builder\build.ps1" %*
set RC=%ERRORLEVEL%
if not "%DBZ_BUILDER_NOPAUSE%"=="1" pause
exit /b %RC%
