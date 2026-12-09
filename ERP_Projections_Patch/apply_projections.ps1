param(
    [Parameter(Mandatory = $true)][string]$TargetPath,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'

$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$manifestPath = Join-Path $scriptRoot 'manifest.json'
if (-not (Test-Path $manifestPath)) { throw "manifest.json is missing next to this script." }

$target = (Resolve-Path $TargetPath).Path
Write-Host "Target project: $target"

foreach ($required in @('backend/app/main.py', 'backend/app', 'frontend/src')) {
    if (-not (Test-Path (Join-Path $target $required))) {
        throw "This does not look like the NakshaTech ERP project. Missing: $required"
    }
}

$manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
$problems = @()
foreach ($entry in $manifest.files) {
    $dest = Join-Path $target $entry.path
    if ($entry.action -eq 'modify') {
        if (-not (Test-Path $dest)) { $problems += "Missing file to patch: $($entry.path)"; continue }
        $hash = (Get-FileHash -Algorithm SHA256 $dest).Hash.ToLower()
        if ($hash -ne $entry.pre_sha256) { $problems += "Local changes detected in $($entry.path)" }
    }
    elseif ($entry.action -eq 'add') {
        if (Test-Path $dest) { $problems += "File already exists (would overwrite): $($entry.path)" }
    }
}

if ($problems.Count -gt 0) {
    Write-Host "Conflicts found:" -ForegroundColor Yellow
    $problems | ForEach-Object { Write-Host "  - $_" }
    if (-not $Force) { throw "Patch stopped. No file was changed. Use -Force only if you accept overwriting these files." }
    Write-Host "Continuing because -Force was given." -ForegroundColor Yellow
}

# Create the backup folder only after the conflict check, so a stopped run leaves no empty backup.
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backupDir = Join-Path $target "projection_patch_backup_$stamp"
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null

foreach ($entry in $manifest.files) {
    $src = Join-Path $scriptRoot ("files/" + $entry.path)
    $dest = Join-Path $target $entry.path
    $destDir = Split-Path -Parent $dest
    if (-not (Test-Path $destDir)) { New-Item -ItemType Directory -Path $destDir -Force | Out-Null }

    if (Test-Path $dest) {
        $backupPath = Join-Path $backupDir $entry.path
        $backupParent = Split-Path -Parent $backupPath
        if (-not (Test-Path $backupParent)) { New-Item -ItemType Directory -Path $backupParent -Force | Out-Null }
        Copy-Item $dest $backupPath
    }

    Copy-Item $src $dest -Force
    $newHash = (Get-FileHash -Algorithm SHA256 $dest).Hash.ToLower()
    if ($newHash -ne $entry.post_sha256) { throw "Copy verification failed for $($entry.path)" }
    Write-Host "  ok  $($entry.path)"
}

Write-Host ""
Write-Host "Files applied. Backup: $backupDir" -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1) Database (optional, startup also creates the tables):"
Write-Host "     psql `"`$env:DATABASE_URL`" -f `"$target/backend/migrations/20261209_projections_module.sql`""
Write-Host "  2) Rebuild the backend and frontend (docker compose up -d --build backend frontend)."
Write-Host "  3) Run: cd backend; .venv/Scripts/python.exe -m pytest tests/test_projections_module.py -q"
Write-Host "  4) Rollback if needed: rollback_projections.ps1 -TargetPath `"$target`""
