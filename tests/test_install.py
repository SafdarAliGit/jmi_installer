"""Real installer integration test (slow, ~5-10 min). Requires a built payload:
    python build/build_payload.py --platform linux --runtime-dir <pbs python>
    pytest --run-installer
Installs into a temporary *portable* directory with networking disabled for pip (--no-index), verifies the services,
logs in over HTTP, upgrades, forces a failing upgrade (must roll back with data intact), rolls back, uninstalls.
"""
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLAT = "windows" if sys.platform == "win32" else "linux"
PAYLOAD = Path(os.environ.get("JMI_TEST_PAYLOAD", ROOT / "build" / "out" / PLAT / "payload"))
PASSWORD = "Install-Test-2026!"


@pytest.fixture(scope="module")
def installed(request, tmp_path_factory):
    if not request.config.getoption("--run-installer"):
        pytest.skip("use --run-installer")
    if not (PAYLOAD / "manifest.json").exists():
        pytest.skip(f"no payload at {PAYLOAD}")
    target = tmp_path_factory.mktemp("jmi-install")
    yield target
    subprocess.run([sys.executable, "-m", "jmi_installer", "--uninstall", "--headless", "--portable", str(target),
                    "--delete-data"], cwd=ROOT, capture_output=True)


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


HOST_PORTS = (_free_port(), _free_port())   # free on the HOST (a network namespace would see every port as free)


def installer(*args, payload=PAYLOAD, target=None, check=True, netns=False, extra_env=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JMI_", "VIRTUAL_ENV", "DJANGO"))}
    env["JMI_ADMIN_PASSWORD"] = PASSWORD
    env.update(extra_env or {})
    cmd = [sys.executable, "-m", "jmi_installer", "--headless", "--portable", str(target), "--payload", str(payload),
           "--no-shortcuts", "--web-port", str(HOST_PORTS[0]), "--nlp-port", str(HOST_PORTS[1]),
           *(() if any(x.endswith("auto-backup") for x in args) else ("--no-auto-backup",)), *args]
    if netns and shutil.which("unshare") and shutil.which("ip"):
        # private network namespace with only loopback: proves the installation needs no network at all
        import shlex
        cmd = ["unshare", "-rn", "sh", "-c", "ip link set lo up && exec " + " ".join(shlex.quote(str(c)) for c in cmd)]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=env, timeout=3600)
    print(r.stdout[-6000:], r.stderr[-3000:])
    if check:
        assert r.returncode == 0, r.stderr[-3000:]
    return r


def state(target):
    return json.loads((target / "install.json").read_text())


def login(port):
    jar = CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.open(f"http://127.0.0.1:{port}/api/v1/auth/csrf").read()
    token = next(c.value for c in jar if c.name == "jmi_csrftoken")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/auth/login", method="POST",
                                 data=json.dumps({"username": "admin", "password": PASSWORD}).encode(),
                                 headers={"Content-Type": "application/json", "X-CSRFToken": token,
                                          "Referer": f"http://127.0.0.1:{port}/"})
    return json.loads(op.open(req).read())


def cfg_port(target):
    import tomllib
    return tomllib.loads((target / "config" / "config.toml").read_text())["server"]["web_port"]


def control(target, action):
    st = state(target)
    py = target / "control" / "venv" / ("Scripts/python.exe" if PLAT == "windows" else "bin/python")
    return subprocess.run([py, "-m", "jmi_control", "--headless", action], capture_output=True, text=True,
                          env={**os.environ, "JMI_HOME": str(target)}, timeout=300)


