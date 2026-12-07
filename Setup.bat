@echo off
rem Install the installer project's Python env and packages
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launchers\setup.ps1" %*
if errorlevel 1 (echo. & echo ==^> FAILED - read the messages above.) else (echo. & echo ==^> Finished successfully.)
pause
