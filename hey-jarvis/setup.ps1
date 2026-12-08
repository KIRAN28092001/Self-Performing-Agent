# Hey Jarvis setup - installs the wake word listener and (optionally) starts
# it automatically when you log in to Windows.
#
# Run from the folder containing this file and hey_jarvis.py:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1

$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "hey_jarvis.py"
$dest = Join-Path $env:LOCALAPPDATA "HeyJarvis"

if (-not (Test-Path $src)) { throw "hey_jarvis.py not found next to setup.ps1" }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

Write-Host "Installing to $dest ..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item $src $dest -Force
Set-Location $dest

uv venv --python 3.13 --allow-existing .venv
uv pip install --python .venv\Scripts\python.exe "openwakeword==0.6.0" sounddevice numpy

Write-Host "Downloading the 'hey jarvis' model..." -ForegroundColor Cyan
& .venv\Scripts\python.exe hey_jarvis.py --download

$answer = Read-Host "Start Hey Jarvis automatically when you log in? [Y/n]"
if ($answer -notmatch '^[Nn]') {
    $startup = [Environment]::GetFolderPath("Startup")
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut((Join-Path $startup "Hey Jarvis.lnk"))
    $lnk.TargetPath = Join-Path $dest ".venv\Scripts\pythonw.exe"
    $lnk.Arguments = "`"$(Join-Path $dest 'hey_jarvis.py')`""
    $lnk.WorkingDirectory = $dest
    $lnk.Save()
    Write-Host "Added to Startup." -ForegroundColor Green
}

Write-Host ""
Write-Host "Done. Test it now (Ctrl+C to stop):" -ForegroundColor Green
Write-Host "  & `"$dest\.venv\Scripts\python.exe`" `"$dest\hey_jarvis.py`""
