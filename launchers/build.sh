#!/usr/bin/env bash
# Build the Linux installers from the three projects: offline payload, frozen wizard, AppImage and .deb
# -> build/out/linux/. Needs ../jobmarketintel and ../jmi_desktop_control next to this folder.
. "$(dirname "$0")/common.sh"
[ -x "$VENV_PY" ] || { echo "First use: running setup."; JMI_NO_PAUSE=1 bash "$ROOT/launchers/setup.sh"; }
for d in jobmarketintel jmi_desktop_control; do
  [ -d "$ROOT/../$d" ] || { echo "Missing ../$d (the installer is built from it)"; exit 1; }
done
command -v npm >/dev/null 2>&1 || { echo "Node.js (npm) is required to build the web frontend."; exit 1; }
export PATH="$ROOT/.venv/bin:$PATH" VIRTUAL_ENV="$ROOT/.venv"
OUT="$ROOT/build/out/linux"
step "Cleaning previous build output (the downloaded appimagetool is kept)"
if [ -d "$OUT" ]; then find "$OUT" -mindepth 1 -maxdepth 1 ! -name 'appimagetool-*' -exec rm -rf {} +; fi
FLAGS=()
if command -v docker >/dev/null 2>&1 || command -v podman >/dev/null 2>&1; then
  FLAGS+=(--portable-glibc); echo "docker/podman found: building for all distributions with glibc >= 2.28"
else
  echo "No docker/podman: the wizard will run on systems with this machine's glibc or newer."
fi
step "Building payload, wizard, AppImage and .deb (takes several minutes)"
bash "$ROOT/build/build_linux.sh" "${FLAGS[@]}"
xdg-open "$OUT" >/dev/null 2>&1 || true
