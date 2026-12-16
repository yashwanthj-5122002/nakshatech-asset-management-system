@echo off
rem Double-click to read a backup in Excel. The live ERP is not touched.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0recovery-tools\View-Backup.ps1"
echo.
pause
