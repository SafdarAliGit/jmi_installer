#!/usr/bin/env bash
# Build Linux artefacts: offline payload, frozen installer wizard, AppImage and .deb.
#   build/build_linux.sh [--runtime-dir DIR] [--skip-frontend]      (run from the jmi_installer project)
# Expects ../jobmarketintel and ../jmi_desktop_control next to this project (override with PROJECT_DIR / CONTROL_DIR).
#   --portable-glibc   freeze the wizard inside a manylinux_2_28 container (docker or podman) so it runs on every
#                      distribution with glibc >= 2.28 (Ubuntu 20.04+, Debian 10+, RHEL/Alma/Rocky 8+, Fedora, openSUSE…).
#                      Without it the frozen wizard only runs on systems with a glibc at least as new as THIS machine's.
# GPG_SIGN_KEY=<key id>  also writes detached .asc signatures for the packages and SHA256SUMS.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT_DIR="${PROJECT_DIR:-$ROOT/../jobmarketintel}"
CONTROL_DIR="${CONTROL_DIR:-$ROOT/../jmi_desktop_control}"
OUT="$ROOT/build/out/linux"
VERSION="$(python -c 'import tomllib,sys; print(tomllib.load(open(sys.argv[1],"rb"))["project"]["version"])' "$PROJECT_DIR/pyproject.toml")"
RUNTIME_DIR="${RUNTIME_DIR:-$(ls -d ~/.local/share/uv/python/cpython-3.12.*-linux-x86_64-gnu 2>/dev/null | tail -1)}"
SKIP_FE=""; PORTABLE_GLIBC=0
while [[ $# -gt 0 ]]; do case "$1" in
  --runtime-dir) RUNTIME_DIR="$2"; shift 2;; --skip-frontend) SKIP_FE="--skip-frontend-build"; shift;;
  --portable-glibc) PORTABLE_GLIBC=1; shift;; *) echo "unknown $1"; exit 1;; esac; done

[[ -f "$OUT/payload/manifest.json" ]] || python "$ROOT/build/build_payload.py" --platform linux --project "$PROJECT_DIR" \
    --control "$CONTROL_DIR" --runtime-dir "$RUNTIME_DIR" $SKIP_FE
if [[ "$PORTABLE_GLIBC" == 1 ]]; then
  "$ROOT/build/freeze_linux_container.sh" "$OUT"
else
  python -m PyInstaller --noconfirm --clean "$ROOT/build/jmi_installer.spec" --distpath "$OUT/dist" --workpath "$OUT/work"
fi
NEED_GLIBC=$(find "$OUT/dist/jmi-setup" -type f \( -name '*.so*' -o -name jmi-setup \) -exec objdump -T {} + 2>/dev/null \
             | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -1 || true)
echo "frozen wizard needs ${NEED_GLIBC:-unknown} (target systems must have at least this glibc)"
LIBC_MIN="${NEED_GLIBC#GLIBC_}"; LIBC_MIN="${LIBC_MIN:-2.28}"

# ---- AppImage: AppDir = frozen wizard + payload
APPDIR="$OUT/AppDir"; rm -rf "$APPDIR"; mkdir -p "$APPDIR/usr/bin"
cp -r "$OUT/dist/jmi-setup/." "$APPDIR/usr/bin/"
ln -s "$OUT/payload" "$APPDIR/payload" 2>/dev/null || true
rm -f "$APPDIR/payload"; cp -r "$OUT/payload" "$APPDIR/payload"
cat > "$APPDIR/AppRun" <<'RUN'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export APPDIR="$HERE" JMI_PAYLOAD="$HERE/payload"
exec "$HERE/usr/bin/jmi-setup" "$@"
RUN
chmod +x "$APPDIR/AppRun"
cp "$PROJECT_DIR/frontend/public/favicon.svg" "$APPDIR/jmi-setup.svg"
cat > "$APPDIR/jmi-setup.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=AI Job Market Intelligence Setup
Exec=jmi-setup
Icon=jmi-setup
Categories=Office;Education;
DESK
TOOL="$OUT/appimagetool-x86_64.AppImage"
if [[ ! -x "$TOOL" ]]; then
  curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
  chmod +x "$TOOL"
