param(
    [string[]]$ExtraIPs = @()
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$openssl = (Get-Command openssl -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
if (!$openssl) {
    $candidates = @(
        'C:\Users\Admin\miniconda3\Library\bin\openssl.exe',
        'C:\Program Files\Git\usr\bin\openssl.exe',
        'C:\Program Files\OpenSSL-Win64\bin\openssl.exe'
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $openssl = $c; break }
    }
}
if (!$openssl) { throw 'openssl.exe not found. Install mkcert or OpenSSL.' }

$ips = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*'
} | Select-Object -ExpandProperty IPAddress) + $ExtraIPs | Select-Object -Unique

New-Item -ItemType Directory -Force certs | Out-Null

# 1. Create reusable local Root CA if missing
if (!(Test-Path 'certs\rootCA.pem') -or !(Test-Path 'certs\rootCA-key.pem')) {
    Write-Host 'Generating local Root CA (certs\rootCA.pem)...'
    $caConf = @"
[req]
distinguished_name = dn
x509_extensions = v3_ca
prompt = no
[dn]
CN = ISL-Multi360 Local Root CA
O = ISL-Multi360 Studio
[v3_ca]
basicConstraints = critical, CA:TRUE
keyUsage = critical, digitalSignature, cRLSign, keyCertSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always,issuer
"@
    Set-Content -Path 'certs\ca.cnf' -Value $caConf -Encoding ASCII
    & $openssl req -x509 -new -nodes -newkey rsa:2048 -keyout certs\rootCA-key.pem -out certs\rootCA.pem -days 825 -sha256 -config certs\ca.cnf
    if ($LASTEXITCODE) { throw 'Failed to generate Root CA' }
}

# 2. Build SAN config for all detected LAN IPs + localhost
$sanLines = @('DNS.1 = localhost', 'IP.1 = 127.0.0.1')
$idx = 2
foreach ($ip in $ips) {
    $sanLines += "IP.$idx = $ip"
    $idx++
}
$sanBlock = $sanLines -join "`r`n"

$srvConf = @"
[req]
distinguished_name = dn
req_extensions = v3_req
prompt = no
[dn]
CN = ISL-Multi360 LAN Server
O = ISL-Multi360 Studio
[v3_req]
basicConstraints = CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = @alt_names
[alt_names]
$sanBlock
"@
Set-Content -Path 'certs\server.cnf' -Value $srvConf -Encoding ASCII

Write-Host "Generating LAN HTTPS certificate for IPs: $($ips -join ', '), 127.0.0.1, localhost..."
& $openssl req -new -nodes -newkey rsa:2048 -keyout lan-key.pem -out certs\server.csr -config certs\server.cnf
if ($LASTEXITCODE) { throw 'Failed to generate CSR' }

& $openssl x509 -req -in certs\server.csr -CA certs\rootCA.pem -CAkey certs\rootCA-key.pem -CAcreateserial -out lan.pem -days 365 -sha256 -extfile certs\server.cnf -extensions v3_req
if ($LASTEXITCODE) { throw 'Failed to sign server cert' }

Write-Host ''
Write-Host 'HTTPS certificates generated successfully:'
Write-Host '  Server cert : lan.pem'
Write-Host '  Server key  : lan-key.pem'
Write-Host '  Phone CA    : certs\rootCA.pem  (copy ONLY this public file to your 3 phones to trust HTTPS)'
