$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$pyCmd=$null
foreach($ver in @('-3.11','-3.12','-3.10')){
 try { & py $ver --version 2>$null | Out-Null; if($LASTEXITCODE -eq 0){ $pyCmd=$ver; break } } catch {}
}
if($pyCmd){
 Write-Host "Creating .venv using py $pyCmd..."
 & py $pyCmd -m venv .venv
} else {
 Write-Host "Creating .venv using python..."
 & python -m venv .venv
}
if($LASTEXITCODE){throw 'Install Python 3.10-3.12 x64 first'}
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if($LASTEXITCODE){throw 'pip failed'}
New-Item -ItemType Directory -Force data\control, bin | Out-Null
Write-Host 'Ready. Run start.ps1; then build-kinect.ps1 and build-leap.ps1 in separate terminals.'
