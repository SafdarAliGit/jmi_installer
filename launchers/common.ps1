# Shared helpers for the double-click launchers on Windows (dot-sourced).
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$env:Path = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
function Step([string]$m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Check([string]$what = "command") { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" } }
function Ensure-Uv {
  if (Get-Command uv -ErrorAction SilentlyContinue) { return }
  Step "Installing uv (Python manager, one time)"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"; Check "uv install"
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
function Ensure-Venv {
  Ensure-Uv
  if (-not (Test-Path $VenvPy)) { Step "Creating Python 3.12 environment in .venv"; uv venv --python 3.12 "$Root\.venv"; Check "uv venv" }
}
function Pip-Install { uv pip install --python $VenvPy @args; Check "package install" }
