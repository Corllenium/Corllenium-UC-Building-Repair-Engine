<#
.SYNOPSIS
  Opens a secure SSH reverse tunnel from Hostinger VPS n8n (srv1866850.hstgr.cloud)
  to your local UC Engine V3 FastAPI backend (127.0.0.1:8055).
  Zero public firewall ports opened on your PC.
#>
param(
  [string]$VpsHost = "root@srv1866850.hstgr.cloud",
  [string]$KeyPath = "C:\Users\Future26\.ssh\uc_vps_ed25519",
  [int]$LocalPort = 8055,
  [int]$RemotePort = 8055
)

if (-not (Test-Path $KeyPath)) {
  Write-Error "SSH key not found at $KeyPath"
  exit 1
}

Write-Host "Bridging VPS n8n 127.0.0.1:$RemotePort -> Local PC Engine V3 127.0.0.1:$LocalPort ..." -ForegroundColor Cyan
Write-Host "Tip: Set UC_V3_API_TOKEN in your local environment and pass X-V3-Token in n8n HTTP Request nodes." -ForegroundColor Yellow

ssh -i $KeyPath -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -N -R "127.0.0.1:${RemotePort}:127.0.0.1:${LocalPort}" $VpsHost
