<#
.SYNOPSIS
  Copy scripts from a Modrinth profile's minescript folder back into this repo (scripts/).
.DESCRIPTION
  Picks up scripts that were created or edited directly in the game folder. Only top-level *.py / *.pyj;
  never touches system/. A repo copy that is NEWER than the game copy is skipped unless -Force is given.
.EXAMPLE
  powershell -File tools/pull.ps1 -WhatIf
#>
param(
  [string]$Profile = "minescript",
  [switch]$Force,
  [switch]$WhatIf
)
$ErrorActionPreference = "Stop"
$src = Join-Path $env:APPDATA "ModrinthApp\profiles\$Profile\minescript"
$dst = Join-Path $PSScriptRoot "..\scripts"
if (-not (Test-Path $src)) { throw "Game minescript folder not found: $src" }

# Names with spaces can't be run as \commands, so they aren't real scripts; skip them.
foreach ($f in Get-ChildItem -Path $src -File | Where-Object { $_.Extension -in ".py", ".pyj" -and $_.Name -notmatch ' ' }) {
  $target = Join-Path $dst $f.Name
  if (Test-Path $target) {
    if ((Get-FileHash $target).Hash -eq (Get-FileHash $f.FullName).Hash) { continue }
    if (-not $Force -and (Get-Item $target).LastWriteTime -gt $f.LastWriteTime) {
      Write-Host "SKIP  $($f.Name)  (repo copy is newer; use -Force to overwrite)" -ForegroundColor Yellow
      continue
    }
  }
  if ($WhatIf) { Write-Host "WOULD PULL  $($f.Name)" }
  else { Copy-Item $f.FullName $target -Force; Write-Host "PULL  $($f.Name)" -ForegroundColor Green }
}
Write-Host "Done <- $src"
