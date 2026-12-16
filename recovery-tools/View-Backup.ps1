# Opens an encrypted recovery point as a readable Excel file, then deletes the readable copy.
# The backup is unlocked in a temporary, network-isolated database. The live ERP is never contacted,
# and the vault is mounted read-only. The recovery key must be entered every time: it is never read
# from this PC's key folder, shown on screen, or written to disk.
[CmdletBinding()]
param(
    [string]$Point = '',
    [switch]$NoOpen
)

$repo = Split-Path -Parent $PSScriptRoot
$project = 'nakshatech_asset_management_local_master'
$drive = [IO.Path]::GetPathRoot($repo)
$vault = Join-Path $drive 'NakshaTech_ERP_Recovery_Vault'
$envFile = Join-Path $repo '.env'
if (Test-Path -LiteralPath $envFile) {
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^RECOVERY_VAULT_HOST_PATH=(.+)$') { $vault = $Matches[1].Trim() }
    }
}
$output = Join-Path $drive 'NakshaTech_Readable_Backup'
$id = [guid]::NewGuid().ToString('N').Substring(0, 8)
$network = "nk-view-$id"
$database = "nk-view-db-$id"
$password = [guid]::NewGuid().ToString('N')
$url = "postgresql://viewer:$password@${database}:5432"
$file = $null
$key = $null
$exitCode = 1

function Read-Key {
    $prompt = 'Enter the recovery key (right-click to paste; nothing is shown), then press Enter'
    if ([Console]::IsInputRedirected) { return ([string](Read-Host $prompt)).Trim() }
    $secure = Read-Host $prompt -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}

# Same fingerprint the worker stores in each manifest, so a wrong key is refused at once.
function Get-KeyId([string]$Text) {
    try { $bytes = [Convert]::FromBase64String($Text) } catch { return '' }
    if ($bytes.Length -ne 32) { return '' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = $sha.ComputeHash([Text.Encoding]::ASCII.GetBytes('nakshatech-key-id') + $bytes) } finally { $sha.Dispose() }
    return ([BitConverter]::ToString($hash) -replace '-', '').Substring(0, 16).ToLowerInvariant()
}

try {
    docker info --format '{{.ServerVersion}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Open Docker Desktop, wait until it has started, then try again.' }

    $points = @(Get-ChildItem -LiteralPath (Join-Path $vault 'points') -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^RP_\d{8}T\d{6}Z$' } | Sort-Object Name -Descending)
    if (-not $points.Count) { throw "No backups were found in $vault" }

    if (-not $Point) {
        Write-Host ''
        Write-Host 'Available backups (newest first):' -ForegroundColor Cyan
        for ($i = 0; $i -lt $points.Count; $i++) {
            $time = [DateTime]::ParseExact($points[$i].Name.Substring(3, 15), 'yyyyMMddTHHmmss', [Globalization.CultureInfo]::InvariantCulture,
                [Globalization.DateTimeStyles]'AssumeUniversal')
            Write-Host ('{0,4}.  {1}' -f ($i + 1), $time.ToString('ddd dd MMM yyyy, hh:mm tt'))
        }
        Write-Host ''
        $answer = (Read-Host 'Type a number and press Enter (just Enter = newest)').Trim()
        if (-not $answer) { $answer = '1' }
        $number = 0
        if (-not [int]::TryParse($answer, [ref]$number) -or $number -lt 1 -or $number -gt $points.Count) { throw "There is no backup number '$answer'." }
        $Point = $points[$number - 1].Name
    }
    if ($points.Name -notcontains $Point) { throw "Backup not found: $Point" }

    $expected = (Get-Content -LiteralPath (Join-Path $vault "points\$Point\manifest.json") -Raw -Encoding UTF8 | ConvertFrom-Json).key_id
    foreach ($try in 1..3) {
        $entered = Read-Key
        if ($entered -and (Get-KeyId $entered) -eq $expected) { $key = $entered; break }
        Write-Host "Wrong recovery key. Attempts left: $(3 - $try)" -ForegroundColor Red
    }
    $entered = $null
    if (-not $key) { throw 'The recovery key was not correct. Nothing was unlocked.' }

    Write-Host ''
    Write-Host "Unlocking $Point. This can take a minute..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Path $output -Force | Out-Null
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    icacls.exe $output /inheritance:r /grant:r "${me}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null

    docker network create --internal $network | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the temporary network.' }
    docker run -d --name $database --network $network --tmpfs /var/lib/postgresql/data -e POSTGRES_USER=viewer -e "POSTGRES_PASSWORD=$password" postgis/postgis:16-3.4 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not start the temporary database.' }
    $ready = $false
    foreach ($attempt in 1..60) {
        # TCP only answers once first-time setup has finished.
        docker exec $database pg_isready -q -h 127.0.0.1 -U viewer
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'The temporary database did not start in time.' }

    # The key goes in by stdin and exists only in the container's memory (/dev/shm).
    $key | docker run -i --rm --network $network -v "${vault}:/vault:ro" -e RECOVERY_VAULT_ROOT=/vault -e RECOVERY_KEY_FILE=/dev/shm/k -e "RESTORE_DATABASE_URL=$url/postgres" --entrypoint sh "$project-backup-worker" -c 'umask 077; cat > /dev/shm/k; exec python scripts/recovery_worker.py restore $0 --new-database erp_view' $Point
    if ($LASTEXITCODE -ne 0) { throw 'The backup could not be unlocked. See the message above.' }

    $name = "ERP_Data_${Point}_$(Get-Date -Format 'HHmmss').xlsx"
    docker run --rm --network $network -v "${PSScriptRoot}:/tools:ro" -v "${output}:/out" "$project-backend" python /tools/export_to_excel.py "$url/erp_view" "/out/$name"
    if ($LASTEXITCODE -ne 0) { throw 'The Excel file could not be created. See the message above.' }
    $file = Join-Path $output $name
    $exitCode = 0
}
catch {
    Write-Host ''
    Write-Host "FAILED: $($_.Exception.Message)" -ForegroundColor Red
}
finally {
    $key = $null
    # Only this run's uniquely named temporary container and network.
    if (docker ps -aq --filter "name=^$database$") { docker rm -f $database | Out-Null }
    if (docker network ls -q --filter "name=^$network$") { docker network rm $network | Out-Null }
}

if ($file) {
    Write-Host ''
    Write-Host "Ready: $file" -ForegroundColor Green
    Write-Host 'This copy is NOT encrypted. Passwords and login secrets are left out.'
    if (-not $NoOpen) { Invoke-Item -LiteralPath $file }
    Write-Host ''
    $answer = (Read-Host 'When finished, close Excel and press Enter to DELETE this readable copy (type K to keep it)').Trim()
    if ($answer -notmatch '^k') {
        while (Test-Path -LiteralPath $file) {
            try { Remove-Item -LiteralPath $file -Force -ErrorAction Stop }
            catch {
                $again = Read-Host 'The file is still open. Close Excel and press Enter to try again (type K to keep it)'
                if ($again -match '^k') { break }
            }
        }
    }
    if (Test-Path -LiteralPath $file) { Write-Host "Kept: $file. Delete it yourself when finished." -ForegroundColor Yellow }
    else { Write-Host 'Readable copy deleted. The encrypted backup is unchanged.' -ForegroundColor Green }
}
exit $exitCode
