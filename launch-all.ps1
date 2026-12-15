param(
    [string]$DataRoot="$PSScriptRoot\data",
    [string]$Token="",
    [switch]$Http
)
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force $DataRoot | Out-Null
$resolvedData = (Resolve-Path $DataRoot).Path

if(!(Test-Path '.\.venv\Scripts\python.exe')){
    throw 'Run .\setup.ps1 first.'
}
if(!(Test-Path '.\bin\KinectAgent.exe')){
    & powershell -ExecutionPolicy Bypass -File .\build-kinect.ps1 -CompileOnly
}
if(!(Test-Path '.\bin\LeapAgent.exe')){
    & powershell -ExecutionPolicy Bypass -File .\build-leap.ps1 -CompileOnly
}

$httpArg = if($Http){'-Http'}else{''}
$tokArg = if($Token){"-Token `"$Token`""}else{''}

Write-Host "Launching ISL-Multi360 Studio (DataRoot: $resolvedData)..."
Start-Process powershell -ArgumentList @('-NoExit','-ExecutionPolicy','Bypass','-Command',"& '$PSScriptRoot\start.ps1' -DataRoot '$resolvedData' $httpArg $tokArg")
Start-Process powershell -ArgumentList @('-NoExit','-ExecutionPolicy','Bypass','-Command',"Set-Location '$PSScriptRoot'; & '.\bin\KinectAgent.exe' '$resolvedData'")
Start-Process powershell -ArgumentList @('-NoExit','-ExecutionPolicy','Bypass','-Command',"Set-Location '$PSScriptRoot'; & '.\bin\LeapAgent.exe' '$resolvedData'")
Write-Host 'Launched 3 windows: Central Server, KinectAgent, and LeapAgent.'
