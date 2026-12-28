@echo off
setlocal
set "EXE=%~dp0Xbox Drive Manager.exe"
if exist "%EXE%" (
    start "" "%EXE%"
    exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0launcher.ps1"
exit /b
