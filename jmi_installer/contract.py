"""Runtime contract (copy kept in sync with jmi_control.contract and the project's jmi_shared — see runtime-contract.md).

Layout (identical in all three projects — keep in sync with documentation/runtime-contract.md):
  JMI_HOME set   -> everything under that directory: data/ config/ logs/ run/
  Windows        -> %LOCALAPPDATA%\\JobMarketIntel\\{data,logs,run}, config in %APPDATA%\\JobMarketIntel
  Linux          -> ~/.local/share/jobmarketintel/{data}, ~/.config/jobmarketintel, ~/.local/state/jobmarketintel/{logs,run}
Files: config/config.toml, config/secret.key (Fernet), data/jmi.sqlite3, data/backups/, run/state.json,
       run/netpolicy.json, run/<service>.heartbeat, run/<service>.stop, <root>/install.json
"""
from __future__ import annotations

import copy
import json
import os
import stat
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import platformdirs
import tomli_w

APP_NAME = "JobMarketIntel"
APP_DISPLAY_NAME = "AI Job Market Intelligence"


@dataclass(frozen=True)
class AppPaths:
    root: Path
    data: Path
    config: Path
    logs: Path
    run: Path

    @property
    def db_file(self) -> Path:
        return self.data / "jmi.sqlite3"

    @property
    def backups(self) -> Path:
        return self.data / "backups"

    @property
    def config_file(self) -> Path:
        return self.config / "config.toml"

    @property
    def state_file(self) -> Path:
        return self.run / "state.json"

    @property
    def netpolicy_file(self) -> Path:
        return self.run / "netpolicy.json"

    @property
    def install_file(self) -> Path:
        return self.root / "install.json"

    def ensure(self) -> "AppPaths":
        for p in (self.root, self.data, self.config, self.logs, self.run, self.backups):
            p.mkdir(parents=True, exist_ok=True)
        return self


def get_paths() -> AppPaths:
    home = os.environ.get("JMI_HOME")
    if home:
        h = Path(home).expanduser().resolve()
        return AppPaths(root=h, data=h / "data", config=h / "config", logs=h / "logs", run=h / "run")
    if os.name == "nt":
        local = Path(platformdirs.user_data_dir(APP_NAME, appauthor=False, roaming=False))
        roaming = Path(platformdirs.user_config_dir(APP_NAME, appauthor=False, roaming=True))
        return AppPaths(root=local, data=local / "data", config=roaming, logs=local / "logs", run=local / "run")
    slug = APP_NAME.lower()
    data_home = Path(platformdirs.user_data_dir(slug, appauthor=False))
    state = Path(platformdirs.user_state_dir(slug, appauthor=False))
    return AppPaths(root=data_home, data=data_home / "data", config=Path(platformdirs.user_config_dir(slug, appauthor=False)),
                    logs=state / "logs", run=state / "run")


# ------------------------------------------------------------------ config.toml
DEFAULTS = {
    "server": {"host": "127.0.0.1", "web_port": 8740, "nlp_port": 8741, "allow_lan": False},
    "database": {"engine": "sqlite", "pg_host": "127.0.0.1", "pg_port": 5432, "pg_name": "jmi", "pg_user": "jmi",
                 "pg_password_encrypted": ""},
    "frontend": {"serve": True, "dist_dir": "", "dev_mode": False, "dev_port": 5173},
    "nlp": {"mode": "service", "spacy_model": "en_core_web_sm"},
    "runtime": {"python": "", "app_dir": "", "project_dir": ""},
    "desktop": {"on_close": "ask", "auto_restart": True},
    "ollama": {"executable": ""},
}


def _merge(base, override):
    out = copy.deepcopy(base)
    for k, v in override.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Path | None = None) -> dict:
    path = path or get_paths().config_file
    data = {}
    if path.exists():
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    return _merge(DEFAULTS, data)


def update_config(changes: dict, path: Path | None = None) -> dict:
    path = path or get_paths().config_file
    cfg = _merge(load_config(path), changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as fh:
        tomli_w.dump(cfg, fh)
    os.replace(tmp, path)
    return cfg


def python_executable(cfg: dict | None = None) -> str:
    """Interpreter of the Django project's environment (written by the installer)."""
    cfg = cfg or load_config()
    return cfg["runtime"].get("python") or sys.executable


def app_dir(cfg: dict | None = None) -> Path:
    """Directory containing the project's importable packages (backend/, ai_engine/, …)."""
    cfg = cfg or load_config()
    d = cfg["runtime"].get("app_dir") or cfg["runtime"].get("project_dir") or os.environ.get("JMI_PROJECT_DIR")
    if not d:
        raise RuntimeError("Django project location unknown: set runtime.app_dir in config.toml (the installer does this) "
                           "or the JMI_PROJECT_DIR environment variable")
    return Path(d)


def project_dir(cfg: dict | None = None) -> Path | None:
    """Source checkout of the project (development only; needed for the Vite dev server)."""
    cfg = cfg or load_config()
    d = cfg["runtime"].get("project_dir") or os.environ.get("JMI_PROJECT_DIR")
    return Path(d) if d else None


def frontend_dist(cfg: dict | None = None) -> Path:
    cfg = cfg or load_config()
    d = cfg["frontend"].get("dist_dir")
    if d:
        return Path(d)
    pd = project_dir(cfg)
    return (pd / "frontend" / "dist") if pd else Path("frontend/dist")


# ------------------------------------------------------------------ secrets (same key file as the project)
def _fernet():
    from cryptography.fernet import Fernet
    key_file = get_paths().config / "secret.key"
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(Fernet.generate_key())
        if os.name != "nt":
            os.chmod(key_file, stat.S_IRUSR | stat.S_IWUSR)
    return Fernet(key_file.read_bytes().strip())


def encrypt_str(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt_str(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode() if token else ""


# ------------------------------------------------------------------ other contract files
def network_features() -> dict:
    try:
        pol = json.loads(get_paths().netpolicy_file.read_text())
        return {"online_mode": bool(pol.get("online_mode")), **{k: bool(v) for k, v in pol.get("features", {}).items()}}
    except (OSError, ValueError):
        return {"online_mode": False}


def install_info() -> dict:
    try:
        return json.loads(get_paths().install_file.read_text())
    except (OSError, ValueError):
        return {}


def installer_command() -> list[str] | None:
    """Command that runs the independently installed JMI installer (recorded in install.json)."""
    cmd = install_info().get("installer_cmd")
    return list(cmd) if cmd else None
