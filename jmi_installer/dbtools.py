"""SQLite backup / restore / integrity (self-contained; works when the Django project is broken).

Backup format (shared with the project's backup command): zip with jmi.sqlite3 + manifest.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

from . import __version__


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(db: Path, full: bool = False) -> dict:
    if not Path(db).exists():
        return {"ok": False, "messages": ["database file does not exist"], "size": 0}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        msgs = [r[0] for r in con.execute("PRAGMA integrity_check" if full else "PRAGMA quick_check")]
        fk = con.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            msgs.append(f"{len(fk)} foreign key violation(s)")
        return {"ok": msgs == ["ok"], "messages": msgs, "size": Path(db).stat().st_size}
    finally:
        con.close()


def vacuum(db: Path):
    con = sqlite3.connect(db, timeout=30)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("VACUUM")
    finally:
        con.close()


def _counts(db: Path) -> dict:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = {}
    try:
        for t in ("jobs_job", "jobs_skill", "jobs_jobskill", "accounts_user"):
            try:
                out[t] = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]  # noqa: S608 - fixed names
            except sqlite3.Error:
                out[t] = None
        try:
            out["_migrations"] = dict(con.execute("SELECT app, MAX(name) FROM django_migrations GROUP BY app").fetchall())
        except sqlite3.Error:
            pass
    finally:
        con.close()
    return out


def backup(db: Path, dest: Path, label: str = "manual") -> Path:
    db, dest = Path(db), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / "jmi.sqlite3"
        src, dst = sqlite3.connect(db, timeout=30), sqlite3.connect(snap)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        res = check(snap, full=True)
        if not res["ok"]:
            raise RuntimeError(f"snapshot failed integrity check: {res['messages']}")
        counts = _counts(snap)
        manifest = {"format": 1, "engine": "sqlite", "created": stamp, "label": label, "created_by": f"jmi-installer {__version__}",
                    "sha256": _sha256(snap), "size": snap.stat().st_size, "migrations": counts.pop("_migrations", {}),
                    "counts": counts}
        out = dest / f"jmi-backup-{stamp}-{label}.zip"
        i = 1
        while out.exists():
            out = dest / f"jmi-backup-{stamp}-{label}-{i}.zip"
            i += 1
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap, "jmi.sqlite3")
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return out


def read_manifest(z: Path) -> dict:
    with zipfile.ZipFile(z) as zf:
        return json.loads(zf.read("manifest.json"))


def verify(z: Path) -> dict:
    m = read_manifest(z)
    if m.get("engine") != "sqlite":
        return {"ok": True, "manifest": m, "messages": ["non-sqlite backup"]}
    with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(z) as zf:
        zf.extract("jmi.sqlite3", td)
        db = Path(td) / "jmi.sqlite3"
        if _sha256(db) != m.get("sha256"):
            return {"ok": False, "manifest": m, "messages": ["checksum mismatch"]}
        r = check(db, full=True)
        return {"ok": r["ok"], "manifest": m, "messages": r["messages"]}


def restore(z: Path, db: Path, safety_dir: Path) -> dict:
    db = Path(db)
    v = verify(z)
    if not v["ok"]:
        raise RuntimeError(f"backup verification failed: {v['messages']}")
    safety = backup(db, safety_dir, "pre-restore") if db.exists() else None
    with tempfile.TemporaryDirectory(dir=db.parent) as td, zipfile.ZipFile(z) as zf:
        zf.extract("jmi.sqlite3", td)
        for s in ("-wal", "-shm"):
            Path(str(db) + s).unlink(missing_ok=True)
        os.replace(Path(td) / "jmi.sqlite3", db)
    return {"restored": str(z), "safety_backup": str(safety) if safety else None, "manifest": v["manifest"]}


def list_backups(dest: Path) -> list[dict]:
    out = []
    for p in sorted(Path(dest).glob("jmi-backup-*.zip"), reverse=True):
        try:
            m = read_manifest(p)
        except Exception:  # noqa: BLE001
            m = {}
        out.append({"path": str(p), "name": p.name, "size": p.stat().st_size, "manifest": m})
    return out
