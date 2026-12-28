# Creates a localhost certificate outside the repository.
#   .\scripts\make-local-cert.ps1          create (keeps an existing one)
#   .\scripts\make-local-cert.ps1 -Trust   also trust it for the current Windows user
# Self-signed server certificate, not a CA: its key cannot sign other sites.
param(
    [string]$Directory = (Join-Path $env:LOCALAPPDATA 'NakshaAssetClone\certs'),
    [switch]$Trust
)
$ErrorActionPreference = 'Stop'
$crt = Join-Path $Directory 'localhost.crt'
$key = Join-Path $Directory 'localhost.key'

if (-not ((Test-Path $crt) -and (Test-Path $key))) {
    New-Item -ItemType Directory -Force $Directory | Out-Null
    $openssl = (Get-Command openssl -ErrorAction Stop).Source
    $ErrorActionPreference = 'Continue'   # openssl writes progress to stderr
    & $openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 825 -keyout $key -out $crt `
        -subj '/CN=localhost' `
        -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' `
        -addext 'basicConstraints=critical,CA:FALSE' `
        -addext 'keyUsage=critical,digitalSignature,keyEncipherment' `
        -addext 'extendedKeyUsage=serverAuth' 2>$null
    $ErrorActionPreference = 'Stop'
    if ($LASTEXITCODE -ne 0) { throw "openssl failed with exit code $LASTEXITCODE" }
}
Write-Output "Certificate: $crt"

if ($Trust) {
    # Windows shows a confirmation dialog that you must accept.
    certutil -user -addstore Root $crt
}
