# Read-only checks for the local HTTPS setup. Exit code 1 if any check fails.
#   .\scripts\verify-https.ps1
param([string]$Cert = (Join-Path $env:LOCALAPPDATA 'NakshaAssetClone\certs\localhost.crt'))
$ErrorActionPreference = 'Continue'
$script:failed = 0

function Test-Check([string]$Name, [bool]$Ok, [string]$Detail = '') {
    if ($Ok) { Write-Output "PASS  $Name" } else { $script:failed++; Write-Output "FAIL  $Name  $Detail" }
}
function Get-Status([string]$Url) {
    curl.exe -s -o NUL --path-as-is --ssl-no-revoke --cacert $Cert -w '%{http_code}' $Url
}
function Get-Headers([string]$Url) {
    (curl.exe -s -D - -o NUL --ssl-no-revoke --cacert $Cert $Url) -join "`n"
}

$p = 'https://localhost:8188'
$d = 'https://localhost:8189'
$openssl = (Get-Command openssl).Source

foreach ($port in 8188, 8189) {
    foreach ($v in @('tls1_2', 'tls1_3', 'tls1_1')) {
        $out = ('' | & $openssl s_client -connect "localhost:$port" "-$v" -CAfile $Cert -verify_return_error 2>&1) -join "`n"
        $connected = $out -match 'Verify return code: 0' -and $out -notmatch 'Cipher is \(NONE\)'
        if ($v -eq 'tls1_1') { Test-Check "$port refuses TLS 1.1" (-not $connected) }
        else { Test-Check "$port accepts $v with trusted chain" $connected }
    }
}

$h = Get-Headers "$p/"
foreach ($header in 'Strict-Transport-Security: max-age=0', "Content-Security-Policy: default-src 'self'; script-src 'self';",
    'X-Content-Type-Options: nosniff', 'X-Frame-Options: SAMEORIGIN', 'Referrer-Policy:', 'Permissions-Policy:', 'Cache-Control: no-cache') {
    Test-Check "header $header" $h.Contains($header)
}
Test-Check 'Nginx version hidden' ($h -notmatch 'nginx/\d')
$api = Get-Headers "$p/api/health"
Test-Check 'API CSP is framing only' $api.Contains("Content-Security-Policy: frame-ancestors 'self'`n")
Test-Check 'API keeps no-store' ($api -match 'no-store')
Test-Check 'API has one X-Frame-Options' (([regex]::Matches($api, '(?i)x-frame-options')).Count -eq 1)

foreach ($path in '/', '/login', '/client-feedback/abc_-123', '/travel-km/1', '/api/health', '/nakshatech-logo.png') {
    $s = Get-Status "$p$path"; Test-Check "200 $path" ($s -eq '200') $s
}
foreach ($path in '/src/main.tsx', '/src/lib/api.ts', '/src/main.tsx?raw', '/%73rc/main.tsx', '//src/main.tsx', '/x/../src/main.tsx',
    '/@vite/client', '/@react-refresh', '/@fs/app/package.json', '/@id/react', '/node_modules/.vite/deps/react.js',
    '/.env', '/.env?raw', '/.git/config', '/.htaccess', '/package.json', '/vite.config.ts', '/tsconfig.json', '/main.tsx',
    '/assets/index.js.map', '/localhost.key', '/certs/localhost.key', '/nginx.conf', '/design-reference.png', '/50x.html') {
    $s = Get-Status "$p$path"; Test-Check "404 $path" ($s -eq '404') $s
}

$r = curl.exe -s -o NUL --ssl-no-revoke --cacert $Cert -w '%{http_code} %{redirect_url}' "$p/api/health/"
Test-Check 'API redirect keeps https and port' ($r -eq '307 https://localhost:8188/api/health') $r
foreach ($port in 8188, 8189) {
    $r = curl.exe -s -o NUL -w '%{http_code} %{redirect_url}' "http://localhost:$port/login"
    Test-Check "plain http on $port redirects" ($r -eq "301 https://localhost:$port/login") $r
}

$cors = (curl.exe -s -D - -o NUL --ssl-no-revoke --cacert $Cert -H 'Origin: https://evil.example' "$p/api/health") -join "`n"
Test-Check 'CORS: foreign origin not allowed' ($cors -notmatch '(?i)access-control-allow-origin')

$s = Get-Status "$d/src/main.tsx"; Test-Check 'dev serves source' ($s -eq '200') $s
$s = Get-Status "$d/api/health"; Test-Check 'dev proxies API' ($s -eq '200') $s
$s = Get-Status 'http://localhost:3200/'; Test-Check 'dev port 3200 unchanged' ($s -eq '200') $s

$ports = docker ps --filter 'name=nakshatech_asset_management_local_master' --format '{{.Ports}}'
Test-Check 'published ports are loopback only' (-not ($ports -match '0\.0\.0\.0|\[::\]'))

if ($script:failed) { Write-Output "$script:failed check(s) failed"; exit 1 }
Write-Output 'All checks passed'
