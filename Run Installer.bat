@echo off
rem Start the JMI installer wizard
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launchers\run.ps1" %*
if errorlevel 1 (echo. & echo ==^> FAILED - read the messages above.) else (echo. & echo ==^> Finished successfully.)
pause
