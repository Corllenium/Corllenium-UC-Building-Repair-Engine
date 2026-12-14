<#
.SYNOPSIS
  1-Click launcher for UC Engine V3 Studio (FastAPI :8055 + Desktop UI)
  Pins TEMP/TMP/PYTHONPYCACHEPREFIX to D:/SOFTWARE/AI TOOLS SETUP/python-runtime.
#>
$ErrorActionPreference = "Stop"
$Repo05 = "D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine"
$env:TEMP = "D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp"
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PYTHONPYCACHEPREFIX = "D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache"

Write-Host "Starting UC Engine V3 FastAPI backend on http://127.0.0.1:8055 ..." -ForegroundColor Cyan
Start-Process -FilePath "$Repo05\.venv\Scripts\uvicorn.exe" `
  -ArgumentList "api.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "8055" `
  -WorkingDirectory $Repo05

Start-Sleep -Seconds 2
$electronBin = Join-Path $Repo05 "desktop\node_modules\.bin\electron.cmd"
if (Test-Path $electronBin) {
  Write-Host "Launching Electron Desktop Window..." -ForegroundColor Green
  Start-Process -FilePath $electronBin -ArgumentList "." -WorkingDirectory (Join-Path $Repo05 "desktop")
} else {
  Write-Host "Opening UC Engine V3 Studio UI in default browser (run 'npm install' in 05/desktop for Electron window)..." -ForegroundColor Yellow
  Start-Process (Join-Path $Repo05 "desktop\index.html")
}
