"""Fast installer unit tests (no payload needed)."""
import json
import tarfile

import pytest
from pathlib import Path

from jmi_installer.steps.core import InstallError, Installer, Options, open_payload
from jmi_installer.steps.syscheck import pick_free_port, run_all


def test_independent_of_other_projects():
    import subprocess
    import sys
    code = ("import sys, jmi_installer.steps.core, jmi_installer.wizard.main, jmi_installer.contract, jmi_installer.dbtools; "
            "bad=[m for m in sys.modules if m.split('.')[0] in ('django','backend','jmi_shared','ai_engine','database',"
            "'jmi_control','desktop_control')]; assert not bad, bad; print('ok')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr


def test_syscheck(tmp_path):
    checks, ports = run_all(tmp_path)
    assert {c.name for c in checks} >= {"Operating system", "Architecture", "Disk space"}
    assert ports["web_port"] != ports["nlp_port"]
    assert pick_free_port(18740) >= 18740


def _payload(tmp_path, platform="linux", tamper=False):
    import hashlib
    p = tmp_path / "payload"
    (p / "wheelhouse").mkdir(parents=True)
    f = p / "wheelhouse" / "x.whl"
    f.write_bytes(b"wheel")
    digest = hashlib.sha256(b"wheel").hexdigest()
    (p / "manifest.json").write_text(json.dumps({"platform": platform, "version": "9.9", "files": {"wheelhouse/x.whl": digest}}))
    if tamper:
        f.write_bytes(b"evil")
    return p


def test_payload_checksum_and_platform(tmp_path):
    import sys
    plat = "windows" if sys.platform == "win32" else "linux"
    Installer(Options(target=tmp_path / "t", payload=_payload(tmp_path / "a", plat))).load_payload()
    with pytest.raises(InstallError, match="corrupted"):
        Installer(Options(target=tmp_path / "t", payload=_payload(tmp_path / "b", plat, tamper=True))).load_payload()
    with pytest.raises(InstallError, match="this package is for"):
        Installer(Options(target=tmp_path / "t", payload=_payload(tmp_path / "c", "solaris"))).load_payload()


def test_payload_archive(tmp_path):
    src = _payload(tmp_path)
    arc = tmp_path / "p.tar.gz"
    with tarfile.open(arc, "w:gz") as tf:
        tf.add(src, arcname="payload")
    root, td = open_payload(arc)
    assert (root / "manifest.json").exists()
    td.cleanup()


def test_rollback_without_previous_fails(tmp_path):
    with pytest.raises(InstallError, match="no previous version"):
        Installer(Options(target=tmp_path, payload=tmp_path)).rollback()


def test_launchers(tmp_path):
    import sys
    from jmi_installer.steps.shortcuts import write_launchers
    out = write_launchers(tmp_path, tmp_path / "control" / "venv", {"JMI_HOME": str(tmp_path)})
    text = out["control"].read_text()
    assert "-m jmi_control" in text and "JMI_HOME" in text


def test_find_payload_near_frozen_layout(tmp_path):
    from jmi_installer.wizard.main import find_payload_near
    (tmp_path / "linux" / "payload").mkdir(parents=True)
    (tmp_path / "linux" / "payload" / "manifest.json").write_text("{}")
    exe_dir = tmp_path / "linux" / "dist" / "jmi-setup"       # PyInstaller onedir layout
    exe_dir.mkdir(parents=True)
    assert find_payload_near(exe_dir) == tmp_path / "linux" / "payload"
    assert find_payload_near(exe_dir, levels=0) is None


def test_running_services_detected_and_stopped_safely(tmp_path, monkeypatch):
    import subprocess
    import sys
    import time

    import psutil
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    from jmi_installer.contract import get_paths
    from jmi_installer.steps.core import running_services_from_state, stop_services_from_state
    paths = get_paths().ensure()
    jmi = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "ai_engine.server"])
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])   # not a JMI process
    try:
        time.sleep(0.3)
        ct = lambda p: psutil.Process(p.pid).create_time()  # noqa: E731
        paths.state_file.write_text(json.dumps({"services": {
            "nlp": {"pid": jmi.pid, "create_time": ct(jmi)},
            "web": {"pid": other.pid, "create_time": ct(other)},                       # cmdline lacks JMI markers
            "worker": {"pid": jmi.pid, "create_time": ct(jmi) - 500}}}))               # PID reuse guard
        found = running_services_from_state(paths)
        assert [f["service"] for f in found] == ["nlp"]
        stopped = stop_services_from_state(paths, log=lambda m: None)
        assert stopped == [f"nlp({jmi.pid})"]
        assert jmi.wait(timeout=10) is not None
        assert other.poll() is None          # unrelated process untouched
    finally:
        for p in (jmi, other):
            p.kill()


