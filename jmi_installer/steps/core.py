"""Install / upgrade / rollback / uninstall engine (no GUI; used by the wizard and by CI tests).

Layout under the install root:
    runtime/python/            bundled CPython (python-build-standalone)
    venvs/<version>/           one virtual environment per installed Django-project version
    control/venv/              Control Board + installer (separate environment, survives project upgrades)
    setup/                     copy of the frozen installer (used for updates/uninstall)
    app/<version>/frontend/    built React files
    bin/                       launchers
    install.json               current/previous version, shortcuts, history
Data/config/logs live in the platform user directories (or under the root in portable mode).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

IS_WIN = sys.platform == "win32"


class InstallError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def open_payload(path: Path) -> tuple[Path, tempfile.TemporaryDirectory | None]:
    """Payload can be a directory or a .zip / .tar.gz of it."""
    path = Path(path)
    if path.is_dir():
        return path, None
    td = tempfile.TemporaryDirectory(prefix="jmi-payload-")
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            zf.extractall(td.name)
    elif path.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(path) as tf:
            tf.extractall(td.name, filter="data")
    else:
        raise InstallError(f"unsupported payload {path}")
    root = Path(td.name)
    inner = [p for p in root.iterdir() if p.is_dir()]
    if not (root / "manifest.json").exists() and len(inner) == 1:
        root = inner[0]
    return root, td


@dataclass
class Options:
    target: Path
    payload: Path
    portable: bool = False
    admin_username: str = ""
    admin_email: str = ""
    admin_password: str = ""
    web_port: int = 8740
    nlp_port: int = 8741
    desktop_shortcut: bool = True
    create_shortcuts: bool = True     # application menu / Start menu entry
    start_services: bool = True
    keep_running: bool = True
    # database: None = keep what is configured (upgrades) / SQLite on a fresh install
    db_engine: str | None = None          # "sqlite" | "postgresql"
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_name: str = "jmi"
    pg_user: str = "jmi"
    pg_password: str = ""
    # OS integration: None = keep the previous choice (fresh install: autostart off, daily backups on)
    autostart: bool | None = None
    auto_backup: bool | None = None
    backup_keep: int = 14


@dataclass
class Installer:
    opts: Options
    progress: Callable[[int, str], None] = lambda pct, msg: None
    log: Callable[[str], None] = print
    _payload_tmp: object = field(default=None, init=False)
    _file_log: object = field(default=None, init=False)
    log_path: object = field(default=None, init=False)
    steps_done: list = field(default_factory=list, init=False)   # human-readable summary shown at the end

    def done(self, msg: str):
        self.steps_done.append(msg)
        self.log("✔ " + msg)

    # ------------------------------------------------------------- helpers
    @property
    def root(self) -> Path:
        return Path(self.opts.target).resolve()

    def env(self) -> dict:
        e = dict(os.environ)
        e.update({"PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHONUTF8": "1", "PIP_NO_INPUT": "1"})
        e.pop("PYTHONPATH", None)
        e.pop("VIRTUAL_ENV", None)
        if self.opts.portable:
            e["JMI_HOME"] = str(self.root)
        e.pop("JMI_NLP_INPROCESS", None)
        e.pop("JMI_TASKS_EAGER", None)
        return e

    def run(self, cmd: list, timeout=1800, env=None, check=True, quiet=False, input=None) -> subprocess.CompletedProcess:
        """Run a command; output goes to the log (file only when ``quiet``)."""
        log = (self._file_log or (lambda m: None)) if quiet else self.log
        log("$ " + " ".join(str(c) for c in cmd))
        kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WIN else {}
        r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout, env=env or self.env(),  # noqa: S603
                           input=input, **kw)
        if r.stdout.strip():
            log(r.stdout.strip()[-4000:])
        if r.returncode != 0:
            self.log(r.stderr.strip()[-4000:])
            if check:
                raise InstallError(f"command failed ({r.returncode}): {' '.join(str(c) for c in cmd[:4])} …\n{r.stderr.strip()[-1500:]}")
        return r

    def venv_python(self, version: str, gui=False) -> Path:
        v = self.root / "venvs" / version
        if IS_WIN:
            return v / "Scripts" / ("pythonw.exe" if gui else "python.exe")
        return v / "bin" / "python"

    def runtime_python(self) -> Path:
        base = self.root / "runtime" / "python"
        return base / "python.exe" if IS_WIN else base / "bin" / "python3"

    def state_file(self) -> Path:
        return self.root / "install.json"

    def read_state(self) -> dict:
        try:
            return json.loads(self.state_file().read_text())
        except (OSError, ValueError):
            return {}

    def write_state(self, st: dict):
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=2))
        os.replace(tmp, self.state_file())

    def paths(self):
        if self.opts.portable:
            os.environ["JMI_HOME"] = str(self.root)
        from ..contract import get_paths
        return get_paths()

    # control board lives in its own environment, independent of the project's venv
    def control_python(self, gui=False, venv: Path | None = None) -> Path:
        v = venv or (self.root / "control" / "venv")
        if IS_WIN:
            return v / "Scripts" / ("pythonw.exe" if gui else "python.exe")
        return v / "bin" / "python"

    # ------------------------------------------------------------- steps
    def load_payload(self) -> dict:
        if Path(self.opts.payload).is_file():
            from ..checksums import verify_package
            status, msg = verify_package(Path(self.opts.payload))
            if status == "mismatch":
                raise InstallError(msg)
            self.log(f"Package {Path(self.opts.payload).name}: {msg}")
        root, self._payload_tmp = open_payload(self.opts.payload)
        self.payload_root = root
        mf = root / "manifest.json"
        if not mf.exists():
            raise InstallError("payload manifest.json missing")
        manifest = json.loads(mf.read_text())
        plat = "windows" if IS_WIN else "linux"
        if manifest.get("platform") != plat:
            raise InstallError(f"this package is for {manifest.get('platform')}, not {plat}")
        bad = [rel for rel, digest in manifest["files"].items() if not (root / rel).exists() or sha256(root / rel) != digest]
        if bad:
            raise InstallError(f"payload is incomplete or corrupted ({len(bad)} files), e.g. {bad[:3]}")
        self.manifest = manifest
        return manifest

    def install_runtime(self):
        target = self.root / "runtime" / "python"
        want = self.manifest["python_version"]
        marker = target / ".jmi-version"
        if target.exists() and marker.exists() and marker.read_text().strip() == want and self.runtime_python().exists():
            self.log(f"Python {want} runtime already present")
            self._install_vc_runtime(target)
            return
        tmp = self.root / "runtime" / "python.new"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        def owned_by_me(member, dest):
            # never restore the archive's original owner (fails or misbehaves when running as uid 0 / in containers)
            member = tarfile.tar_filter(member, dest)
            return member.replace(uid=os.getuid() if hasattr(os, "getuid") else 0,
                                  gid=os.getgid() if hasattr(os, "getgid") else 0, uname=None, gname=None, deep=False)
        with tarfile.open(self.payload_root / self.manifest["runtime"]) as tf:
            tf.extractall(tmp, filter=owned_by_me)
        inner = tmp / "python"
        src = inner if inner.is_dir() else tmp
        shutil.rmtree(target, ignore_errors=True)
        shutil.move(str(src), str(target))
        shutil.rmtree(tmp, ignore_errors=True)
        (target / ".jmi-version").write_text(want)
        self._install_vc_runtime(target)
        self.run([self.runtime_python(), "-c", "import sys, ssl, sqlite3; print(sys.version); print(sqlite3.sqlite_version)"])

    def _install_vc_runtime(self, target: Path):
        """Windows: app-local Microsoft C++ runtime DLLs next to python.exe, so compiled wheels (spaCy, NumPy,
        scikit-learn…) load on a clean Windows without the "Visual C++ Redistributable" (which needs admin rights)."""
        for rel in self.manifest.get("vc_runtime", []):
            src = self.payload_root / rel
            dst = target / src.name
            if src.exists() and not dst.exists():
                shutil.copy2(src, dst)

    def create_venv(self, version: str):
        venv = self.root / "venvs" / version
        shutil.rmtree(venv, ignore_errors=True)
        self.run([self.runtime_python(), "-m", "venv", venv])

    def install_packages(self, version: str):
        wh = self.payload_root / "wheelhouse"
        self.run([self.venv_python(version), "-m", "pip", "install", "--no-index", "--find-links", wh, "--no-warn-script-location",
                  *self.manifest["project_requirements"]], timeout=3600)
        self.run([self.venv_python(version), "-c", "import django, spacy, backend, ai_engine; spacy.load('en_core_web_sm'); print('ok')"])

    def install_control_board(self):
        """Build the Control Board (+ installer for later updates/uninstall) in its own venv, swap in on success."""
        new = self.root / "control" / "venv.new"
        shutil.rmtree(new, ignore_errors=True)
        self.run([self.runtime_python(), "-m", "venv", new])
        self.run([self.control_python(venv=new), "-m", "pip", "install", "--no-index", "--find-links",
                  self.payload_root / "wheelhouse", "--no-warn-script-location", *self.manifest["control_requirements"]], timeout=1800)
        self.run([self.control_python(venv=new), "-c", "import jmi_control, jmi_installer, PySide6; print('ok')"])
        cur = self.root / "control" / "venv"
        old = self.root / "control" / "venv.old"
        shutil.rmtree(old, ignore_errors=True)
        if cur.exists():
            os.replace(cur, old)
        os.replace(new, cur)
        shutil.rmtree(old, ignore_errors=True)
        # venv scripts embed the creation path; recreate launch scripts by re-running venv in place
        self.run([self.runtime_python(), "-m", "venv", "--upgrade", cur], check=False)

    def installer_cmd(self) -> list[str]:
        if getattr(sys, "frozen", False):
            exe = Path(sys.executable).resolve()
            dest = self.root / "setup"
            if self.root not in exe.parents:  # copy the frozen installer next to the installation
                shutil.rmtree(dest, ignore_errors=True)
                shutil.copytree(exe.parent, dest, ignore=shutil.ignore_patterns("payload"))
                exe = dest / exe.name
            return [str(exe)]
        return [str(self.control_python()), "-m", "jmi_installer"]

    def site_packages(self, version: str) -> Path:
        r = self.run([self.venv_python(version), "-c",
                      "import backend, os; print(os.path.dirname(os.path.dirname(backend.__file__)))"])
        return Path(r.stdout.strip().splitlines()[-1])

    def install_frontend(self, version: str) -> Path:
        dest = self.root / "app" / version / "frontend"
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        with zipfile.ZipFile(self.payload_root / self.manifest["frontend"]) as zf:
            zf.extractall(dest)
        if not (dest / "index.html").exists():
            raise InstallError("frontend bundle has no index.html")
        return dest

    def write_config(self, version: str, frontend: Path):
        from ..contract import update_config
        paths = self.paths().ensure()
        changes = {"server": {"web_port": self.opts.web_port, "nlp_port": self.opts.nlp_port},
                   "runtime": {"python": str(self.venv_python(version)), "app_dir": str(self.site_packages(version)),
                               "project_dir": ""},
                   "frontend": {"dist_dir": str(frontend), "serve": True, "dev_mode": False}}
        o = self.opts
        if o.db_engine == "sqlite":
            changes["database"] = {"engine": "sqlite"}
        elif o.db_engine == "postgresql":
            changes["database"] = {"engine": "postgresql", "pg_host": o.pg_host, "pg_port": int(o.pg_port), "pg_name": o.pg_name,
                                   "pg_user": o.pg_user, "pg_password_encrypted": self.encrypt_secret(version, o.pg_password)}
        update_config(changes, paths.config_file)
        return paths

    def encrypt_secret(self, version: str, value: str) -> str:
        """Encrypt with the project's own code and key file (config/secret.key), so the project can decrypt it."""
        if not value:
            return ""
        r = self.run([self.venv_python(version), "-c",
                      "import sys; from jmi_shared.secrets import encrypt_str; print(encrypt_str(sys.stdin.read()))"],
                     input=value, quiet=True)
        return r.stdout.strip().splitlines()[-1]

    def check_postgres(self, version: str) -> str:
        """Log in to the PostgreSQL server with the project's driver; Django needs CREATE rights in schema public."""
        o = self.opts
        code = ("import os, psycopg\n"
                "c = psycopg.connect(host=os.environ['JMI_PG_HOST'], port=int(os.environ['JMI_PG_PORT']), "
                "dbname=os.environ['JMI_PG_NAME'], user=os.environ['JMI_PG_USER'], password=os.environ['JMI_PG_PASSWORD'], "
                "connect_timeout=10)\n"
                "ok = c.execute(\"select has_schema_privilege(current_user, 'public', 'CREATE')\").fetchone()[0]\n"
                "print(c.info.server_version, ok)\n")
        env = {**self.env(), "JMI_PG_HOST": o.pg_host, "JMI_PG_PORT": str(o.pg_port), "JMI_PG_NAME": o.pg_name,
               "JMI_PG_USER": o.pg_user, "JMI_PG_PASSWORD": o.pg_password}
        r = self.run([self.venv_python(version), "-c", code], env=env, check=False, quiet=True, timeout=60)
        if r.returncode != 0:
            err = (r.stderr.strip().splitlines() or ["unknown error"])[-1]
            raise InstallError(f"cannot connect to PostgreSQL {o.pg_user}@{o.pg_host}:{o.pg_port}/{o.pg_name}: {err}")
        ver, ok = r.stdout.split()[-2:]
        if ok != "True":
            raise InstallError(f"PostgreSQL user '{o.pg_user}' may not create tables in schema public of '{o.pg_name}'. "
                               f"Make it the owner: ALTER DATABASE {o.pg_name} OWNER TO {o.pg_user}; "
                               f"ALTER SCHEMA public OWNER TO {o.pg_user};")
        major = int(ver) // 10000
        if major < 13:
            raise InstallError(f"PostgreSQL {major} is too old: Django 5.2 needs PostgreSQL 13 or newer")
        return f"PostgreSQL {major}"

    def manage(self, version: str, *args, env_extra=None, timeout=1800, check=True):
        env = self.env()
        env["DJANGO_SETTINGS_MODULE"] = "backend.config.settings.prod"
        env.update(env_extra or {})
        return self.run([self.venv_python(version), "-m", "backend.manage", *args], env=env, timeout=timeout, check=check)

    def migrate_safely(self, version: str, paths) -> dict:
        """Run migrations on a copy; swap in only if they succeed (data-safe upgrades)."""
        db = paths.db_file
        info = {"backup": None, "swapped": False}
        from ..contract import load_config
        if load_config(paths.config_file)["database"].get("engine") == "postgresql":
            # PostgreSQL: dump first (needs pg_dump) — each migration runs in its own transaction on the server
            if self.read_state().get("current_version"):
                r = self.manage(version, "jmi_backup", "--label", "pre-upgrade", check=False)
                if r.returncode == 0:
                    info["backup"] = r.stdout.strip().splitlines()[-1]
                else:
                    self.log("WARNING: no pre-upgrade PostgreSQL backup (is pg_dump installed?) — continuing")
            self.manage(version, "migrate", "--noinput")
            return info
        if not db.exists():
            self.manage(version, "migrate", "--noinput")
            return info
        from ..dbtools import backup
        info["backup"] = str(backup(db, paths.backups, "pre-upgrade"))
        copy = db.with_name("jmi.migrating.sqlite3")
        for f in (copy, Path(str(copy) + "-wal"), Path(str(copy) + "-shm")):
            f.unlink(missing_ok=True)
        import sqlite3
        src, dst = sqlite3.connect(db), sqlite3.connect(copy)
        src.backup(dst)
        src.close()
        dst.close()
        self.manage(version, "migrate", "--noinput", env_extra={"JMI_DB_PATH": str(copy)})
        from ..dbtools import check
        # fold the copy's write-ahead log into the file itself: only the main file is moved over the live database
        con = sqlite3.connect(copy, timeout=30)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()
        res = check(copy, full=True)
        if not res["ok"]:
            raise InstallError(f"migrated database failed integrity check: {res['messages']}")
        for suffix in ("-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
        os.replace(copy, db)
        for suffix in ("-wal", "-shm"):
            Path(str(copy) + suffix).unlink(missing_ok=True)
        info["swapped"] = True
        return info

    def db_label(self, paths) -> str:
        from ..contract import load_config
        db = load_config(paths.config_file)["database"]
        if db.get("engine") == "postgresql":
            return f"PostgreSQL {db['pg_user']}@{db['pg_host']}:{db['pg_port']}/{db['pg_name']}"
        return f"SQLite {paths.db_file}"

    def verify_database(self, paths):
        """After migrating: the SQLite file must exist and pass a quick integrity check."""
        from ..contract import load_config
        if load_config(paths.config_file)["database"].get("engine") == "postgresql":
            return
        from ..dbtools import check
        res = check(paths.db_file)
        if not res["ok"]:
            raise InstallError(f"database check failed after migration: {res['messages']}")

    def control(self, version: str | None, action: str):
        return self.run([self.control_python(), "-m", "jmi_control", "--headless", action], timeout=180, check=False, quiet=True)

    def stop_running(self):
        close_control_boards(self.log)   # an open Control Board would restart the services we stop
        if self.control_python().exists():
            self.log("Stopping running services…")
            self.control(None, "stop")
        stopped = stop_services_from_state(self.paths(), self.log)
        if stopped:
            self.log(f"Stopped {len(stopped)} JMI service process(es) that were running for this data folder: {stopped}")

    def verify(self, version: str) -> dict:
        r = self.control(version, "start")
        deadline = time.time() + 90
        status = {}
        while time.time() < deadline:
            time.sleep(3)
            r = self.control(version, "status")
            try:
                status = json.loads(r.stdout[r.stdout.rfind("\n{") + 1:] if "\n{" in r.stdout else r.stdout)
            except ValueError:
                status = {}
            if all(status.get(n, {}).get("state") == "running" for n in ("web", "nlp", "worker")):
                return status
        raise InstallError(f"services did not become healthy: { {n: s.get('state') for n, s in status.items()} }")

    # ------------------------------------------------------------- flows
    def _attach_file_log(self):
        if getattr(self, "_file_log", None):
            return
        flog, self.log_path = file_logger(self.paths())
        ui_log = self.log

        def both(msg):
            flog(msg)
            ui_log(msg)
        self.log, self._file_log = both, flog

    def install(self) -> dict:
        """Fresh install or upgrade (detected from install.json)."""
        self._attach_file_log()
        o, st = self.opts, self.read_state()
        upgrading = bool(st.get("current_version"))
        self.progress(2, "Checking installation package")
        mf = self.load_payload()
        version = mf["version"]
        if upgrading and st["current_version"] == version and not st.get("incomplete"):
            self.log(f"Version {version} is already installed — repairing")
        self.root.mkdir(parents=True, exist_ok=True)
        prev_state = dict(st)
        st.update({"incomplete": True, "installing_version": version, "portable": o.portable})
        self.write_state(st)
        mig = {"backup": None, "swapped": False}
        paths = None
        try:
            self.progress(5, "Stopping running JMI services for this data folder")
            self.stop_running()
            self.progress(10, f"Installing Python {mf['python_version']} runtime")
            self.install_runtime()
            self.done(f"Python {mf['python_version']} runtime ready ({self.runtime_python()})")
            self.progress(20, "Creating virtual environment")
            self.create_venv(version)
            self.progress(30, "Installing application and dependencies (offline)")
            self.install_packages(version)
            self.done(f"Application version {version} and its libraries installed (offline)")
            if o.db_engine == "postgresql":
                self.progress(55, "Checking the PostgreSQL server")
                self.done(f"{self.check_postgres(version)} server reachable, login and permissions OK")
            self.progress(58, "Installing the Control Board")
            self.install_control_board()
            self.done(f"Control Board {mf.get('control_version', '')} installed".replace("  ", " "))
            self.progress(65, "Installing web interface")
            fe = self.install_frontend(version)
            self.done("Web interface installed")
            self.progress(70, "Writing configuration")
            paths = self.write_config(version, fe)
            self.done(f"Configuration written ({paths.config_file})")
            self.progress(75, "Preparing database" + (" (backup + safe migration)" if upgrading else ""))
            mig = self.migrate_safely(version, paths)
            self.verify_database(paths)
            self.done(f"Database {'upgraded' if mig['swapped'] else 'ready'} ({self.db_label(paths)})"
                      + (f" — backup: {Path(mig['backup']).name}" if mig["backup"] else ""))
            self.progress(82, "Seeding reference vocabularies")
            self.manage(version, "seed_reference")
            self.done("Reference data loaded")
            if o.admin_username and o.admin_password:
                self.progress(85, "Creating administrator account")
                self.manage(version, "create_admin", "--username", o.admin_username, "--email", o.admin_email, "--reset",
                            env_extra={"JMI_ADMIN_PASSWORD": o.admin_password})
                self.done(f"Administrator account '{o.admin_username}' ready")
            lic = self.payload_root / "THIRD_PARTY_LICENSES.txt"
            if lic.exists():
                shutil.copy2(lic, self.root / "THIRD_PARTY_LICENSES.txt")
            self.progress(88, "Creating launchers and shortcuts")
            from .integration import install_id
            from .shortcuts import create_shortcuts, write_launchers
            launch_env = {"JMI_HOME": str(self.root)} if o.portable else {}
            launchers = write_launchers(self.root, self.root / "control" / "venv", launch_env)
            shortcuts = [str(p) for p in create_shortcuts(self.root, launchers, o.desktop_shortcut, menu=o.create_shortcuts,
                                                          variant=install_id(self.root) if o.portable else "")] \
                if (o.create_shortcuts or o.desktop_shortcut) else []
            self.done(f"Launcher created ({launchers['control']})" + (f" and {len(shortcuts)} shortcut(s)" if shortcuts else ""))
            integ = self.integrate_os(prev_state, launch_env)
            new_state = {
                "current_version": version, "previous_version": prev_state.get("current_version") if upgrading and prev_state.get("current_version") != version else prev_state.get("previous_version"),
                "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"), "portable": o.portable, "shortcuts": shortcuts,
                "launcher": str(launchers["control"]), "pre_upgrade_backup": mig["backup"],
                "installer_cmd": self.installer_cmd(), "control_version": mf.get("control_version"), **integ,
                "history": prev_state.get("history", []) + [{"version": version, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                                            "action": "upgrade" if upgrading else "install"}],
            }
            self.write_state(new_state)
            self._cleanup_old_venvs(keep={version, new_state.get("previous_version")})
            status = {}
            if o.start_services:
                self.progress(92, "Starting services and checking health")
                status = self.verify(version)
                self.done("Services started and healthy: " + ", ".join(n for n in ("web", "nlp", "worker") if n in status))
                if not o.keep_running:
                    self.control(version, "stop")
            self.remove_bundled_payload()
            self.progress(100, "Installation complete")
            return {"version": version, "upgraded_from": prev_state.get("current_version") if upgrading else None,
                    "root": str(self.root), "status": {k: v.get("state") for k, v in status.items()}, "launcher": new_state["launcher"],
                    "steps": list(self.steps_done), "data_dir": str(paths.data), "config_file": str(paths.config_file),
                    "log": str(self.log_path), "web_url": f"http://127.0.0.1:{o.web_port}/"}
        except Exception as exc:
            self.log(f"ERROR: {exc}")
            self.progress(100, "Failed — rolling back")
            try:
                self._rollback_failed(version, prev_state, mig, paths, upgrading)
            except Exception as rb_exc:  # noqa: BLE001 - report both problems
                self.log(f"ERROR during rollback: {rb_exc}")
            diag = self.write_diagnostics(str(exc))
            raise InstallError(f"{exc}\n\nFull log: {self.log_path}" + (f"\nDiagnostics for support: {diag}" if diag else "")) from exc
        finally:
            if self._payload_tmp is not None:
                self._payload_tmp.cleanup()

    def integrate_os(self, prev_state: dict, launch_env: dict) -> dict:
        """Start-at-login and the daily backup schedule (both per user, no admin rights). Failures only warn."""
        from . import integration as ig
        o = self.opts
        fresh = not prev_state.get("current_version")
        want_auto = o.autostart if o.autostart is not None else (False if fresh else bool(prev_state.get("autostart")))
        never_asked = fresh or "backup_schedule" not in prev_state      # installed before this option existed
        want_backup = o.auto_backup if o.auto_backup is not None else (True if never_asked else bool(prev_state.get("backup_schedule")))
        keep = o.backup_keep if o.auto_backup is not None or fresh else \
            int((prev_state.get("backup_schedule") or {}).get("keep", o.backup_keep))
        jobs = ig.write_job_launchers(self.root, self.root / "control" / "venv", launch_env)
        ig.disable_autostart(prev_state.get("autostart"))
        ig.disable_backup_schedule(prev_state.get("backup_schedule"))
        out = {"autostart": None, "backup_schedule": None}
        if want_auto:
            try:
                out["autostart"] = ig.enable_autostart(self.root, jobs)
                self.done("Control Board starts automatically when you log in")
            except Exception as exc:  # noqa: BLE001
                self.log(f"WARNING: could not set up start at login: {exc}")
        if want_backup:
            try:
                out["backup_schedule"] = ig.enable_backup_schedule(self.root, jobs, keep)
                self.done(f"Daily automatic database backup scheduled (keeps the last {keep}; "
                          f"{out['backup_schedule']['kind']})")
            except Exception as exc:  # noqa: BLE001
                self.log(f"WARNING: could not schedule automatic backups: {exc}")
        return out

    def remove_bundled_payload(self):
        """Windows setup.exe extracts the payload to <root>/setup/payload; once installed it is only dead weight
        (~400 MB). Repairs run setup.exe again, which brings its own copy."""
        bundled = (self.root / "setup" / "payload").resolve()
        try:
            if Path(self.payload_root).resolve() == bundled and bundled.is_dir():
                shutil.rmtree(bundled, ignore_errors=True)
                self.done("Removed the temporary installation package (setup\\payload)")
        except OSError:
            pass

    def write_diagnostics(self, error: str) -> str | None:
        try:
            from .diagnostics import collect
            paths = self.paths()
            out = collect(paths.logs / f"jmi-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip", self.root, paths, error)
            self.log(f"Diagnostics bundle: {out}")
            return str(out)
        except Exception as exc:  # noqa: BLE001
            self.log(f"(could not write diagnostics: {exc})")
            return None

    def _rollback_failed(self, version, prev_state, mig, paths, upgrading):
        if upgrading and mig.get("swapped") and mig.get("backup") and paths is not None and paths.db_file.exists():
            from ..dbtools import restore
            self.log("Restoring the pre-upgrade database backup")
            restore(Path(mig["backup"]), paths.db_file, paths.backups)
        if not upgrading or prev_state.get("current_version") != version:
            shutil.rmtree(self.root / "venvs" / version, ignore_errors=True)
            shutil.rmtree(self.root / "app" / version, ignore_errors=True)
        if upgrading:
            prev = prev_state.get("current_version")
            self.write_state(prev_state)
            if prev and self.venv_python(prev).exists():
                self.log(f"Kept previous version {prev}")
        else:
            self.write_state({**prev_state, "incomplete": True, "failed_version": version})

    def _cleanup_old_venvs(self, keep: set):
        for d in (self.root / "venvs").glob("*"):
            if d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
                shutil.rmtree(self.root / "app" / d.name, ignore_errors=True)

    def rollback(self) -> dict:
        st = self.read_state()
        prev, cur = st.get("previous_version"), st.get("current_version")
        if not prev or not self.venv_python(prev).exists():
            raise InstallError("no previous version is available to roll back to")
        self.stop_running()
        paths = self.paths()
        if st.get("pre_upgrade_backup") and Path(st["pre_upgrade_backup"]).exists():
            from ..dbtools import restore
            restore(Path(st["pre_upgrade_backup"]), paths.db_file, paths.backups)
        from ..contract import update_config
        update_config({"runtime": {"python": str(self.venv_python(prev)), "app_dir": str(self.site_packages(prev))},
                       "frontend": {"dist_dir": str(self.root / "app" / prev / "frontend")}}, paths.config_file)
        st.update({"current_version": prev, "previous_version": cur, "pre_upgrade_backup": None})
        st["history"] = st.get("history", []) + [{"version": prev, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "action": "rollback"}]
        self.write_state(st)
        return {"current_version": prev}


