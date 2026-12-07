"""JMI installer (python -m jmi_installer / jmi-setup): graphical wizard (default) or headless CLI.

    jmi-installer                          # GUI wizard (install / upgrade / repair)
    jmi-installer --headless --target DIR --admin-user admin   (password from JMI_ADMIN_PASSWORD)
    jmi-installer --upgrade [--payload FILE]
    jmi-installer --rollback --headless
    jmi-installer --uninstall [--delete-data]
    jmi-installer --export-data FILE.zip     # old computer: database, files, keys, settings -> one archive
    jmi-installer --import-data FILE.zip     # new computer (after installing): restore that archive
    jmi-installer --backup [--keep 14]       # one database backup now, keep the newest N automatic ones
    jmi-installer --diagnostics FILE.zip     # support bundle (logs, system check, redacted config)
    jmi-installer --headless --db postgresql --pg-host H --pg-name DB --pg-user U   (password: JMI_PG_PASSWORD)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
PLAT = "windows" if sys.platform == "win32" else "linux"


def find_payload_near(start: Path, levels: int = 3) -> Path | None:
    """Look for payload/ (or a payload archive) next to ``start`` and up to ``levels`` parents above it."""
    d = start if start.is_dir() else start.parent
    for _ in range(levels + 1):
        for cand in (d / "payload", *sorted(d.glob("jmi-payload-*.tar.gz")), *sorted(d.glob("jmi-payload-*.zip"))):
            if (cand.is_dir() and (cand / "manifest.json").exists()) or cand.is_file():
                return cand
        if d.parent == d:
            break
        d = d.parent
    return None


def default_payload() -> Path | None:
    """Payload shipped with the installer: JMI_PAYLOAD, AppImage/.deb/Inno layouts, or next to the executable."""
    env = os.environ.get("JMI_PAYLOAD")
    if env and Path(env).exists():
        return Path(env)
    appdir = os.environ.get("APPDIR")  # AppImage mount point
    if appdir and (Path(appdir) / "payload" / "manifest.json").exists():
        return Path(appdir) / "payload"
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        found = find_payload_near(exe.parent) or find_payload_near(Path(getattr(sys, "_MEIPASS", exe.parent)), 0)
        if found:
            return found
    return find_payload_near(HERE.parents[2] / "build" / "out" / PLAT, 0)  # source checkout


def default_target(portable: str | None) -> Path:
    if portable:
        return Path(portable)
    from ..contract import get_paths
    return get_paths().root


def per_user_root() -> Path:
    """Default (non-portable) install root, ignoring JMI_HOME."""
    saved = os.environ.pop("JMI_HOME", None)
    try:
        from ..contract import get_paths
        return get_paths().root
    finally:
        if saved is not None:
            os.environ["JMI_HOME"] = saved


def resolve_location(target_arg: str | None, portable_arg: str | None) -> tuple[Path, bool]:
    """Where to install and whether the install is portable.

    * --portable DIR, or JMI_HOME in the environment (the Control Board's launcher sets it for portable installs and the
      installer inherits it for updates / rollback / uninstall) -> portable in that folder;
    * --target DIR equal to the per-user location -> normal install;
    * --target DIR anywhere else -> portable there: the Control Board and the project look for install.json and the data
      in the per-user location, so a non-portable install in another folder could not be found by them.
    """
    if portable_arg:
        return Path(portable_arg).resolve(), True
    home = os.environ.get("JMI_HOME")
    if home and (not target_arg or Path(target_arg).expanduser().resolve() == Path(home).expanduser().resolve()):
        return Path(home).expanduser().resolve(), True
    if target_arg:
        t = Path(target_arg).expanduser().resolve()
        if t != per_user_root().resolve():
            return t, True
        os.environ.pop("JMI_HOME", None)   # explicit standard location wins over an inherited JMI_HOME
        return t, False
    return per_user_root(), False


def main(argv=None):
    ap = argparse.ArgumentParser(description="JMI installer")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--payload")
    ap.add_argument("--target", help="install root (default: per-user application directory)")
    ap.add_argument("--portable", help="portable install: everything (incl. data) under this directory")
    ap.add_argument("--admin-user", default="")
    ap.add_argument("--admin-email", default="")
    ap.add_argument("--web-port", type=int, default=8740)
    ap.add_argument("--nlp-port", type=int, default=8741)
    ap.add_argument("--no-shortcuts", action="store_true", help="no application-menu entry and no desktop icon")
    ap.add_argument("--no-start", action="store_true")
    ap.add_argument("--stop-after", action="store_true", help="stop services after the health verification")
    ap.add_argument("--upgrade", action="store_true")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--delete-data", action="store_true")
    ap.add_argument("--export-data", metavar="FILE", help="write database, files, keys and settings to a transfer archive")
    ap.add_argument("--include-backups", action="store_true", help="with --export-data: also copy data/backups")
    ap.add_argument("--import-data", metavar="FILE", help="restore a transfer archive into this installation")
    g = ap.add_argument_group("database (default: keep the configured one; SQLite on a fresh install)")
    g.add_argument("--db", choices=["sqlite", "postgresql"])
    g.add_argument("--pg-host", default="127.0.0.1")
    g.add_argument("--pg-port", type=int, default=5432)
    g.add_argument("--pg-name", default="jmi")
    g.add_argument("--pg-user", default="jmi", help="password from the JMI_PG_PASSWORD environment variable")
    g = ap.add_argument_group("system integration (default: keep the previous choice)")
    g.add_argument("--autostart", action=argparse.BooleanOptionalAction, default=None,
                   help="start the Control Board when you log in (fresh install default: off)")
    g.add_argument("--auto-backup", action=argparse.BooleanOptionalAction, default=None,
                   help="daily automatic database backup (fresh install default: on)")
    g.add_argument("--backup-keep", type=int, default=14, help="automatic backups to keep (default 14)")
    g = ap.add_argument_group("maintenance")
    g.add_argument("--backup", action="store_true", help="back up the database now (used by the daily schedule)")
    g.add_argument("--keep", type=int, default=14, help="with --backup: automatic backups to keep")
    g.add_argument("--diagnostics", metavar="FILE", help="write a support bundle (logs, system check, redacted config)")
    a = ap.parse_args(argv)
    target, portable = resolve_location(a.target, a.portable)
    if portable:
        os.environ["JMI_HOME"] = str(target)
        if not a.portable and a.target:
            print(f"note: {target} is not the standard location — installing in portable mode (data is kept in that folder)",
                  file=sys.stderr)

    if a.backup or a.diagnostics:
        from ..steps.core import Installer, Options, file_logger
        paths = Installer(Options(target=target, payload=target, portable=portable)).paths()
        try:
            if a.backup:
                from ..steps.integration import run_backup
                log, _ = file_logger(paths, "backup.log")
                res = run_backup(paths.ensure(), a.keep, log=lambda m: (log(m), print(m)))
            else:
                from ..steps.diagnostics import collect
                res = {"diagnostics": str(collect(Path(a.diagnostics), target, paths))}
        except Exception as exc:  # noqa: BLE001
            if a.backup:
                try:
                    file_logger(paths, "backup.log")[0](f"{time.strftime('%Y-%m-%d %H:%M:%S')} BACKUP FAILED: {exc}")
                except OSError:
                    pass
            print(f"FAILED: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(res, indent=1))
        return 0

    if a.export_data or a.import_data:
        from ..steps.core import Installer, Options
        inst = Installer(Options(target=target, payload=target, portable=portable))
        try:
            if a.export_data:
                from ..steps.transfer import export_data
                res = export_data(Path(a.export_data), inst.paths(), inst.read_state(), a.include_backups)
            else:
                from ..steps.transfer import import_data
                res = import_data(Path(a.import_data), inst)
        except Exception as exc:  # noqa: BLE001
            print(f"FAILED: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(res, indent=1))
        return 0

    if a.uninstall and (a.headless or not _gui_available()):
        from ..steps.core import uninstall
        print(json.dumps(uninstall(target, a.delete_data), indent=1))
        return 0
    if a.rollback:
        from ..steps.core import Installer, Options
        print(json.dumps(Installer(Options(target=target, payload=target)).rollback(), indent=1))
        return 0
    if a.headless:
        from ..steps.core import Installer, Options
        from ..steps.syscheck import run_all
        payload = Path(a.payload) if a.payload else default_payload()
        if not payload:
            print("No installation package found. Put the 'payload' folder next to the installer or use --payload PATH",
                  file=sys.stderr)
            return 2
        checks, ports = run_all(target, (a.web_port, a.nlp_port), portable=portable)
        for c in checks:
            print(f"[{'OK' if c.ok else ('FAIL' if c.fatal else 'WARN')}] {c.name}: {c.detail}")
        if any(not c.ok and c.fatal for c in checks):
            return 3
        opts = Options(target=target, payload=payload, portable=portable, admin_username=a.admin_user,
                       admin_email=a.admin_email, admin_password=os.environ.get("JMI_ADMIN_PASSWORD", ""),
                       web_port=ports["web_port"], nlp_port=ports["nlp_port"], create_shortcuts=not a.no_shortcuts,
                       desktop_shortcut=not a.no_shortcuts, db_engine=a.db, pg_host=a.pg_host, pg_port=a.pg_port,
                       pg_name=a.pg_name, pg_user=a.pg_user, pg_password=os.environ.get("JMI_PG_PASSWORD", ""),
                       autostart=a.autostart, auto_backup=a.auto_backup, backup_keep=a.backup_keep,
                       start_services=not a.no_start, keep_running=not a.stop_after)
        inst = Installer(opts, progress=lambda p, m: print(f"[{p:3d}%] {m}", flush=True), log=lambda s: print("    " + s.replace("\n", "\n    ")))
        try:
            res = inst.install()
        except Exception as exc:  # noqa: BLE001
            print(f"\nINSTALLATION FAILED: {exc}", file=sys.stderr)
            return 1
        print("\nWork done:\n" + "\n".join(f"  ✔ {s}" for s in res.get("steps", [])), file=sys.stderr)
        print(f"\nOpen {res.get('web_url')} or start the 'JMI Control Board'. Goodbye!\n", file=sys.stderr)
        print(json.dumps(res, indent=1))
        print(f"log: {inst.log_path}", file=sys.stderr)
        return 0
    from .gui import run_gui
    return run_gui(target=target, payload=Path(a.payload) if a.payload else default_payload(), portable=portable,
                   uninstall=a.uninstall, delete_data=a.delete_data, location_fixed=bool(a.target or a.portable or
                                                                                          os.environ.get("JMI_HOME")))


def _gui_available() -> bool:
    if sys.platform != "win32" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import PySide6  # noqa: F401
        return True
    except ImportError:
        return False


if __name__ == "__main__":  # frozen entry point
    sys.exit(main())
