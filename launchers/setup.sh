#!/usr/bin/env bash
# One-time (and repair) setup of the installer project: Python env and all packages (incl. PyInstaller). Safe to run again.
. "$(dirname "$0")/common.sh"
ensure_venv
uv python install 3.12            # the runtime bundled into the offline payload
step "Installing Python packages"
pip_install -e ".[dev]"
"$VENV_PY" -c "import PySide6, jmi_installer, PyInstaller; print('Installer packages OK')"
echo; echo "Setup complete. Double-click 'Build Installer' to make the AppImage/.deb, or 'Run Installer' for the wizard."