def test_fresh_offline_install(installed):
    r = installer("--admin-user", "admin", "--stop-after", target=installed, netns=True)
    res = json.loads(r.stdout[r.stdout.rindex("\n{") + 1:])
    assert res["status"]["web"] == "running" and res["status"]["nlp"] == "running" and res["status"]["worker"] == "running"
    st = state(installed)
    assert st["current_version"] == "1.0.0" and not st.get("incomplete")
    assert (installed / "runtime" / "python").is_dir() and (installed / "data" / "jmi.sqlite3").exists()
    assert (installed / "bin").is_dir() and (installed / "control" / "venv").is_dir()
    assert st["installer_cmd"][-2:] == ["-m", "jmi_installer"]


def test_services_and_login(installed):
    control(installed, "start")
    import time
    port = cfg_port(installed)
    for _ in range(40):
        try:
            if json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=2).read())["db"]:
                break
        except Exception:  # noqa: BLE001
            time.sleep(1)
    me = login(port)
    assert me["role"] == "admin"
    html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode()
    assert "Job Market Intelligence" in html
    control(installed, "stop")


def make_variant(tmp_path, version, break_requirements=False):
    v = tmp_path / f"payload-{version}"
    shutil.copytree(PAYLOAD, v, symlinks=True)
    mf = json.loads((v / "manifest.json").read_text())
    mf["version"] = version
    if break_requirements:
        mf["project_requirements"] = mf["project_requirements"] + ["package-that-does-not-exist==9.9"]
    (v / "manifest.json").write_text(json.dumps(mf))
    return v


def test_upgrade_keeps_data(installed, tmp_path):
    import sqlite3
    db = installed / "data" / "jmi.sqlite3"
    con = sqlite3.connect(db)
    users_before = con.execute("SELECT COUNT(*) FROM accounts_user").fetchone()[0]
    con.close()
    installer("--stop-after", payload=make_variant(tmp_path, "1.0.1"), target=installed)
    st = state(installed)
    assert st["current_version"] == "1.0.1" and st["previous_version"] == "1.0.0"
    assert st["pre_upgrade_backup"] and Path(st["pre_upgrade_backup"]).exists()
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM accounts_user").fetchone()[0] == users_before
    con.close()


def test_failed_upgrade_rolls_back(installed, tmp_path):
    before = state(installed)
    r = installer(payload=make_variant(tmp_path, "1.0.2", break_requirements=True), target=installed, check=False)
    assert r.returncode != 0
    after = state(installed)
    assert after["current_version"] == before["current_version"] == "1.0.1"
    assert not (installed / "venvs" / "1.0.2").exists()
    control(installed, "start")
    import time
    time.sleep(8)
    assert login(cfg_port(installed))["role"] == "admin"   # still works after the failed upgrade
    control(installed, "stop")


