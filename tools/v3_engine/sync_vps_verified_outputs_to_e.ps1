<#
.SYNOPSIS
  Sync verified Engine V3 Blender outputs (.blend, .glb) and Before/After QA PNGs
  from the Hostinger VPS PC into E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\03_verified_outputs
  using the previous verified copy as the rolling baseline for subsequent updates.
#>
param(
  [string]$JobId = "",
  [string]$DestRoot = "E:\Corllenium model backup\03_ENGINE_V3_WORKFLOW\03_verified_outputs"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Path $DestRoot -Force | Out-Null

if ($JobId) {
  $targetDir = Join-Path $DestRoot $JobId
  New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
  scp -i C:/Users/Future26/.ssh/uc_vps_ed25519 -o BatchMode=yes -r "root@srv1866850.hstgr.cloud:/opt/corllenium-engine-v3-pc/data/outputs/$JobId/*" "$targetDir\"
  scp -i C:/Users/Future26/.ssh/uc_vps_ed25519 -o BatchMode=yes -r "root@srv1866850.hstgr.cloud:/opt/corllenium-engine-v3-pc/data/qa_renders/$JobId/*" "$targetDir\" 2>$null
  Write-Output "SYNCED_JOB $JobId -> $targetDir"
} else {
  scp -i C:/Users/Future26/.ssh/uc_vps_ed25519 -o BatchMode=yes -r "root@srv1866850.hstgr.cloud:/opt/corllenium-engine-v3-pc/data/outputs/*" "$DestRoot\"
  Write-Output "SYNCED_ALL_OUTPUTS -> $DestRoot"
}