def test_menu_entry_optional(tmp_path, monkeypatch):
    import sys
    if sys.platform == "win32":
        pytest.skip("linux desktop entries")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    from jmi_installer.steps.shortcuts import create_shortcuts, write_launchers
    launchers = write_launchers(tmp_path, tmp_path / "venv", {})
    assert create_shortcuts(tmp_path, launchers, desktop=False, menu=False) == []
    made = create_shortcuts(tmp_path, launchers, desktop=False, menu=True)
    assert made and made[0].parent == tmp_path / "xdg" / "applications"


def test_install_log_written(tmp_path, monkeypatch):
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    inst = Installer(Options(target=tmp_path, payload=tmp_path / "missing", portable=True), log=lambda m: None)
    with pytest.raises(Exception):
        inst.install()
    log = (tmp_path / "logs" / "installer.log").read_text()
    assert "JMI installer" in log


def test_open_control_board_is_detected_and_closed(tmp_path, monkeypatch):
    """A Control Board GUI for the same data folder must be closed (it would restart the services being updated)."""
    import os
    import subprocess
    import sys
    import time
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    from jmi_installer.steps.core import close_control_boards, control_boards_running
    same = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "jmi_control"], env={**os.environ, "JMI_HOME": str(tmp_path)})
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "jmi_control"],
                             env={**os.environ, "JMI_HOME": str(tmp_path / "elsewhere")})
    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "jmi_control", "--headless"],
                              env={**os.environ, "JMI_HOME": str(tmp_path)})
    try:
        time.sleep(0.3)
        assert [p.pid for p in control_boards_running()] == [same.pid]
        assert close_control_boards(log=lambda m: None) == [same.pid]
        assert same.wait(timeout=10) is not None
        assert other.poll() is None and helper.poll() is None
    finally:
        for p in (same, other, helper):
            p.kill()


