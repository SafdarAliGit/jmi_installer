# Build the Windows installer (payload + frozen wizard + Inno Setup .exe) -> build\out\windows\
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path $VenvPy)) { "First use: running setup."; & "$PSScriptRoot\setup.ps1" }
foreach ($d in "jobmarketintel", "jmi_desktop_control") {
  if (-not (Test-Path "$Root\..\$d")) { throw "Missing ..\$d (the installer is built from it)" }
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "Node.js (npm) is required to build the web frontend." }
$env:Path = "$Root\.venv\Scripts;$env:Path"; $env:VIRTUAL_ENV = "$Root\.venv"
Step "Cleaning previous build output"
Remove-Item -Recurse -Force "$Root\build\out\windows" -ErrorAction SilentlyContinue
Step "Building payload, wizard and setup .exe (takes several minutes; Inno Setup is installed via choco if missing)"
& "$Root\build\build_windows.ps1"
Invoke-Item "$Root\build\out\windows"
