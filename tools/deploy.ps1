<#
.SYNOPSIS
  Copy scripts from this repo (scripts/) into a Modrinth profile's minescript folder.
.DESCRIPTION
  Copies *.py and *.pyj from scripts/ (top level only). It never deletes anything in the game folder.
  A game copy that is NEWER than the repo copy is skipped (it may hold unsaved in-game edits) unless -Force is given.
  Run tools/pull.ps1 first if you edited scripts in the game folder.
.EXAMPLE
  powershell -File tools/deploy.ps1
  powershell -File tools/deploy.ps1 -WhatIf
  powershell -File tools/deploy.ps1 -Profile "SkyBlock Enhanced - Modern Edition" -Only emanAimbot.py
#>
param(
  [string]$Profile = "minescript",
  [string[]]$Only = @(),
  [switch]$Force,
  [switch]$WhatIf
)
$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "..\scripts"
$dst = Join-Path $env:APPDATA "ModrinthApp\profiles\$Profile\minescript"
if (-not (Test-Path $dst)) { throw "Game minescript folder not found: $dst" }

$files = Get-ChildItem -Path $src -File | Where-Object { $_.Extension -in ".py", ".pyj" }
if ($Only.Count -gt 0) { $files = $files | Where-Object { $Only -contains $_.Name } }

foreach ($f in $files) {
  $target = Join-Path $dst $f.Name
  if ((Test-Path $target) -and -not $Force) {
    $t = Get-Item $target
    if ($t.LastWriteTime -gt $f.LastWriteTime) {
      Write-Host "SKIP  $($f.Name)  (game copy is newer; run tools/pull.ps1 or use -Force)" -ForegroundColor Yellow
      continue
    }
    if ((Get-FileHash $target).Hash -eq (Get-FileHash $f.FullName).Hash) { continue }
  }
  if ($WhatIf) { Write-Host "WOULD COPY  $($f.Name)" }
  else { Copy-Item $f.FullName $target -Force; Write-Host "COPY  $($f.Name)" -ForegroundColor Green }
}
Write-Host "Done -> $dst"