def test_wizard_blocks_cancel_while_installing(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox, QWizard
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    from jmi_installer.wizard.gui import InstallWizard
    w = InstallWizard(tmp_path, None, portable=True)
    w.set_busy(True)
    assert not w.button(QWizard.CancelButton).isEnabled()
    w.reject()
    assert w.isVisible() is False or w.result() == 0   # not closed by reject while busy
    w.set_busy(False)
    assert w.button(QWizard.CancelButton).isEnabled()


def _qt_app():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_wizard_updates_widgets_only_on_gui_thread(tmp_path, monkeypatch):
    """Regression: progress was connected to a lambda, which PySide6 runs in the worker thread -> the wizard crashed
    ("window disappears after some progress"). Every UI update must run on the GUI thread, then the summary appears."""
    import threading
    import time
    app = _qt_app()
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    from jmi_installer.wizard import gui
    seen = []
    w = gui.InstallWizard(tmp_path, None, portable=True)
    page = w.install_page
    page.running = True
    real_bar, real_log = page.bar.setValue, page.details.appendPlainText
    page.bar.setValue = lambda v: (seen.append(threading.get_ident()), real_bar(v))
    page.details.appendPlainText = lambda t: (seen.append(threading.get_ident()), real_log(t))

    def job(worker):
        for i in range(50):
            worker.progress.emit(i * 2, f"step {i}")
            worker.log.emit(f"line {i}")
            time.sleep(0.002)
        return {"version": "9.9", "root": str(tmp_path), "steps": ["Python runtime ready", "Database ready"],
                "web_url": "http://127.0.0.1:1/", "data_dir": "d", "config_file": "c", "log": "l", "launcher": ""}
    page._start(job)
    deadline = time.time() + 10
    while not page.done and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert page.done and seen and set(seen) == {threading.get_ident()}
    fin = gui.FinishPage(w)
    w.addPage(fin)
    fin.initializePage()
    html = fin.info.toPlainText()
    assert "Python runtime ready" in html and "Database ready" in html and "http://127.0.0.1:1/" in html


def test_resolve_location(tmp_path, monkeypatch):
    from jmi_installer.wizard.main import per_user_root, resolve_location
    monkeypatch.delenv("JMI_HOME", raising=False)
    assert resolve_location(None, None) == (per_user_root(), False)
    assert resolve_location(str(per_user_root()), None)[1] is False
    assert resolve_location(str(tmp_path / "elsewhere"), None) == ((tmp_path / "elsewhere").resolve(), True)
    assert resolve_location(None, str(tmp_path)) == (tmp_path.resolve(), True)
    # updates / rollback / uninstall started by the Control Board of a portable install inherit JMI_HOME
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    assert resolve_location(None, None) == (tmp_path.resolve(), True)


def test_launcher_and_shortcut_quoting(tmp_path):
    from pathlib import Path
    import sys
    from jmi_installer.steps.shortcuts import _desktop_exec_arg, _ps_quote, write_launchers
    assert _ps_quote("C:\\Users\\O'Brien\\x") == "'C:\\Users\\O''Brien\\x'"
    assert _desktop_exec_arg(Path("/home/a b/100%/jmi")) == '"/home/a b/100%%/jmi"'
    if sys.platform != "win32":
        import subprocess
        root = tmp_path / "it's here"
        venv = root / "control" / "venv"
        (venv / "bin").mkdir(parents=True)
        fake = venv / "bin" / "python"
        fake.write_text("#!/bin/sh\necho \"$JMI_HOME|$*\"\n")
        fake.chmod(0o755)
        sh = write_launchers(root, venv, {"JMI_HOME": str(root)})["control"]
        out = subprocess.run([sh, "x"], capture_output=True, text=True).stdout.strip()
        assert out == f"{root}|-m jmi_control x"


def test_transfer_export_contains_everything(tmp_path, monkeypatch):
    import json
    import sqlite3
    import zipfile
    monkeypatch.setenv("JMI_HOME", str(tmp_path / "home"))
    from jmi_installer.contract import get_paths, update_config
    from jmi_installer.steps.transfer import export_data
    paths = get_paths().ensure()
    con = sqlite3.connect(paths.db_file)
    con.execute("CREATE TABLE accounts_user (id INTEGER)")
    con.execute("INSERT INTO accounts_user VALUES (1)")
    con.commit()
    con.close()
    (paths.config / "secret.key").write_text("k")
    (paths.config / "django.key").write_text("d")
    (paths.data / "uploads" / "2026").mkdir(parents=True)
    (paths.data / "uploads" / "2026" / "jobs.csv").write_text("a,b")
    update_config({"server": {"web_port": 9999}, "runtime": {"python": "/machine/specific"}}, paths.config_file)
    out = export_data(tmp_path / "t.zip", paths, {"current_version": "1.0.0"}, log=lambda m: None)
    with zipfile.ZipFile(out["archive"]) as zf:
        names = set(zf.namelist())
        settings = json.loads(zf.read("settings.json"))
    assert {"keys/secret.key", "keys/django.key", "files/uploads/2026/jobs.csv", "transfer.json"} <= names
    assert any(n.startswith("database/jmi-backup-") for n in names)
    assert "runtime" not in settings and settings["server"]["web_port"] == 9999


def test_syscheck_refuses_root_for_per_user_install(monkeypatch):
    import os
    from jmi_installer.steps import syscheck
    if not hasattr(os, "geteuid"):
        pytest.skip("POSIX only")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.delenv("JMI_ALLOW_ROOT", raising=False)
    assert syscheck.user_check(portable=False).ok is False
    assert syscheck.user_check(portable=True).ok is True


def test_uninstall_keeps_shortcut_of_another_installation(tmp_path):
    from jmi_installer.steps.shortcuts import remove_shortcuts
    mine, other = tmp_path / "mine.desktop", tmp_path / "other.desktop"
    mine.write_text(f'Exec="{tmp_path}/inst/bin/jmi-control"\n')
    other.write_text('Exec="/home/u/.local/share/jobmarketintel/bin/jmi-control"\n')
    remove_shortcuts([str(mine), str(other)], tmp_path / "inst")
    assert not mine.exists() and other.exists()


def test_prune_keeps_newest_automatic_backups_only(tmp_path):
    from jmi_installer.steps.integration import prune_backups
    for i in range(5):
        (tmp_path / f"jmi-backup-2026010{i}-120000-auto.zip").write_text("x")
    (tmp_path / "jmi-backup-20250101-120000-manual.zip").write_text("x")
    (tmp_path / "jmi-backup-20250101-120000-pre-upgrade.zip").write_text("x")
    gone = prune_backups(tmp_path, keep=2)
    assert len(gone) == 3 and "jmi-backup-20260100-120000-auto.zip" in gone
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["jmi-backup-20250101-120000-manual.zip", "jmi-backup-20250101-120000-pre-upgrade.zip",
                    "jmi-backup-20260103-120000-auto.zip", "jmi-backup-20260104-120000-auto.zip"]


def test_run_backup_sqlite(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    from jmi_installer.contract import get_paths
    from jmi_installer.steps.integration import run_backup
    paths = get_paths().ensure()
    sqlite3.connect(paths.db_file).execute("CREATE TABLE t (x)").connection.commit()
    for _ in range(3):
        res = run_backup(paths, keep=2, log=lambda m: None)
    assert Path(res["backup"]).exists() and len(list(paths.backups.glob("*-auto*.zip"))) == 2


def test_backup_schedule_systemd_and_cron(tmp_path, monkeypatch):
    import subprocess
    from jmi_installer.steps import integration as ig
    monkeypatch.setattr(ig, "IS_WIN", False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    calls, crontab = [], {"text": "0 1 * * * other-job\n"}

    def fake_run(cmd, **kw):
        cmd = [str(c) for c in cmd]
        calls.append(cmd)
        if cmd[:2] == ["crontab", "-l"]:
            return subprocess.CompletedProcess(cmd, 0, crontab["text"], "")
        if cmd[:2] == ["crontab", "-"]:
            crontab["text"] = kw["input"]
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(ig, "_run", fake_run)
    launch = {"backup": tmp_path / "it's" / "jmi-backup"}
    monkeypatch.setattr(ig, "_systemd_user_ok", lambda: True)
    monkeypatch.setattr(ig.shutil, "which", lambda n: "/usr/bin/" + n)
    info = ig.enable_backup_schedule(tmp_path, launch, keep=7)
    assert info["kind"] == "systemd-user"
    timer = Path(info["dir"]) / f"{info['name']}.timer"
    svc = Path(info["dir"]) / f"{info['name']}.service"
    assert "Persistent=true" in timer.read_text() and "--keep 7" in svc.read_text() and f'ExecStart=/usr/bin/env "{tmp_path}/it\'s/jmi-backup" --keep 7' in svc.read_text()
    ig.disable_backup_schedule(info)
    assert not timer.exists() and not svc.exists()
    monkeypatch.setattr(ig, "_systemd_user_ok", lambda: False)
    info = ig.enable_backup_schedule(tmp_path, launch, keep=3)
    assert info["kind"] == "crontab" and "other-job" in crontab["text"] and info["marker"] in crontab["text"]
    ig.disable_backup_schedule(info)
    assert crontab["text"].strip() == "0 1 * * * other-job"


def test_autostart_linux(tmp_path, monkeypatch):
    from jmi_installer.steps import integration as ig
    monkeypatch.setattr(ig, "IS_WIN", False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    info = ig.enable_autostart(tmp_path / "inst", {"autostart": tmp_path / "inst" / "bin" / "jmi-control"})
    text = Path(info["path"]).read_text()
    assert info["path"].startswith(str(tmp_path / "autostart")) and "--start-all" in text
    ig.disable_autostart(info)
    assert not Path(info["path"]).exists()


def test_diagnostics_redacts_secrets(tmp_path, monkeypatch):
    import zipfile
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    from jmi_installer.contract import get_paths, update_config
    from jmi_installer.steps.diagnostics import collect
    paths = get_paths().ensure()
    update_config({"database": {"pg_password_encrypted": "gAAAA-secret-token"}}, paths.config_file)
    (paths.logs / "web.log").write_text("hello\n")
    (paths.config / "secret.key").write_text("KEY")
    out = collect(tmp_path / "d.zip", tmp_path, paths, "boom")
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        cfg = zf.read("config.toml").decode()
    assert {"summary.json", "config.toml", "logs/web.log", "error.txt"} <= names
    assert "gAAAA-secret-token" not in cfg and "<redacted>" in cfg and not any("secret.key" in n for n in names)


def test_payload_archive_with_wrong_checksum_is_rejected(tmp_path):
    from jmi_installer.steps.core import InstallError, Installer, Options
    arc = tmp_path / "jmi-payload-1.0.0-linux.tar.gz"
    arc.write_bytes(b"not really a payload")
    (tmp_path / f"{arc.name}.sha256").write_text("0" * 64 + f"  {arc.name}\n")
    inst = Installer(Options(target=tmp_path / "t", payload=arc, portable=True), log=lambda m: None)
    with pytest.raises(InstallError, match="damaged or was modified"):
        inst.load_payload()


def test_bundled_windows_payload_removed_after_install(tmp_path):
    from jmi_installer.steps.core import Installer, Options
    bundled = tmp_path / "setup" / "payload"
    bundled.mkdir(parents=True)
    (bundled / "manifest.json").write_text("{}")
    inst = Installer(Options(target=tmp_path, payload=bundled, portable=True), log=lambda m: None)
    inst.payload_root = bundled
    inst.remove_bundled_payload()
    assert not bundled.exists() and (tmp_path / "setup").exists()
    other = tmp_path / "elsewhere" / "payload"            # a payload the user chose must never be deleted
    other.mkdir(parents=True)
    inst.payload_root = other
    inst.remove_bundled_payload()
    assert other.exists()


def test_wizard_database_page(tmp_path):
    _qt_app()
    from jmi_installer.wizard import gui
    w = gui.InstallWizard(tmp_path, None, portable=True)
    page = gui.DatabasePage(w)
    assert page.sqlite.isChecked() and not page.keep.isVisible()
    page.validatePage()
    assert w.db == {"db_engine": "sqlite"}
    page.pg.setChecked(True)
    page.host.setText("db.local")
    page.pw.setText("s3cret")
    assert page.validatePage() and w.db["db_engine"] == "postgresql" and w.db["pg_host"] == "db.local"


def test_portable_shortcuts_do_not_collide_with_standard_install(tmp_path, monkeypatch):
    import sys
    if sys.platform == "win32":
        pytest.skip("Linux .desktop naming")
    from jmi_installer.steps import shortcuts
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(shortcuts, "_xdg_desktop_dir", lambda: tmp_path / "nodesk")
    (tmp_path / "std").mkdir()
    (tmp_path / "p").mkdir()
    std = shortcuts.create_shortcuts(tmp_path / "std", {"control": tmp_path / "std/bin/jmi-control"}, desktop=False)
    port = shortcuts.create_shortcuts(tmp_path / "p", {"control": tmp_path / "p/bin/jmi-control"}, desktop=False, variant="ab12cd34")
    assert std[0] != port[0] and std[0].exists() and port[0].exists()
    shortcuts.remove_shortcuts([str(port[0])], tmp_path / "p")
    assert std[0].exists() and "std/bin/jmi-control" in std[0].read_text()
