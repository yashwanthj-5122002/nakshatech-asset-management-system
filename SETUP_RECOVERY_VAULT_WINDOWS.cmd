@echo off
setlocal EnableExtensions
cd /d "%~dp0"
rem Creates the vault folders and key, then starts ONLY the backup worker.
rem The running ERP, its database and its volumes are not restarted or changed.

if exist ".env" for /f "usebackq tokens=1,* delims==" %%a in (".env") do (
  if /i "%%a"=="RECOVERY_VAULT_HOST_PATH" if not defined RECOVERY_VAULT_HOST_PATH set "RECOVERY_VAULT_HOST_PATH=%%b"
  if /i "%%a"=="RECOVERY_KEY_HOST_DIR" if not defined RECOVERY_KEY_HOST_DIR set "RECOVERY_KEY_HOST_DIR=%%b"
)
if not defined RECOVERY_VAULT_HOST_PATH set "RECOVERY_VAULT_HOST_PATH=%~d0/NakshaTech_ERP_Recovery_Vault"
if not defined RECOVERY_KEY_HOST_DIR set "RECOVERY_KEY_HOST_DIR=%~d0/NakshaTech_ERP_Recovery_Key"
if not exist "%RECOVERY_VAULT_HOST_PATH%" mkdir "%RECOVERY_VAULT_HOST_PATH:/=\%"
if not exist "%RECOVERY_KEY_HOST_DIR%" mkdir "%RECOVERY_KEY_HOST_DIR:/=\%"

docker compose build backup-worker || goto :failed
if not exist "%RECOVERY_KEY_HOST_DIR%/recovery.key" (
  docker compose run --rm --no-deps -v "%RECOVERY_KEY_HOST_DIR%:/newkey" -e RECOVERY_KEY_FILE=/newkey/recovery.key backup-worker keygen || goto :failed
  icacls "%RECOVERY_KEY_HOST_DIR:/=\%" /inheritance:r /grant:r "%USERDOMAIN%\%USERNAME%:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" >nul
)
docker compose up -d --no-deps backup-worker || goto :failed

echo.
echo Backup worker started. Vault: %RECOVERY_VAULT_HOST_PATH%
echo IMPORTANT: copy %RECOVERY_KEY_HOST_DIR%/recovery.key to a safe place off this PC.
echo Without that key, no backup can ever be restored.
echo Progress: docker compose logs -f backup-worker
pause
exit /b 0

:failed
echo.
echo SETUP FAILED. The ERP was not changed.
pause
exit /b 1
