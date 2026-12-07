"""Desktop / Start-menu shortcuts and launcher scripts."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

APP = "JMI Control Board"


def write_launchers(root: Path, venv: Path, env: dict[str, str]) -> dict[str, Path]:
    bindir = root / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    out = {}
    if sys.platform == "win32":
        pyw = venv / "Scripts" / "pythonw.exe"
        sets = "".join(f'set "{k}={v}"\r\n' for k, v in env.items())
        bat = bindir / "jmi-control.cmd"
        bat.write_text(f'@echo off\r\n{sets}start "" "{pyw}" -m jmi_control %*\r\n', encoding="utf-8")
        out["control"] = bat
        vbs = bindir / "jmi-control.vbs"  # window-less launcher used by shortcuts
        vbs.write_text(f'CreateObject("WScript.Shell").Run """{bat}""", 0, False\r\n', encoding="utf-8")
        out["control_silent"] = vbs
    else:
        py = venv / "bin" / "python"
        exports = "".join(f"export {k}={shlex.quote(str(v))}\n" for k, v in env.items())
        sh = bindir / "jmi-control"
        sh.write_text(f"#!/bin/sh\n{exports}exec {shlex.quote(str(py))} -m jmi_control \"$@\"\n")
        os.chmod(sh, 0o755)
        out["control"] = sh
    return out


def _icon(root: Path) -> Path:
    icon = root / "jmi.svg"
    icon.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#2a78d6"/>'
                    '<path d="M8 22V14M14 22V9M20 22V16M26 22V11" stroke="#fff" stroke-width="3" stroke-linecap="round"/></svg>')
    return icon


def _ps_quote(value) -> str:
    """PowerShell single-quoted string literal (handles apostrophes in user names / paths)."""
    return "'" + str(value).replace("'", "''") + "'"


def _win_known_folder(name: str, fallback: Path) -> Path:
    """Real Desktop / Start-menu folders (they are often redirected, e.g. Desktop into OneDrive)."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            f"[Environment]::GetFolderPath('{name}')"], capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = r.stdout.strip()
        if r.returncode == 0 and out:
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return fallback


def _xdg_desktop_dir() -> Path:
    """Desktop folder of the user (localised, e.g. ~/Schreibtisch), from xdg-user-dir or user-dirs.dirs."""
    if shutil.which("xdg-user-dir"):
        try:
            out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=10).stdout.strip()
            if out and Path(out) != Path.home():
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "user-dirs.dirs"
    try:
        for line in cfg.read_text().splitlines():
            if line.startswith("XDG_DESKTOP_DIR="):
                return Path(line.split("=", 1)[1].strip().strip('"').replace("$HOME", str(Path.home())))
    except OSError:
        pass
    return Path.home() / "Desktop"


def _desktop_exec_arg(path: Path) -> str:
    """Quote a path for the Exec= key of a .desktop file (freedesktop spec)."""
    escaped = str(path).replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    return f'"{escaped}"'.replace("%", "%%")


def create_shortcuts(root: Path, launchers: dict[str, Path], desktop: bool = True, menu: bool = True,
                     variant: str = "") -> list[Path]:
    """``variant`` (portable installs: a short id) keeps their shortcuts apart from the standard installation's — same
    names would overwrite each other, and uninstalling one would delete the other's."""
    created = []
    title = f"{APP} (portable {variant})" if variant else APP
    stem = f"jmi-control-board-{variant}" if variant else "jmi-control-board"
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA", Path.home()))
        targets = []
        if menu:
            targets.append(_win_known_folder("Programs", appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs") / f"{title}.lnk")
        if desktop:
            targets.append(_win_known_folder("Desktop", Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop") / f"{title}.lnk")
        ico = root / "control" / "venv" / "Scripts" / "pythonw.exe"
        for lnk in targets:
            lnk.parent.mkdir(parents=True, exist_ok=True)
            ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(lnk)});"
                  f"$s.TargetPath='wscript.exe';$s.Arguments={_ps_quote(chr(34) + str(launchers['control_silent']) + chr(34))};"
                  f"$s.WorkingDirectory={_ps_quote(root)};$s.Description={_ps_quote(APP)};"
                  + (f"$s.IconLocation={_ps_quote(str(ico) + ',0')};" if ico.exists() else "") + "$s.Save()")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            created.append(lnk)
        return created
    icon = _icon(root)
    entry = (f"[Desktop Entry]\nType=Application\nName={title}\nComment=AI Job Market Intelligence — start, stop and open the app\n"
             f"Exec={_desktop_exec_arg(launchers['control'])}\nIcon={icon}\nTerminal=false\nCategories=Office;Education;\n"
             "StartupWMClass=jmi_control\n")
    if menu:
        apps = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        f = apps / f"{stem}.desktop"
        f.write_text(entry)
        os.chmod(f, 0o755)
        created.append(f)
        if shutil.which("update-desktop-database"):
            subprocess.run(["update-desktop-database", str(apps)], capture_output=True, check=False)
    desk = _xdg_desktop_dir()
    if desktop and desk.is_dir():
        d = desk / f"{stem}.desktop"
        d.write_text(entry)
        os.chmod(d, 0o755)
        if shutil.which("gio"):   # GNOME/Nautilus only launches desktop icons marked trusted
            subprocess.run(["gio", "set", str(d), "metadata::trusted", "true"], capture_output=True, check=False)
        created.append(d)
    return created


def remove_shortcuts(paths: list[str], root: Path | None = None):
    """Delete recorded shortcuts. With ``root``, a .desktop file is only deleted if it still launches this installation
    (another installation may have replaced it since: same file name)."""
    for p in paths:
        f = Path(p)
        try:
            if root is not None and f.suffix == ".desktop" and str(root) not in f.read_text(errors="replace"):
                continue
            f.unlink()
        except OSError:
            pass
