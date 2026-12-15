param([string]$DataRoot="$PSScriptRoot\data",[string]$Sdk='',[switch]$CompileOnly)
$ErrorActionPreference='Stop'; Set-Location $PSScriptRoot
if(!$Sdk){
 foreach($candidate in @('T:\Dhanvanth\Ultraleap\LeapSDK','C:\Program Files\Ultraleap\LeapSDK','C:\LeapSDK')){
  if(Test-Path (Join-Path $candidate 'include\LeapC.h')){ $Sdk=$candidate; break }
 }
}
if(!$Sdk){throw 'Install compatible Ultraleap SDK or specify -Sdk'}
$inc=Join-Path $Sdk 'include'; $lib=Join-Path $Sdk 'lib\x64'
if(!(Test-Path "$inc\LeapC.h") -or !(Test-Path "$lib\LeapC.lib")){throw "LeapC.h or LeapC.lib missing under $Sdk"}
New-Item -ItemType Directory -Force bin | Out-Null
if(!(Get-Command cl.exe -ErrorAction SilentlyContinue)){
 $vcvars=$null
 foreach($base in @('C:\Program Files (x86)\Microsoft Visual Studio','C:\Program Files\Microsoft Visual Studio')){
  if(Test-Path $base){
   $found=Get-ChildItem $base -Recurse -Filter 'vcvars64.bat' -ErrorAction SilentlyContinue | Select-Object -First 1
   if($found){ $vcvars=$found.FullName; break }
  }
 }
 if(!$vcvars){throw 'Run in x64 Native Tools Command Prompt for VS, or install Visual Studio C++ Build Tools'}
 Write-Host "Loading MSVC x64 environment from $vcvars..."
 $cmd="call `"$vcvars`" >nul && cl.exe /nologo /std:c++17 /EHsc /O2 /utf-8 /I`"$inc`" agents\LeapAgent.cpp /Fe:bin\LeapAgent.exe /Fo:bin\LeapAgent.obj /link /LIBPATH:`"$lib`" LeapC.lib"
 & cmd.exe /c $cmd
} else {
 & cl.exe /nologo /std:c++17 /EHsc /O2 /utf-8 "/I$inc" agents\LeapAgent.cpp /Fe:bin\LeapAgent.exe /Fo:bin\LeapAgent.obj /link "/LIBPATH:$lib" LeapC.lib
}
if($LASTEXITCODE){throw 'Leap agent compilation failed'}
$runtime=Get-ChildItem $Sdk -Recurse -Filter LeapC.dll | Where-Object {$_.FullName -match 'x64'} | Select-Object -First 1
if($runtime){Copy-Item $runtime.FullName bin -Force}else{$env:PATH="$lib;$env:PATH"}
Write-Host 'Compiled bin\LeapAgent.exe successfully.'
if(!$CompileOnly){ & .\bin\LeapAgent.exe $DataRoot }
