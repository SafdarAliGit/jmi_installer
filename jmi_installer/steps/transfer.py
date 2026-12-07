"""Move an installation's data to another computer (Linux <-> Windows works: SQLite files and keys are portable).

    export:  jmi-setup --export-data jmi-transfer.zip      (on the old computer)
    import:  jmi-setup --import-data jmi-transfer.zip      (on the new computer, after installing the application)

The transfer archive holds:
    database/jmi-backup-*.zip   consistent online snapshot of the SQLite database (dbtools backup format)
    keys/secret.key             Fernet key — WITHOUT it stored credentials (PostgreSQL / API passwords) cannot be decrypted
    keys/django.key             Django SECRET_KEY (keeps sessions / signed links valid)
    settings.json               machine-independent config.toml sections (ports, database, NLP, desktop options)
    files/<dir>/...             uploads, reports, trained models (data/ sub-folders, except backups)
    transfer.json               format, source OS, versions, counts
Machine-specific settings (interpreter, install paths, frontend dir) are never copied: the new installation keeps its own.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from .. import __version__

PORTABLE_SECTIONS = ("server", "database", "nlp", "desktop")
DATA_DIRS = ("uploads", "reports", "models")
KEYS = ("secret.key", "django.key")


class TransferError(RuntimeError):
    pass


def export_data(dest: Path, paths, install_state: dict, include_backups: bool = False, log=print) -> dict:
    from ..contract import load_config
    from ..dbtools import backup
    cfg = load_config(paths.config_file)
    if cfg["database"].get("engine") == "postgresql":
        raise TransferError("this installation uses PostgreSQL: move the database with pg_dump / pg_restore and copy the "
                            "config folder (secret.key!) manually — --export-data handles SQLite installations")
    if not paths.db_file.exists():
        raise TransferError(f"no database found at {paths.db_file}")
    dest = Path(dest).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        snap = backup(paths.db_file, Path(td), "transfer")       # safe while the services are running
        log(f"Database snapshot: {snap.name}")
        tmp = dest.with_suffix(".partial")
        counts = {}
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.write(snap, f"database/{snap.name}")
            for k in KEYS:
                f = paths.config / k
                if f.exists():
                    zf.write(f, f"keys/{k}")
            zf.writestr("settings.json", json.dumps({s: cfg.get(s, {}) for s in PORTABLE_SECTIONS}, indent=1))
            dirs = DATA_DIRS + (("backups",) if include_backups else ())
            for d in dirs:
                n = 0
                for f in (paths.data / d).rglob("*"):
                    if f.is_file():
                        zf.write(f, f"files/{d}/{f.relative_to(paths.data / d).as_posix()}")
                        n += 1
                counts[d] = n
            meta = {"format": 1, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "source_os": platform.system(),
                    "app_version": install_state.get("current_version"), "created_by": f"jmi-installer {__version__}",
                    "database": f"database/{snap.name}", "files": counts}
            zf.writestr("transfer.json", json.dumps(meta, indent=1))
        os.replace(tmp, dest)
    log(f"Exported to {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
    return {"archive": str(dest), **meta}


def _safe_members(zf: zipfile.ZipFile, prefix: str):
    for name in zf.namelist():
        if name.startswith(prefix) and not name.endswith("/"):
            rel = Path(name[len(prefix):])
            if rel.is_absolute() or ".." in rel.parts:
                raise TransferError(f"unsafe path in archive: {name}")
            yield name, rel


def import_data(archive: Path, inst, log=print) -> dict:
    """Restore a transfer archive into the installation managed by ``inst`` (a core.Installer). Runs migrations, so an
    export from an older application version is upgraded to the installed one."""
    from ..contract import update_config
    from ..dbtools import backup, restore
    st = inst.read_state()
    version = st.get("current_version")
    if not version or not inst.venv_python(version).exists():
        raise TransferError("install the application on this computer first, then import the data")
    archive = Path(archive).expanduser().resolve()
    with zipfile.ZipFile(archive) as zf:
        try:
            meta = json.loads(zf.read("transfer.json"))
        except KeyError as exc:
            raise TransferError("not a JMI transfer archive (transfer.json missing)") from exc
        inst.stop_running()
        paths = inst.paths().ensure()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safety = backup(paths.db_file, paths.backups, "pre-import") if paths.db_file.exists() else None
        with tempfile.TemporaryDirectory() as td:
            zf.extract(meta["database"], td)
            restore(Path(td) / meta["database"], paths.db_file, paths.backups)
        log(f"Database restored (previous database saved as {safety.name if safety else '—'})")
        for name, rel in _safe_members(zf, "keys/"):
            dst = paths.config / rel.name
            if dst.exists() and dst.read_bytes() != zf.read(name):
                shutil.copy2(dst, dst.with_name(f"{dst.name}.before-import-{stamp}"))
            dst.write_bytes(zf.read(name))
            if os.name != "nt":
                os.chmod(dst, 0o600)
        settings = {k: v for k, v in json.loads(zf.read("settings.json")).items() if k in PORTABLE_SECTIONS}
        # ports were chosen free on THIS computer by the installer: keep them, take only the LAN choice
        settings["server"] = {"allow_lan": bool(settings.get("server", {}).get("allow_lan", False))}
        update_config(settings, paths.config_file)
        restored = 0
        for name, rel in _safe_members(zf, "files/"):
            dst = paths.data / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(name) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
            restored += 1
    log(f"Restored {restored} file(s) (uploads, reports, models)")
    inst.migrate_safely(version, paths)
    inst.verify_database(paths)
    log("Database migrated to the installed version and checked")
    return {"imported": str(archive), "from_os": meta.get("source_os"), "from_version": meta.get("app_version"),
            "to_version": version, "files": restored, "safety_backup": str(safety) if safety else None}
