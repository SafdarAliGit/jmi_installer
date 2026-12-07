"""Operating-system integration that needs no administrator rights:

* start the Control Board when the user logs in   (Linux: ~/.config/autostart, Windows: the user's Startup folder)
* daily database backup, keeping the newest N       (Linux: systemd user timer, else crontab; Windows: Task Scheduler)
* the backup job itself (``jmi-setup --backup``)    (SQLite: self-contained online backup; PostgreSQL: project's jmi_backup)

Everything created is recorded in install.json and removed again by the uninstaller.
"""
from __future__ import annotations

import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

IS_WIN = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
AUTO_LABEL = "auto"


def install_id(root: Path) -> str:
    """Short stable id per installation folder (several portable installs can coexist)."""
    return hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:8]


def _run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=60,
                          creationflags=NO_WINDOW if IS_WIN else 0, **kw)


def _ps(script: str) -> subprocess.CompletedProcess:
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script])


def _systemd_quote(v) -> str:
    """One ExecStart= argument: double quotes with C escapes; % and $ are specifiers/variables in unit files."""
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def _cron_quote(v) -> str:
    """Shell quoting for /bin/sh, plus cron's own rule: an unescaped % ends the command."""
    return shlex.quote(str(v)).replace("%", "\\%")


def _ps_quote(v) -> str:
    return "'" + str(v).replace("'", "''") + "'"


# ------------------------------------------------------------------ launchers used by autostart / scheduler
def write_job_launchers(root: Path, control_venv: Path, env: dict[str, str]) -> dict[str, Path]:
    """bin/jmi-backup (runs ``python -m jmi_installer --backup`` from the Control Board environment, which contains the
    installer) and, on Windows, window-less .vbs wrappers for the scheduler and the Startup folder."""
    bindir = root / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    out = {}
    if IS_WIN:
        pyw = control_venv / "Scripts" / "pythonw.exe"
        sets = "".join(f'set "{k}={v}"\r\n' for k, v in env.items())
        bat = bindir / "jmi-backup.cmd"
        bat.write_text(f'@echo off\r\n{sets}"{pyw}" -m jmi_installer --backup %*\r\n', encoding="utf-8")
        vbs = bindir / "jmi-backup.vbs"
        vbs.write_text(f'CreateObject("WScript.Shell").Run """{bat}""", 0, True\r\n', encoding="utf-8")
        out["backup"] = vbs
        auto = bindir / "jmi-control-autostart.vbs"
        auto.write_text(f'CreateObject("WScript.Shell").Run """{bindir / "jmi-control.cmd"}"" --start-all", 0, False\r\n',
                        encoding="utf-8")
        out["autostart"] = auto
    else:
        py = control_venv / "bin" / "python"
        exports = "".join(f"export {k}={shlex.quote(str(v))}\n" for k, v in env.items())
        sh = bindir / "jmi-backup"
        sh.write_text(f"#!/bin/sh\n{exports}exec {shlex.quote(str(py))} -m jmi_installer --backup \"$@\"\n")
        os.chmod(sh, 0o755)
        out["backup"] = sh
        out["autostart"] = bindir / "jmi-control"
    return out


# ------------------------------------------------------------------ start at login
def enable_autostart(root: Path, launchers: dict[str, Path]) -> dict:
    name = f"jmi-control-board-{install_id(root)}"
    if IS_WIN:
        r = _ps(f"[Environment]::GetFolderPath('Startup')")
        startup = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else \
            Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        startup.mkdir(parents=True, exist_ok=True)
        lnk = startup / f"JMI Control Board ({install_id(root)}).lnk"
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(lnk)});$s.TargetPath='wscript.exe';"
              f"$s.Arguments={_ps_quote(chr(34) + str(launchers['autostart']) + chr(34))};"
              f"$s.WorkingDirectory={_ps_quote(root)};$s.Description='Start JMI Control Board at login';$s.Save()")
        r = _ps(ps)
        if r.returncode != 0:
            raise RuntimeError(f"could not create the Startup shortcut: {r.stderr.strip()[:300]}")
        return {"kind": "startup-folder", "path": str(lnk)}
    from .shortcuts import _desktop_exec_arg
    d = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.desktop"
    f.write_text("[Desktop Entry]\nType=Application\nName=JMI Control Board\n"
                 "Comment=Start AI Job Market Intelligence at login\n"
                 f"Exec={_desktop_exec_arg(launchers['autostart'])} --start-all\nTerminal=false\n"
                 "X-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=10\n")
    return {"kind": "xdg-autostart", "path": str(f)}


def disable_autostart(info: dict | None):
    if info and info.get("path"):
        Path(info["path"]).unlink(missing_ok=True)


