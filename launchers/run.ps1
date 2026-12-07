# Start the installer wizard from source.
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path $VenvPy)) { "First use: running setup."; & "$PSScriptRoot\setup.ps1" }
if (-not (Test-Path "$Root\build\out\windows\payload\manifest.json")) {
  Step "No offline payload yet: building it from ..\jobmarketintel and ..\jmi_desktop_control"
  $url = "https://github.com/astral-sh/python-build-standalone/releases/download/20251014/cpython-3.12.12+20251014-x86_64-pc-windows-msvc-install_only.tar.gz"
  & $VenvPy "$Root\build\build_payload.py" --platform windows --runtime-url $url --vc-runtime-dir "$env:SystemRoot\System32"; Check "payload build"
}
Step "Starting the installer wizard"
& $VenvPy -m jmi_installer @args; Check "installer"