def test_rollback_to_previous(installed):
    r = subprocess.run([sys.executable, "-m", "jmi_installer", "--rollback", "--headless", "--portable", str(installed)],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert state(installed)["current_version"] == "1.0.0"


def test_transfer_export_import_round_trip(installed, tmp_path):
    """Moving to a new computer: export everything, lose the data, import it back (migrations re-run)."""
    import sqlite3
    db = installed / "data" / "jmi.sqlite3"
    con = sqlite3.connect(db)
    users = con.execute("SELECT COUNT(*) FROM accounts_user").fetchone()[0]
    con.close()
    (installed / "data" / "uploads").mkdir(parents=True, exist_ok=True)
    (installed / "data" / "uploads" / "marker.csv").write_text("x")
    key = (installed / "config" / "secret.key").read_bytes() if (installed / "config" / "secret.key").exists() else None
    archive = tmp_path / "move.zip"
    base = [sys.executable, "-m", "jmi_installer", "--portable", str(installed)]
    r = subprocess.run(base + ["--export-data", str(archive)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    db.unlink()
    (installed / "data" / "uploads" / "marker.csv").unlink()
    r = subprocess.run(base + ["--import-data", str(archive)], cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM accounts_user").fetchone()[0] == users
    con.close()
    assert (installed / "data" / "uploads" / "marker.csv").read_text() == "x"
    if key:
        assert (installed / "config" / "secret.key").read_bytes() == key


def test_backup_schedule_autostart_and_backup_job(installed):
    """Repair with daily backups + start-at-login, run the backup job like the scheduler does, then switch both off."""
    installer("--auto-backup", "--backup-keep", "2", "--autostart", "--no-start", target=installed)
    st = state(installed)
    sched = st.get("backup_schedule")
    assert st.get("autostart") and Path(st["autostart"]["path"]).exists()
    if sched:                                           # no systemd user session and no crontab -> only a warning
        assert sched["kind"] in ("systemd-user", "crontab") and sched["keep"] == 2
    job = installed / "bin" / ("jmi-backup.cmd" if PLAT == "windows" else "jmi-backup")
    for _ in range(3):
        r = subprocess.run([str(job), "--keep", "2"], capture_output=True, text=True, timeout=300,
                           env={k: v for k, v in os.environ.items() if not k.startswith(("JMI_", "VIRTUAL_ENV"))})
        assert r.returncode == 0, r.stdout + r.stderr
    assert len(list((installed / "data" / "backups").glob("jmi-backup-*-auto*.zip"))) == 2
    assert "backup jmi-backup-" in (installed / "logs" / "backup.log").read_text()
    autostart_file = Path(st["autostart"]["path"])
    installer("--no-auto-backup", "--no-autostart", "--no-start", target=installed)
    st = state(installed)
    assert st.get("backup_schedule") is None and st.get("autostart") is None and not autostart_file.exists()
    if sched and sched["kind"] == "systemd-user":
        assert not (Path(sched["dir"]) / f"{sched['name']}.timer").exists()


def test_diagnostics_bundle(installed, tmp_path):
    import zipfile
    out = tmp_path / "diag.zip"
    r = subprocess.run([sys.executable, "-m", "jmi_installer", "--portable", str(installed), "--diagnostics", str(out)],
                       cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
    assert "summary.json" in names and "install.json" in names and any(n.startswith("logs/") for n in names)
    assert not any(n.endswith((".sqlite3", ".key")) for n in names)


def test_uninstall_keeps_data(installed):
    r = subprocess.run([sys.executable, "-m", "jmi_installer", "--uninstall", "--headless", "--portable", str(installed)],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not (installed / "venvs").exists() and not (installed / "runtime").exists() and not (installed / "control").exists()
    assert (installed / "data" / "jmi.sqlite3").exists()


def test_interrupted_install_is_repaired_by_rerun(request, tmp_path):
    """Regression: an install killed half-way (e.g. window closed) must be completed by running the installer again."""
    if not request.config.getoption("--run-installer") or not (PAYLOAD / "manifest.json").exists():
        pytest.skip("use --run-installer with a built payload")
    import signal
    import time
    target = tmp_path / "inst"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JMI_", "VIRTUAL_ENV", "DJANGO"))}
    env["JMI_ADMIN_PASSWORD"] = PASSWORD
    proc = subprocess.Popen([sys.executable, "-m", "jmi_installer", "--headless", "--portable", str(target), "--payload",
                             str(PAYLOAD), "--no-shortcuts", "--admin-user", "admin"], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        if "Installing the Control Board" in line:
            proc.send_signal(signal.SIGKILL)   # like closing the window mid-install
            break
    proc.wait(timeout=60)
    assert state(target).get("incomplete") is True
    installer("--admin-user", "admin", "--stop-after", target=target)      # rerun = repair
    st = state(target)
    assert st["current_version"] == "1.0.0" and not st.get("incomplete")
    subprocess.run([sys.executable, "-m", "jmi_installer", "--uninstall", "--headless", "--portable", str(target), "--delete-data"],
                   cwd=ROOT, capture_output=True)


# ---------------------------------------------------------------- PostgreSQL (needs server binaries: JMI_TEST_PG_BIN=<dir
# with initdb, pg_ctl, pg_dump>, e.g. `pip install pgserver` -> site-packages/pgserver/pginstall/bin)
@pytest.fixture(scope="module")
def pg_server(request, tmp_path_factory):
    if not request.config.getoption("--run-installer") or not (PAYLOAD / "manifest.json").exists():
        pytest.skip("use --run-installer with a built payload")
    bindir = os.environ.get("JMI_TEST_PG_BIN")
    if not bindir or not (Path(bindir) / "initdb").exists():
        pytest.skip("set JMI_TEST_PG_BIN to a directory with initdb / pg_ctl / pg_dump")
    data = tmp_path_factory.mktemp("pgdata")
    pwfile = tmp_path_factory.mktemp("pw") / "pw"
    pwfile.write_text("Pg-Super-2026!\n")
    subprocess.run([Path(bindir) / "initdb", "-D", data, "-U", "postgres", "--auth=scram-sha-256", f"--pwfile={pwfile}", "-E", "UTF8"],
                   check=True, capture_output=True)
    port = _free_port()
    sock = tmp_path_factory.mktemp("pgsock")
    subprocess.run([Path(bindir) / "pg_ctl", "-D", data, "-l", data / "server.log", "-w", "start",
                    "-o", f"-p {port} -c listen_addresses=127.0.0.1 -k {sock}"], check=True, capture_output=True)
    env = {**os.environ, "PGPASSWORD": "Pg-Super-2026!"}
    psql = Path(bindir) / "psql"
    for sql in ("CREATE ROLE jmi LOGIN PASSWORD 'Jmi-Pg-2026!'", "CREATE DATABASE jmi OWNER jmi"):
        subprocess.run([psql, "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-d", "postgres", "-c", sql],
                       check=True, capture_output=True, env=env)
    yield {"port": port, "bin": bindir}
    subprocess.run([Path(bindir) / "pg_ctl", "-D", data, "-m", "fast", "stop"], capture_output=True)


def test_postgresql_install_backup_and_wrong_password(pg_server, tmp_path):
    target = tmp_path / "pg-inst"
    pg = ["--db", "postgresql", "--pg-host", "127.0.0.1", "--pg-port", str(pg_server["port"]), "--pg-name", "jmi",
          "--pg-user", "jmi"]
    # wrong password: clean failure with a clear message and a diagnostics bundle, nothing half-installed
    r = installer("--admin-user", "admin", "--no-start", *pg, target=target, check=False, extra_env={"JMI_PG_PASSWORD": "wrong"})
    assert r.returncode != 0 and "password authentication failed" in r.stderr and "Diagnostics for support" in r.stderr
    # right password: full install, services healthy, login works, data really lives in PostgreSQL
    installer("--admin-user", "admin", *pg, target=target, extra_env={"JMI_PG_PASSWORD": "Jmi-Pg-2026!"})
    import tomllib
    cfg = tomllib.loads((target / "config" / "config.toml").read_text())
    assert cfg["database"]["engine"] == "postgresql" and cfg["database"]["pg_password_encrypted"].startswith("gAAAA")
    assert "Jmi-Pg-2026!" not in (target / "config" / "config.toml").read_text()
    assert not (target / "data" / "jmi.sqlite3").exists()
    assert login(cfg_port(target))["role"] == "admin"
    control(target, "stop")
    # backup job uses pg_dump
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JMI_", "VIRTUAL_ENV"))}
    env["PATH"] = pg_server["bin"] + os.pathsep + env.get("PATH", "")
    r = subprocess.run([str(target / "bin" / "jmi-backup"), "--keep", "3"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    import zipfile
    b = next((target / "data" / "backups").glob("jmi-backup-*-auto*.zip"))
    assert "jmi.pgdump" in zipfile.ZipFile(b).namelist()
    subprocess.run([sys.executable, "-m", "jmi_installer", "--uninstall", "--headless", "--portable", str(target), "--delete-data"],
                   cwd=ROOT, capture_output=True)
