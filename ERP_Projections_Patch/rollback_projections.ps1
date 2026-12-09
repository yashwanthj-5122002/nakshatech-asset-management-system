param(
    [Parameter(Mandatory = $true)][string]$TargetPath,
    [string]$BackupPath
)
$ErrorActionPreference = 'Stop'

$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = (Resolve-Path $TargetPath).Path
$manifest = Get-Content (Join-Path $scriptRoot 'manifest.json') -Raw | ConvertFrom-Json

if (-not $BackupPath) {
    $latest = Get-ChildItem $target -Directory -Filter 'projection_patch_backup_*' |
        Where-Object { @(Get-ChildItem $_.FullName -Recurse -File).Count -gt 0 } |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $latest) { throw "No usable projection_patch_backup_* folder found in $target. Pass -BackupPath." }
    $BackupPath = $latest.FullName
}
$BackupPath = (Resolve-Path $BackupPath).Path
Write-Host "Restoring from: $BackupPath"

$missing = @()
foreach ($entry in $manifest.files) {
    $dest = Join-Path $target $entry.path
    $saved = Join-Path $BackupPath $entry.path
    if (Test-Path $saved) {
        Copy-Item $saved $dest -Force
        Write-Host "  restored $($entry.path)"
    }
    elseif ($entry.action -eq 'add' -and (Test-Path $dest)) {
        Remove-Item $dest -Force
        Write-Host "  removed  $($entry.path) (added by the patch)"
    }
    elseif ($entry.action -eq 'modify' -and (Test-Path $dest)) {
        $missing += $entry.path
    }
}

if ($missing.Count -gt 0) {
    Write-Host "No backup copy for these edited files. Restore them from Git (git checkout -- <file>):" -ForegroundColor Yellow
    $missing | ForEach-Object { Write-Host "  - $_" }
}

foreach ($dir in @('backend/app/modules/projections', 'frontend/src/features/projections')) {
    $full = Join-Path $target $dir
    if ((Test-Path $full) -and @(Get-ChildItem $full -Recurse -File).Count -eq 0) { Remove-Item $full -Recurse -Force }
}

Write-Host ""
Write-Host "Source files restored. Database data is NOT changed by this script." -ForegroundColor Green
Write-Host "To drop the six projection tables (export prj_* data first):"
Write-Host "  psql `"`$env:DATABASE_URL`" -f `"$scriptRoot/migrations/20261209_projections_module_rollback.sql`""
