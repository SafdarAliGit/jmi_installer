#!/usr/bin/env bash
# Freeze the installer wizard inside a manylinux_2_28 (AlmaLinux 8, glibc 2.28) container so the result runs on any
# x86-64 Linux with glibc >= 2.28. Usage: build/freeze_linux_container.sh OUT_DIR   (needs docker or podman)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:?output dir}"
ENGINE="$(command -v podman || command -v docker || true)"
[[ -n "$ENGINE" ]] || { echo "docker or podman is required for --portable-glibc" >&2; exit 1; }
IMAGE="${MANYLINUX_IMAGE:-quay.io/pypa/manylinux_2_28_x86_64}"
mkdir -p "$OUT"
"$ENGINE" run --rm -v "$ROOT:/src:ro" -v "$OUT:/out" -e HOME=/tmp "$IMAGE" bash -euc '
  PY=/opt/python/cp312-cp312/bin/python
  cp -r /src /tmp/src && rm -rf /tmp/src/.venv /tmp/src/build/out
  $PY -m pip install --quiet "pyinstaller>=6.10" /tmp/src
  cd /tmp/src && $PY -m PyInstaller --noconfirm --clean build/jmi_installer.spec --distpath /out/dist --workpath /tmp/work
  chown -R '"$(id -u):$(id -g)"' /out/dist'
