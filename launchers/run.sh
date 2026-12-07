#!/usr/bin/env bash
# Start the installer wizard from source (installs/upgrades the application for this user).
. "$(dirname "$0")/common.sh"
[ -x "$VENV_PY" ] || { echo "First use: running setup."; JMI_NO_PAUSE=1 bash "$ROOT/launchers/setup.sh"; }
if [ ! -f "$ROOT/build/out/linux/payload/manifest.json" ]; then
  step "No offline payload yet: building it from ../jobmarketintel and ../jmi_desktop_control"
  RT="$(ls -d "$HOME"/.local/share/uv/python/cpython-3.12.*-linux-x86_64-gnu 2>/dev/null | tail -1)"
  "$VENV_PY" "$ROOT/build/build_payload.py" --platform linux --runtime-dir "$RT"
fi
step "Starting the installer wizard"
"$VENV_PY" -m jmi_installer "$@"