# ------------------------------------------------------------------ daily backup schedule
def _systemd_user_ok() -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        r = _run(["systemctl", "--user", "show-environment"])
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def enable_backup_schedule(root: Path, launchers: dict[str, Path], keep: int, at: str = "12:30") -> dict:
    """Register a daily backup; a missed run (computer off) is caught up at the next opportunity."""
    iid = install_id(root)
    cmd = launchers["backup"]
    if IS_WIN:
        task = f"JobMarketIntel Backup {iid}"
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument {_ps_quote(chr(34) + str(cmd) + chr(34) + f' --keep {keep}')};"
              f"$t=New-ScheduledTaskTrigger -Daily -At {_ps_quote(at)};"
              "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries "
              "-ExecutionTimeLimit (New-TimeSpan -Hours 2);"
              f"Register-ScheduledTask -TaskName {_ps_quote(task)} -Action $a -Trigger $t -Settings $s "
              "-Description 'Daily backup of the AI Job Market Intelligence database' -Force | Out-Null")
        r = _ps(ps)
        if r.returncode != 0:
            raise RuntimeError(f"could not register the backup task: {r.stderr.strip()[:300]}")
        return {"kind": "task-scheduler", "name": task, "keep": keep}
    if _systemd_user_ok():
        unit_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        name = f"jmi-backup-{iid}"
        (unit_dir / f"{name}.service").write_text(
            f"[Unit]\nDescription=AI Job Market Intelligence database backup ({root})\n\n"
            # /usr/bin/env as the executable: systemd rejects executable paths with special characters, not arguments
            f"[Service]\nType=oneshot\nExecStart=/usr/bin/env {_systemd_quote(cmd)} --keep {keep}\nNice=10\n")
        (unit_dir / f"{name}.timer").write_text(
            f"[Unit]\nDescription=Daily AI Job Market Intelligence backup ({root})\n\n"
            f"[Timer]\nOnCalendar=*-*-* {at}:00\nPersistent=true\nRandomizedDelaySec=10min\n\n"
            "[Install]\nWantedBy=timers.target\n")
        _run(["systemctl", "--user", "daemon-reload"])
        r = _run(["systemctl", "--user", "enable", "--now", f"{name}.timer"])
        if r.returncode == 0:
            return {"kind": "systemd-user", "name": name, "dir": str(unit_dir), "keep": keep}
        for ext in ("service", "timer"):
            (unit_dir / f"{name}.{ext}").unlink(missing_ok=True)
    if shutil.which("crontab"):
        marker = f"# jmi-backup {iid}"
        cur = _run(["crontab", "-l"])
        lines = [ln for ln in (cur.stdout.splitlines() if cur.returncode == 0 else []) if marker not in ln]
        h, m = at.split(":")
        lines.append(f"{int(m)} {int(h)} * * * {_cron_quote(cmd)} --keep {keep} >/dev/null 2>&1 {marker}")
        r = _run(["crontab", "-"], input="\n".join(lines) + "\n")
        if r.returncode == 0:
            return {"kind": "crontab", "marker": marker, "keep": keep}
    raise RuntimeError("no scheduler available (neither a systemd user session nor crontab)")


def disable_backup_schedule(info: dict | None):
    if not info:
        return
    kind = info.get("kind")
    try:
        if kind == "task-scheduler":
            _ps(f"Unregister-ScheduledTask -TaskName {_ps_quote(info['name'])} -Confirm:$false")
        elif kind == "systemd-user":
            _run(["systemctl", "--user", "disable", "--now", f"{info['name']}.timer"])
            for ext in ("service", "timer"):
                (Path(info["dir"]) / f"{info['name']}.{ext}").unlink(missing_ok=True)
            _run(["systemctl", "--user", "daemon-reload"])
        elif kind == "crontab":
            cur = _run(["crontab", "-l"])
            if cur.returncode == 0:
                keep = [ln for ln in cur.stdout.splitlines() if info["marker"] not in ln]
                _run(["crontab", "-"], input="\n".join(keep) + ("\n" if keep else ""))
    except (OSError, subprocess.SubprocessError):
        pass


# ------------------------------------------------------------------ the backup job
def prune_backups(backups: Path, keep: int, label: str = AUTO_LABEL) -> list[str]:
    """Delete the oldest automatic backups beyond ``keep`` (manual / pre-upgrade backups are never touched)."""
    auto = sorted(p for p in Path(backups).glob(f"jmi-backup-*-{label}*.zip"))
    gone = auto[:-keep] if keep > 0 else []
    for p in gone:
        p.unlink(missing_ok=True)
    return [p.name for p in gone]


def run_backup(paths, keep: int = 14, log=print) -> dict:
    from ..contract import load_config
    cfg = load_config(paths.config_file)
    if cfg["database"].get("engine") == "postgresql":
        py = cfg["runtime"].get("python")
        if not py or not Path(py).exists():
            raise RuntimeError("the application's Python environment is missing — repair the installation")
        env = {**os.environ, "DJANGO_SETTINGS_MODULE": "backend.config.settings.prod", "JMI_SUPERVISED": "1"}
        r = subprocess.run([py, "-m", "backend.manage", "jmi_backup", "--label", AUTO_LABEL], capture_output=True, text=True,
                           env=env, timeout=3600, creationflags=NO_WINDOW if IS_WIN else 0)
        if r.returncode != 0:
            raise RuntimeError(f"PostgreSQL backup failed: {(r.stderr or r.stdout).strip()[-800:]}")
        out = Path(r.stdout.strip().splitlines()[-1])
    else:
        if not paths.db_file.exists():
            raise RuntimeError(f"no database at {paths.db_file}")
        from ..dbtools import backup
        out = backup(paths.db_file, paths.backups, AUTO_LABEL)
    pruned = prune_backups(paths.backups, keep)
    log(f"{time.strftime('%Y-%m-%d %H:%M:%S')} backup {out.name} ({out.stat().st_size / 1e6:.1f} MB); "
        f"removed {len(pruned)} old automatic backup(s)")
    return {"backup": str(out), "pruned": pruned, "keep": keep}
