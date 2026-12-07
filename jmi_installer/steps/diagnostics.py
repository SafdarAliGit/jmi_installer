"""Collect a support bundle: everything needed to diagnose an installation problem, with secrets removed.

    jmi-setup --diagnostics jmi-diagnostics.zip

Contents: system check, OS / Python details, install.json, config.toml (passwords redacted), the tail of every log,
the service status, installed package versions and the installation's folder sizes. It never includes the database,
secret.key, django.key or uploaded files.
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from .. import __version__

LOG_TAIL = 512 * 1024
SECRET_KEYS = re.compile(r"(password|secret|token|api_key|apikey)", re.I)


def _redact_config(text: str) -> str:
    out = []
    for line in text.splitlines():
        k = line.split("=", 1)[0]
        out.append(f"{k}= \"<redacted>\"" if "=" in line and SECRET_KEYS.search(k) else line)
    return "\n".join(out) + "\n"


def _tail(p: Path, n: int = LOG_TAIL) -> bytes:
    with open(p, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - n))
        return fh.read()


def _cmd(cmd: list, timeout=60) -> str:
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        return (r.stdout + ("\n[stderr]\n" + r.stderr if r.stderr.strip() else "")).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return f"<could not run: {exc}>"


def _dir_sizes(root: Path) -> dict:
    out = {}
    if not root.exists():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        total = 0
        for f in d.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                pass
        out[d.name] = f"{total / 1e6:.1f} MB"
    return out


def collect(dest: Path, root: Path, paths, extra_text: str = "") -> Path:
    from .syscheck import run_all
    dest = Path(dest).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    checks, _ = run_all(root, portable=bool(os.environ.get("JMI_HOME")))
    info = {
        "created": time.strftime("%Y-%m-%d %H:%M:%S"), "installer_version": __version__,
        "os": platform.platform(), "machine": platform.machine(), "python": sys.version, "frozen": bool(getattr(sys, "frozen", False)),
        "install_root": str(root), "data": str(paths.data), "config": str(paths.config), "logs": str(paths.logs),
        "JMI_HOME": os.environ.get("JMI_HOME"), "folder_sizes": _dir_sizes(Path(root)),
        "system_check": [{"name": c.name, "ok": c.ok, "fatal": c.fatal, "detail": c.detail} for c in checks],
    }
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("summary.json", json.dumps(info, indent=1))
        if extra_text:
            zf.writestr("error.txt", extra_text)
        st = Path(root) / "install.json"
        if st.exists():
            zf.write(st, "install.json")
        if paths.config_file.exists():
            zf.writestr("config.toml", _redact_config(paths.config_file.read_text(encoding="utf-8", errors="replace")))
        if paths.logs.exists():
            for f in sorted(paths.logs.glob("*.log*")):
                if f.is_file():
                    zf.writestr(f"logs/{f.name}", _tail(f))
        ctl = Path(root) / "control" / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if ctl.exists():
            zf.writestr("service-status.json", _cmd([ctl, "-m", "jmi_control", "--headless", "status"]))
            zf.writestr("packages-control.txt", _cmd([ctl, "-m", "pip", "list", "--format=freeze", "--disable-pip-version-check"]))
        for v in sorted((Path(root) / "venvs").glob("*")):
            py = v / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            if py.exists():
                zf.writestr(f"packages-app-{v.name}.txt",
                            _cmd([py, "-m", "pip", "list", "--format=freeze", "--disable-pip-version-check"]))
    return dest