fi
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT/JobMarketIntel-Setup-$VERSION-x86_64.AppImage"

# ---- .deb: installs the setup tool system-wide; each user then runs a per-user install from the menu
DEB="$OUT/deb"; rm -rf "$DEB"
mkdir -p "$DEB/DEBIAN" "$DEB/opt/jobmarketintel-setup" "$DEB/usr/share/applications" "$DEB/usr/bin"
cp -r "$OUT/dist/jmi-setup/." "$DEB/opt/jobmarketintel-setup/"
cp -r "$OUT/payload" "$DEB/opt/jobmarketintel-setup/payload"
cat > "$DEB/usr/bin/jmi-setup" <<'SH'
#!/bin/sh
export JMI_PAYLOAD=/opt/jobmarketintel-setup/payload
exec /opt/jobmarketintel-setup/jmi-setup "$@"
SH
chmod 755 "$DEB/usr/bin/jmi-setup"
cat > "$DEB/usr/share/applications/jmi-setup.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=AI Job Market Intelligence — Install for my account
Exec=/usr/bin/jmi-setup
Icon=/opt/jobmarketintel-setup/payload/../_internal/../jmi-setup.svg
Categories=Office;Education;
DESK
cp "$PROJECT_DIR/frontend/public/favicon.svg" "$DEB/opt/jobmarketintel-setup/jmi-setup.svg"
sed -i 's#^Icon=.*#Icon=/opt/jobmarketintel-setup/jmi-setup.svg#' "$DEB/usr/share/applications/jmi-setup.desktop"
SIZE=$(du -sk "$DEB" | cut -f1)
cat > "$DEB/DEBIAN/control" <<CTL
Package: jobmarketintel-setup
Version: $VERSION
Section: education
Priority: optional
Architecture: amd64
Installed-Size: $SIZE
Depends: libc6 (>= ${LIBC_MIN}), libgl1, libegl1, libfontconfig1, libfreetype6, libdbus-1-3, libglib2.0-0t64 | libglib2.0-0,
 libx11-6, libx11-xcb1, libxkbcommon0, libxkbcommon-x11-0, libxcb1, libxcb-cursor0, libxcb-icccm4, libxcb-image0,
 libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xfixes0, libxcb-xkb1, libxcb-shm0, libxcb-sync1
Recommends: xdg-utils, desktop-file-utils
Maintainer: JMI Project <noreply@localhost>
Description: AI Job Market Intelligence (offline installer)
 Offline-first job market analytics. Installs the per-user application
 (bundled Python runtime, libraries and models) without internet access.
CTL
dpkg-deb --root-owner-group --build "$DEB" "$OUT/jobmarketintel-setup_${VERSION}_amd64.deb"
# ---- checksums (the Control Board verifies update packages against these) and optional GPG signatures
( cd "$OUT" && rm -f SHA256SUMS ./*.sha256 ./*.asc
  for f in ./*.AppImage ./*.deb; do f="${f#./}"; [[ "$f" == appimagetool* ]] && continue
    sha256sum "$f" | tee "$f.sha256" >> SHA256SUMS
    if [[ -n "${GPG_SIGN_KEY:-}" ]]; then gpg --batch --yes --local-user "$GPG_SIGN_KEY" --armor --detach-sign "$f"; fi
  done
  [[ -n "${GPG_SIGN_KEY:-}" ]] && gpg --batch --yes --local-user "$GPG_SIGN_KEY" --armor --detach-sign SHA256SUMS || true )
echo "Artefacts:"; ls -lh "$OUT"/*.AppImage "$OUT"/*.deb "$OUT"/SHA256SUMS
