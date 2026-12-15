param(
    [string]$DataRoot="$PSScriptRoot\data",
    [string]$Cert="",
    [string]$Key="",
    [string]$Token="",
    [switch]$Http
)
$ErrorActionPreference='Stop'; Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force $DataRoot | Out-Null
$env:ISL_DATA=(Resolve-Path $DataRoot).Path
if(!$Token){$Token=[Guid]::NewGuid().ToString('N').Substring(0,16)}
$env:ISL_TOKEN=$Token
if(!$Http -and !$Cert -and !$Key -and (Test-Path "$PSScriptRoot\lan.pem") -and (Test-Path "$PSScriptRoot\lan-key.pem")){
    $Cert="$PSScriptRoot\lan.pem"
    $Key="$PSScriptRoot\lan-key.pem"
}
$scheme = if($Cert -and $Key){'https'}else{'http'}
$env:ISL_SCHEME=$scheme
$env:ISL_PORT='8000'
Write-Host "========================================="
Write-Host "SESSION TOKEN : $Token"
Write-Host "DATA ROOT     : $env:ISL_DATA"
Write-Host "DASHBOARD URL : ${scheme}://127.0.0.1:8000/?token=$Token"
Write-Host "SIGNER SCREEN : ${scheme}://127.0.0.1:8000/signer?token=$Token"
Write-Host "========================================="
$ips = Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*'}
$ips | Select-Object InterfaceAlias,IPAddress | Format-Table
foreach($ip in $ips){
    Write-Host "PHONE URL ($($ip.InterfaceAlias)): ${scheme}://$($ip.IPAddress):8000/phone"
}
$a=@('-m','uvicorn','server:APP','--host','0.0.0.0','--port','8000')
if($Cert -and $Key){
    $a+=@('--ssl-certfile',$Cert,'--ssl-keyfile',$Key)
    Write-Host 'HTTPS enabled (using lan.pem / lan-key.pem)'
}else{
    Write-Warning 'HTTP: use isolated LAN only; remote phone cameras require trusted HTTPS or Android developer exception. See README.'
}
& .\.venv\Scripts\python.exe @a
