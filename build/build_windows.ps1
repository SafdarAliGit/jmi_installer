# Build Windows artefacts ON WINDOWS: offline payload, frozen wizard, Inno Setup installer, checksums.
#   powershell -ExecutionPolicy Bypass -File build\build_windows.ps1   (run from the jmi_installer project;
#   expects ..\jobmarketintel and ..\jmi_desktop_control next to it)
# Code signing (strongly recommended: unsigned installers trigger SmartScreen / antivirus warnings):
#   -SignPfx cert.pfx  (password in $env:SIGN_PASSWORD)    or    -SignThumbprint <SHA1 of a cert in the user/machine store,
#   e.g. an EV token>. Optional -TimestampUrl. Signs the frozen wizard, the setup .exe and its uninstaller.
param(
  [string]$RuntimeUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/20251014/cpython-3.12.12+20251014-x86_64-pc-windows-msvc-install_only.tar.gz",
  [switch]$SkipFrontend,
  [string]$SignPfx = $env:SIGN_PFX,
  [string]$SignThumbprint = $env:SIGN_THUMBPRINT,
  [string]$TimestampUrl = "http://timestamp.digicert.com"
)
$ErrorActionPreference = "Stop"
$Root = Resolve-Path "$PSScriptRoot\.."
$Project = Resolve-Path "$Root\..\jobmarketintel"
$Control = Resolve-Path "$Root\..\jmi_desktop_control"
$Out = "$Root\build\out\windows"
$Version = python -c "import tomllib,sys; print(tomllib.load(open(sys.argv[1],'rb'))['project']['version'])" "$Project\pyproject.toml"

# ---- signing helper
$Sign = $null
if ($SignPfx -or $SignThumbprint) {
  $signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
              Sort-Object FullName -Descending | Select-Object -First 1
  if (-not $signtool) { throw "signtool.exe not found: install the Windows 10/11 SDK" }
  $common = @("sign", "/fd", "sha256", "/tr", $TimestampUrl, "/td", "sha256", "/d", "AI Job Market Intelligence")
  if ($SignPfx) { $common += @("/f", (Resolve-Path $SignPfx)); if ($env:SIGN_PASSWORD) { $common += @("/p", $env:SIGN_PASSWORD) } }
  else { $common += @("/sha1", $SignThumbprint) }
  $Sign = { param($file) & $signtool.FullName @common $file; if ($LASTEXITCODE -ne 0) { throw "signing $file failed" } }
  # Inno Setup calls this for setup.exe and the uninstaller ($f = file to sign)
  $InnoSign = "`"$($signtool.FullName)`" " + (($common | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join " ") + ' $f'
} else {
  Write-Warning "No -SignPfx / -SignThumbprint: the installer will be UNSIGNED (SmartScreen will warn users)."
}

$payloadArgs = @("$Root\build\build_payload.py", "--platform", "windows", "--project", $Project, "--control", $Control, "--runtime-url", $RuntimeUrl,
          "--vc-runtime-dir", "$env:SystemRoot\System32")
if ($SkipFrontend) { $payloadArgs += "--skip-frontend-build" }
python @payloadArgs
if ($LASTEXITCODE -ne 0) { throw "payload build failed" }
python -m PyInstaller --noconfirm --clean "$Root\build\jmi_installer.spec" --distpath "$Out\dist" --workpath "$Out\work"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
if ($Sign) { & $Sign "$Out\dist\jmi-setup\jmi-setup.exe" }

$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress; }
$isccArgs = @("/DSourceRoot=$Root", "/DOutDir=$Out", "/DAppVersion=$Version")
if ($Sign) { $isccArgs += @("/DSign", "/Sjmisign=$InnoSign") }
& $iscc @isccArgs "$Root\build\jmi_setup.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

# ---- checksums (the Control Board verifies update packages against these)
Push-Location $Out
Remove-Item SHA256SUMS, *.sha256 -ErrorAction SilentlyContinue
foreach ($f in Get-ChildItem *.exe) {
  $line = "{0}  {1}" -f (Get-FileHash $f.Name -Algorithm SHA256).Hash.ToLower(), $f.Name
  Set-Content -Path "$($f.Name).sha256" -Value $line -Encoding ascii
  Add-Content -Path SHA256SUMS -Value $line -Encoding ascii
}
Pop-Location
Get-ChildItem "$Out\*.exe", "$Out\SHA256SUMS"
