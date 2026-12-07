# Shared helpers for the double-click launchers (sourced, not run).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# A double-clicked launcher does not read ~/.bashrc: add the usual user tool locations.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v node >/dev/null 2>&1 && [ -s "$HOME/.nvm/nvm.sh" ]; then
  set +u; . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1 || true; set -u
fi
VENV_PY="$ROOT/.venv/bin/python"

_finish() {
  local rc=$?
  echo
  if [ "$rc" -eq 0 ]; then echo "==> Finished successfully."; else echo "==> FAILED (exit code $rc). Read the messages above."; fi
  if [ -t 0 ] && [ -z "${JMI_NO_PAUSE:-}" ]; then read -rp "Press Enter to close this window..." _ || true; fi
}
trap _finish EXIT

step() { echo; echo "==> $*"; }

ensure_uv() {
  command -v uv >/dev/null 2>&1 && return
  step "Installing uv (Python manager, one time)"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
}

ensure_venv() {
  ensure_uv
  if [ ! -x "$VENV_PY" ]; then
    step "Creating Python 3.12 environment in .venv"
    uv venv --python 3.12 "$ROOT/.venv"
  fi
}

pip_install() { uv pip install --python "$VENV_PY" "$@"; }
