param([string]$DataRoot="$PSScriptRoot\data",[switch]$CompileOnly)
$ErrorActionPreference='Stop'; Set-Location $PSScriptRoot
$sdk=$env:KINECTSDK20_DIR
if(!$sdk){$sdk='C:\Program Files\Microsoft SDKs\Kinect\v2.0_1409'}
$dll=Join-Path $sdk 'Assemblies\Microsoft.Kinect.dll'
if(!(Test-Path $dll)){throw 'Install Kinect for Windows SDK 2.0 or set KINECTSDK20_DIR'}
$csc="$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
New-Item -ItemType Directory -Force bin | Out-Null
& $csc /nologo /platform:x64 /optimize+ "/reference:$dll" /out:bin\KinectAgent.exe agents\KinectAgent.cs
if($LASTEXITCODE){throw 'Kinect agent compilation failed'}
Copy-Item $dll bin -Force
Write-Host 'Compiled bin\KinectAgent.exe successfully.'
if(!$CompileOnly){ & .\bin\KinectAgent.exe $DataRoot }