JMI_MARKERS = ("waitress", "ai_engine.server", "backend.manage", "backend.config.wsgi", "jmi_control")


def running_services_from_state(paths) -> list[dict]:
    """JMI processes recorded in run/state.json that are still alive (PID reuse is ruled out by create_time + cmdline)."""
    import psutil
    try:
        data = json.loads(paths.state_file.read_text())
    except (OSError, ValueError):
        return []
    out = []
    for name, d in data.get("services", {}).items():
        try:
            p = psutil.Process(int(d["pid"]))
            if d.get("create_time") and abs(p.create_time() - d["create_time"]) > 1.0:
                continue
            cmd = " ".join(p.cmdline())
            if any(m in cmd for m in JMI_MARKERS):
                out.append({"service": name, "pid": p.pid, "cmd": cmd[:200]})
        except (psutil.Error, KeyError, ValueError):
            continue
    return out


def _same_data_folder(proc_env: dict) -> bool:
    mine = os.environ.get("JMI_HOME")
    theirs = proc_env.get("JMI_HOME")
    if not mine and not theirs:
        return True
    return bool(mine and theirs) and Path(mine).expanduser().resolve() == Path(theirs).expanduser().resolve()


def control_boards_running() -> list:
    """Control Board GUIs (not --headless helpers) that manage the same data folder as this installer."""
    import psutil
    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = p.info["cmdline"] or []
            joined = " ".join(cmd)
            if p.pid == os.getpid() or "--headless" in cmd:
                continue
            if "jmi_control" in joined or joined.rstrip().endswith("jmi-control") or "/jmi-control " in joined + " ":
                if _same_data_folder(p.environ()):
                    out.append(p)
        except (psutil.Error, OSError):
            continue
    return out


