# One-time (and repair) setup of the installer project: Python env and all packages (incl. PyInstaller).
. "$PSScriptRoot\common.ps1"
Ensure-Venv
Step "Installing Python packages"; Pip-Install -e ".[dev]"
& $VenvPy -c "import PySide6, jmi_installer, PyInstaller; print('Installer packages OK')"; Check "import check"
"`nSetup complete. Double-click 'Build Installer.bat' to make the setup .exe, or 'Run Installer.bat' for the wizard."
