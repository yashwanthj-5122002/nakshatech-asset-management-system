# Applies the login security feature to this project:
#   1. session expiry (SESSION_EXPIRY_MINUTES)
#   2. temporary lockout for 90 seconds after 5 wrong passwords
#
# Run it from the project root:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\apply_login_security.ps1
#
# It is safe to run more than once. It changes no user data.

param(
    [switch]$SkipDatabase
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$patch = Join-Path $PSScriptRoot 'login_security.diff'
if (-not (Test-Path -LiteralPath $patch)) {
    throw "Missing patch file: $patch"
}

# These strings exist only after the patch is applied.
$markers = [ordered]@{
    'backend/app/core/config.py'           = 'session_expiry_minutes'
    'backend/app/core/security.py'         = 'settings.session_expiry_minutes'
    'backend/app/models/entities.py'       = 'failed_login_attempts'
    'backend/app/api/router.py'            = 'Brute-force protection'
    'frontend/src/lib/api.ts'              = 'isSessionExpired'
    'frontend/src/context/AuthContext.tsx' = 'tokenExpiresAt'
    'frontend/src/pages/LoginPage.tsx'     = 'lockRemaining'
}

function Test-CodeApplied {
    foreach ($file in $markers.Keys) {
        $path = Join-Path $PSScriptRoot $file
        if (-not (Test-Path -LiteralPath $path)) { return $false }
        $text = Get-Content -LiteralPath $path -Raw
        if ($text -notlike "*$($markers[$file])*") { return $false }
    }
    return $true
}

Write-Host '[1/3] Checking the code...' -ForegroundColor Cyan
if (Test-CodeApplied) {
    Write-Host '      The code is already in place. No file was changed.' -ForegroundColor Green
} else {
    git apply --check $patch
    if ($LASTEXITCODE -ne 0) {
        throw 'The patch does not apply to this copy. Run: git apply --check login_security.diff'
    }
    git apply $patch
    if ($LASTEXITCODE -ne 0) { throw 'git apply failed.' }
    Write-Host '      Patch applied to 10 files.' -ForegroundColor Green
}

Write-Host '[2/3] Adding the two columns to the database...' -ForegroundColor Cyan
if ($SkipDatabase) {
    Write-Host '      Skipped, because -SkipDatabase was given.' -ForegroundColor Yellow
} else {
    $sql = Join-Path $PSScriptRoot 'backend/migrations/20261210_login_lockout.sql'
    $dbUser = (docker compose exec -T db printenv POSTGRES_USER).Trim()
    $dbName = (docker compose exec -T db printenv POSTGRES_DB).Trim()
    if ([string]::IsNullOrWhiteSpace($dbUser) -or [string]::IsNullOrWhiteSpace($dbName)) {
        throw 'Could not read the database name and user. Is the db container running? Run: docker compose up -d'
    }

    Get-Content -LiteralPath $sql -Raw | docker compose exec -T db psql -U $dbUser -d $dbName -v ON_ERROR_STOP=1 -f -
    if ($LASTEXITCODE -ne 0) { throw 'The database change failed. Read the error above.' }

    $check = docker compose exec -T db psql -U $dbUser -d $dbName -tAc "select column_name from information_schema.columns where table_name='users' and column_name in ('failed_login_attempts','locked_until')"
    Write-Host "      Columns now in the users table: $($check -join ', ')" -ForegroundColor Green
}

Write-Host '[3/3] Restarting the backend and the frontend...' -ForegroundColor Cyan
docker compose restart backend frontend
if ($LASTEXITCODE -ne 0) {
    Write-Host '      Restart failed. Do it yourself: docker compose restart backend frontend' -ForegroundColor Yellow
} else {
    Write-Host '      Both are restarted. Open http://localhost:3100' -ForegroundColor Green
}

Write-Host ''
Write-Host 'Test it:' -ForegroundColor White
Write-Host '  - Enter a wrong password 5 times. The button then shows "Locked, wait 90s".'
Write-Host '  - The correct password also fails while the lock is on.'
Write-Host '  - After the time in SESSION_EXPIRY_MINUTES, the user is signed out.'
Write-Host ''
Write-Host 'Optional settings in .env (the defaults are shown):'
Write-Host '  SESSION_EXPIRY_MINUTES=480'
Write-Host '  LOGIN_MAX_FAILED_ATTEMPTS=5'
Write-Host '  LOGIN_LOCKOUT_SECONDS=90'