def close_control_boards(log=print, timeout: float = 10) -> list[int]:
    import psutil
    procs = control_boards_running()
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=timeout)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    if procs:
        log(f"Closed running Control Board window(s): {[p.pid for p in procs]}")
    return [p.pid for p in procs]


def stop_services_from_state(paths, log=print, timeout: float = 10) -> list[str]:
    import psutil
    procs, names = [], []
    for s in running_services_from_state(paths):
        try:
            p = psutil.Process(s["pid"])
            for stop_name in ("worker", "collector"):
                if s["service"] == stop_name:
                    (paths.run / f"{stop_name}.stop").write_text(str(time.time()))
            procs += [p] + p.children(recursive=True)
            names.append(f"{s['service']}({s['pid']})")
        except psutil.Error:
            continue
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=timeout)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    if procs:
        try:
            paths.state_file.unlink()
        except OSError:
            pass
    return names


def file_logger(paths, name: str = "installer.log"):
    """Return (log_fn, path): append every installer message to <logs>/installer.log."""
    paths.logs.mkdir(parents=True, exist_ok=True)
    path = paths.logs / name
    fh = open(path, "a", encoding="utf-8")
    fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} JMI installer =====\n")
    fh.flush()

    def log(msg: str):
        fh.write(msg.rstrip() + "\n")
        fh.flush()
    return log, path


def uninstall(target: Path, delete_data: bool = False, log=print) -> dict:
    root = Path(target).resolve()
    inst = Installer(Options(target=root, payload=root), log=log)
    st = inst.read_state()
    if st.get("portable"):
        os.environ["JMI_HOME"] = str(root)
    inst.stop_running()
    from .shortcuts import remove_shortcuts
    remove_shortcuts(st.get("shortcuts", []), root)
    from .integration import disable_autostart, disable_backup_schedule
    disable_autostart(st.get("autostart"))
    disable_backup_schedule(st.get("backup_schedule"))
    from ..contract import get_paths
    paths = get_paths()
    removed = []
    for sub in ("runtime", "venvs", "app", "bin", "control", "setup"):
        p = root / sub
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
            removed.append(str(p))
    for f in ("install.json", "jmi.svg"):
        (root / f).unlink(missing_ok=True)
    if delete_data:
        for p in {paths.data, paths.config, paths.logs, paths.run}:
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)
                removed.append(str(p))
        try:
            root.rmdir()
        except OSError:
            pass
    return {"removed": removed, "data_kept": not delete_data, "data_dir": str(paths.data)}
