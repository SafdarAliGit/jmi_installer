"""PySide6 installation wizard."""
from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QSpinBox, QTextBrowser,
                               QVBoxLayout, QWidget, QWizard, QWizardPage)

from ..contract import APP_DISPLAY_NAME

LICENSE = """AI Job Market Intelligence — licence and data notice

• The application runs entirely on this computer. Offline mode is the default: it makes no network requests.
• Online features (job-search APIs, scraping, external AI) stay disabled until an administrator explicitly enables and
  validates them. You are responsible for complying with the terms of any provider or website you configure.
• The software never generates job data or market statistics; all figures come from data you import or collect.
• Bundled third-party components (Python, Django, spaCy, PySide6/Qt (LGPL), React, Plotly, …) are distributed under
  their own open-source licences, listed in THIRD_PARTY_LICENSES.txt in the installation directory.
"""


class Worker(QObject):
    progress = Signal(int, str)
    log = Signal(str)
    finished = Signal(object, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.finished.emit(self.fn(self), "")
        except Exception as exc:  # noqa: BLE001
            self.finished.emit(None, str(exc))


class Welcome(QWizardPage):
    def __init__(self, state):
        super().__init__()
        self.setTitle(f"Welcome to {APP_DISPLAY_NAME}")
        lay = QVBoxLayout(self)
        mode = "upgrade" if state.get("current_version") else "install"
        txt = (f"This wizard will {'upgrade your existing installation (version ' + state['current_version'] + ')' if mode == 'upgrade' else 'install the application'} "
               "for your user account. No administrator rights and no internet connection are needed — everything required "
               "(Python runtime, libraries, language models and the web interface) is included in this package.")
        lab = QLabel(txt)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        if mode == "upgrade":
            n = QLabel("Your database is backed up automatically and migrated on a copy first. If anything fails, the previous "
                       "version and data are restored.")
            n.setWordWrap(True)
            lay.addWidget(n)


class LicensePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Licence and data notice")
        lay = QVBoxLayout(self)
        t = QTextBrowser()
        t.setPlainText(LICENSE)
        lay.addWidget(t)
        self.accept = QCheckBox("I accept")
        self.accept.toggled.connect(self.completeChanged)
        lay.addWidget(self.accept)

    def isComplete(self):
        return self.accept.isChecked()


class CheckPage(QWizardPage):
    def __init__(self, wiz):
        super().__init__()
        self.wiz = wiz
        self.setTitle("System check")
        self.lay = QVBoxLayout(self)
        self.out = QLabel()
        self.out.setWordWrap(True)
        self.lay.addWidget(self.out)
        row = QHBoxLayout()
        self.choose = QPushButton("Choose installation package…")
        self.choose.clicked.connect(self.choose_payload)
        row.addWidget(self.choose)
        row.addStretch()
        self.lay.addLayout(row)
        self.lay.addStretch()
        self.ok = False

    def choose_payload(self):
        d = QFileDialog.getExistingDirectory(self, "Select the 'payload' folder (contains manifest.json)", str(Path.home()))
        if not d:
            f, _ = QFileDialog.getOpenFileName(self, "…or select a payload archive", str(Path.home()),
                                               "Payload (*.tar.gz *.zip)")
            d = f
        if d:
            p = Path(d)
            if p.is_dir() and not (p / "manifest.json").exists() and (p / "payload" / "manifest.json").exists():
                p = p / "payload"
            self.wiz.payload = p
            self.initializePage()

    def initializePage(self):
        from ..steps.syscheck import run_all
        checks, ports = run_all(self.wiz.target, portable=self.wiz.portable)
        self.wiz.ports = ports
        lines = []
        for c in checks:
            icon = "✔" if c.ok else ("✘" if c.fatal else "⚠")
            lines.append(f"{icon} <b>{c.name}</b>: {c.detail}")
        payload = self.wiz.payload
        valid = bool(payload) and (Path(payload).is_file() or (Path(payload) / "manifest.json").exists())
        if valid and Path(payload).is_dir():
            try:
                m = json.loads((Path(payload) / "manifest.json").read_text())
                lines.append(f"✔ <b>Installation package</b>: version {m.get('version')} for {m.get('platform')} — {payload}")
            except ValueError:
                valid = False
        if not valid:
            lines.append("✘ <b>Installation package</b>: not found — press “Choose installation package…”")
        elif Path(payload).is_file():
            lines.append(f"✔ <b>Installation package</b>: {payload}")
        self.choose.setVisible(not valid)
        from ..contract import get_paths
        from ..steps.core import running_services_from_state
        from ..steps.core import control_boards_running
        boards = control_boards_running()
        if boards:
            lines.append(f"⚠ <b>Control Board</b>: {len(boards)} open window(s) for this data folder will be closed "
                         "during installation (they would otherwise restart the services being updated).")
        running = running_services_from_state(get_paths())
        if running:
            lines.append("⚠ <b>Running services</b>: " + ", ".join(f"{r['service']} (pid {r['pid']})" for r in running) +
                         " are running for this data folder and will be stopped during installation.")
        self.ok = all(c.ok or not c.fatal for c in checks) and valid
        self.out.setText("<br>".join(lines))
        self.completeChanged.emit()

    def isComplete(self):
        return self.ok


class LocationPage(QWizardPage):
    def __init__(self, wiz):
        super().__init__()
        self.wiz = wiz
        self.setTitle("Installation folder")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.path = QLineEdit(str(wiz.target))
        row.addWidget(self.path)
        b = QPushButton("Browse…")
        b.clicked.connect(self.browse)
        row.addWidget(b)
        lay.addLayout(row)
        if wiz.location_fixed or wiz.state.get("current_version"):
            # chosen on the command line / by the Windows setup, or an existing installation being upgraded or repaired
            self.path.setReadOnly(True)
            b.setEnabled(False)
        self.where = QLabel()
        self.where.setWordWrap(True)
        lay.addWidget(self.where)
        self.path.textChanged.connect(self._explain)
        self.menu = QCheckBox("Add to the application menu / Start menu")
        self.menu.setChecked(True)
        lay.addWidget(self.menu)
        self.desk = QCheckBox("Create a desktop shortcut")
        self.desk.setChecked(True)
        lay.addWidget(self.desk)
        st = wiz.state
        fresh = not st.get("current_version")
        self.autostart = QCheckBox("Start the Control Board (and the services) when I log in")
        self.autostart.setChecked(bool(st.get("autostart")) and not fresh)
        lay.addWidget(self.autostart)
        row2 = QHBoxLayout()
        self.backup = QCheckBox("Back up the database automatically every day, keeping the last")
        self.backup.setChecked(fresh or "backup_schedule" not in st or bool(st.get("backup_schedule")))
        self.keep = QSpinBox(minimum=1, maximum=365, value=int((st.get("backup_schedule") or {}).get("keep", 14)))
        self.keep.setSuffix(" backups")
        self.backup.toggled.connect(self.keep.setEnabled)
        self.keep.setEnabled(self.backup.isChecked())
        row2.addWidget(self.backup)
        row2.addWidget(self.keep)
        row2.addStretch()
        lay.addLayout(row2)
        self._explain()

    def _is_portable(self) -> bool:
        from .main import per_user_root
        try:
            return self.wiz.portable or Path(self.path.text()).expanduser().resolve() != per_user_root().resolve()
        except OSError:
            return True

    def _explain(self):
        if self._is_portable():
            self.where.setText("<b>Portable installation:</b> the application <i>and</i> your data (database, uploads, reports, "
                               "backups, settings) are all kept inside this folder — you can move or copy the whole folder.")
        else:
            self.where.setText("Your data (database, uploads, reports, backups) is stored in your user profile and is kept on "
                               "upgrades.")

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose folder", self.path.text())
        if d:
            self.path.setText(d)

    def validatePage(self):
        import os
        self.wiz.target = Path(self.path.text()).expanduser().resolve()
        self.wiz.portable = self._is_portable()
        if self.wiz.portable:
            os.environ["JMI_HOME"] = str(self.wiz.target)
        self.wiz.desktop = self.desk.isChecked()
        self.wiz.menu = self.menu.isChecked()
        self.wiz.autostart = self.autostart.isChecked()
        self.wiz.auto_backup = self.backup.isChecked()
        self.wiz.backup_keep = self.keep.value()
        return True


class DatabasePage(QWizardPage):
    """SQLite (built in, nothing to set up) or an existing PostgreSQL server."""

    def __init__(self, wiz):
        super().__init__()
        self.wiz = wiz
        self.setTitle("Database")
        self.setSubTitle("Where the application stores its data.")
        lay = QVBoxLayout(self)
        self.keep = QRadioButton("Keep the current database settings")
        self.sqlite = QRadioButton("Built-in database (SQLite) — recommended, nothing to set up")
        self.pg = QRadioButton("PostgreSQL server (for large data sets or several users)")
        for b in (self.keep, self.sqlite, self.pg):
            lay.addWidget(b)
        self.keep.setVisible(bool(wiz.state.get("current_version")))
        (self.keep if wiz.state.get("current_version") else self.sqlite).setChecked(True)
        self.box = QWidget()
        f = QFormLayout(self.box)
        self.host, self.port = QLineEdit("127.0.0.1"), QSpinBox(minimum=1, maximum=65535, value=5432)
        self.name, self.user = QLineEdit("jmi"), QLineEdit("jmi")
        self.pw = QLineEdit(echoMode=QLineEdit.Password)
        for k, w in (("Server", self.host), ("Port", self.port), ("Database", self.name), ("User", self.user),
                     ("Password", self.pw)):
            f.addRow(k, w)
        test = QPushButton("Test server")
        test.clicked.connect(self.test)
        f.addRow(test)
        self.msg = QLabel("The database and user must already exist, with the user as owner. The login is checked during "
                          "installation; if it fails, nothing is changed. Automatic backups need the PostgreSQL client "
                          "tools (pg_dump).")
        self.msg.setWordWrap(True)
        f.addRow(self.msg)
        lay.addWidget(self.box)
        lay.addStretch()
        for b in (self.keep, self.sqlite, self.pg):
            b.toggled.connect(lambda _=False: self.box.setVisible(self.pg.isChecked()))
        self.box.setVisible(self.pg.isChecked())

    def test(self):
        import socket
        try:
            with socket.create_connection((self.host.text().strip(), self.port.value()), timeout=5):
                pass
            self.msg.setText("✔ The server answers on this address. The login is checked during installation.")
        except OSError as exc:
            self.msg.setText(f"✘ No PostgreSQL server reachable at {self.host.text()}:{self.port.value()} ({exc}).")

    def validatePage(self):
        w = self.wiz
        if self.keep.isChecked():
            w.db = None
        elif self.sqlite.isChecked():
            w.db = {"db_engine": "sqlite"}
        else:
            if not (self.host.text().strip() and self.name.text().strip() and self.user.text().strip()):
                self.msg.setText("Server, database and user are required.")
                return False
            w.db = {"db_engine": "postgresql", "pg_host": self.host.text().strip(), "pg_port": self.port.value(),
                    "pg_name": self.name.text().strip(), "pg_user": self.user.text().strip(), "pg_password": self.pw.text()}
        return True


class AdminPage(QWizardPage):
    def __init__(self, wiz):
        super().__init__()
        self.wiz = wiz
        self.setTitle("Administrator account")
        self.setSubTitle("This account manages users, settings and online features.")
        self.setCommitPage(True)          # pressing "Install" starts the installation; no way back afterwards
        self.setButtonText(QWizard.CommitButton, "Install")
        f = QFormLayout(self)
        self.user = QLineEdit("admin")
        self.email = QLineEdit()
        self.pw = QLineEdit(echoMode=QLineEdit.Password)
        self.pw2 = QLineEdit(echoMode=QLineEdit.Password)
        self.msg = QLabel()
        self.msg.setStyleSheet("color:#d03b3b")
        for k, w in (("Username", self.user), ("Email (optional)", self.email), ("Password", self.pw), ("Confirm password", self.pw2)):
            f.addRow(k, w)
        f.addRow(self.msg)

    def initializePage(self):
        if self.wiz.state.get("current_version"):
            self.setSubTitle("Upgrading: leave the password empty to keep existing accounts unchanged.")

    def validatePage(self):
        upgrading = bool(self.wiz.state.get("current_version"))
        if upgrading and not self.pw.text():
            self.wiz.admin = None
            return True
        p = self.pw.text()
        if len(p) < 8 or p.isdigit():
            self.msg.setText("Use at least 8 characters, not only digits.")
            return False
        if p != self.pw2.text():
            self.msg.setText("Passwords do not match.")
            return False
        if not self.user.text().strip():
            self.msg.setText("Username is required.")
            return False
        self.wiz.admin = (self.user.text().strip(), self.email.text().strip(), p)
        return True


class InstallPage(QWizardPage):
    def __init__(self, wiz):
        super().__init__()
        self.wiz = wiz
        self.setTitle("Installing")
        lay = QVBoxLayout(self)
        self.label = QLabel("Preparing…")
        lay.addWidget(self.label)
        self.bar = QProgressBar()
        lay.addWidget(self.bar)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setMaximumBlockCount(5000)
        lay.addWidget(self.details, 1)
        self.done = False
        self.result = None

    def initializePage(self):
        self.done = False
        self.running = True
        self.wiz.set_busy(True)
        from ..steps.core import Installer, Options
        w = self.wiz
        admin = w.admin or ("", "", "")
        opts = Options(target=w.target, payload=w.payload, portable=w.portable, admin_username=admin[0], admin_email=admin[1],
                       admin_password=admin[2], web_port=w.ports["web_port"], nlp_port=w.ports["nlp_port"], desktop_shortcut=w.desktop,
                       create_shortcuts=w.menu, autostart=w.autostart, auto_backup=w.auto_backup, backup_keep=w.backup_keep,
                       **(w.db or {}))

        def job(worker):
            inst = Installer(opts, progress=lambda p, m: worker.progress.emit(p, m), log=lambda s: worker.log.emit(s))
            return inst.install()
        self._start(job)

    def _start(self, job):
        self.thread = QThread()
        self.worker = Worker(job)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        # Connect to methods of this widget (never to lambdas): PySide6 runs a lambda slot in the *emitting* (worker)
        # thread, and touching widgets from there crashes the wizard — the window just vanished mid-install.
        self.worker.progress.connect(self._on_progress)
        self.worker.log.connect(self._on_log)
        self.worker.finished.connect(self._finished)
        self.thread.start()

    @Slot(int, str)
    def _on_progress(self, pct: int, msg: str):
        self.bar.setValue(pct)
        self.label.setText(msg)

    @Slot(str)
    def _on_log(self, line: str):
        self.details.appendPlainText(line)

    @Slot(object, str)
    def _finished(self, res, err):
        self.thread.quit()
        self.thread.wait()
        self.running = False
        self.wiz.set_busy(False)
        if err:
            self.wiz.failed = True
            self.label.setText("<b style='color:#d03b3b'>Installation failed — changes were rolled back.</b> "
                               "Your previous version and data are unchanged. Fix the problem shown below and run the installer "
                               "again.")
            self.label.setWordWrap(True)
            self.details.appendPlainText("\nINSTALLATION FAILED:\n" + err)
            self.wiz.button(QWizard.CancelButton).setText("Close")
            QMessageBox.critical(self, "Installation failed", err[:1500])
        else:
            self.result = res
            self.done = True
            self.label.setText("Installation complete.")
            self.completeChanged.emit()
            QTimer.singleShot(800, self.wiz.next)      # go on to the summary by itself
            return
        self.completeChanged.emit()

    def isComplete(self):
        return self.done


class FinishPage(QWizardPage):
    def __init__(self, wiz):
        super().__init__()
        self.wiz = wiz
        self.setTitle("Work done")
        self.setSubTitle("The installation finished successfully. Here is everything that was done.")
        lay = QVBoxLayout(self)
        self.info = QTextBrowser()
        self.info.setOpenExternalLinks(True)
        lay.addWidget(self.info, 1)
        self.launch = QCheckBox("Launch the Control Board")
        self.launch.setChecked(True)
        self.open = QCheckBox("Open the application in the browser")
        self.open.setChecked(True)
        lay.addWidget(self.launch)
        lay.addWidget(self.open)

    def initializePage(self):
        from html import escape
        r = self.wiz.install_page.result or {}
        what = "upgraded from " + r["upgraded_from"] if r.get("upgraded_from") else "installed"
        steps = "".join(f"<li>✔ {escape(s)}</li>" for s in r.get("steps", []))
        url = r.get("web_url") or f"http://127.0.0.1:{self.wiz.ports['web_port']}/"
        self.info.setHtml(
            f"<h3>{APP_DISPLAY_NAME} {escape(str(r.get('version')))} was {escape(what)}.</h3><ul>{steps}</ul>"
            f"<p><b>Open the application:</b> <a href='{url}'>{url}</a><br>"
            f"<b>Start / stop it later:</b> “JMI Control Board” in the application menu"
            f"{' and on the desktop' if self.wiz.desktop else ''}<br>"
            f"<b>Program files:</b> {escape(str(r.get('root')))}<br><b>Your data:</b> {escape(str(r.get('data_dir')))}<br>"
            f"<b>Settings:</b> {escape(str(r.get('config_file')))}<br><b>Installation log:</b> {escape(str(r.get('log')))}</p>")
        self.setButtonText(QWizard.FinishButton, "Finish")

    def validatePage(self):
        import subprocess
        r = self.wiz.install_page.result or {}
        if self.launch.isChecked() and r.get("launcher"):
            launcher = r["launcher"]
            if sys.platform == "win32":
                subprocess.Popen(["cmd", "/c", launcher], creationflags=subprocess.CREATE_NO_WINDOW)  # noqa: S603
            else:
                subprocess.Popen([launcher], start_new_session=True)  # noqa: S603
        if self.open.isChecked():
            webbrowser.open(r.get("web_url") or f"http://127.0.0.1:{self.wiz.ports['web_port']}/")
        QMessageBox.information(self, "Goodbye", f"Thank you for installing {APP_DISPLAY_NAME}!\n\n"
                                "Everything is set up and ready to use. Goodbye!")
        return True


class InstallWizard(QWizard):
    def __init__(self, target: Path, payload: Path | None, portable: bool, location_fixed: bool = False):
        super().__init__()
        from ..steps.core import Installer, Options
        self.target, self.payload, self.portable, self.location_fixed = target, payload, portable, location_fixed
        self.failed = False
        self.state = Installer(Options(target=target, payload=target)).read_state()
        self.ports = {"web_port": 8740, "nlp_port": 8741}
        self.desktop, self.menu, self.admin = True, True, None
        self.autostart, self.auto_backup, self.backup_keep, self.db = None, None, 14, None
        self.setWindowTitle(f"{APP_DISPLAY_NAME} Setup")
        self.setWizardStyle(QWizard.ModernStyle)
        self.resize(760, 560)
        self.install_page = InstallPage(self)
        for p in (Welcome(self.state), LicensePage(), CheckPage(self), LocationPage(self), DatabasePage(self), AdminPage(self),
                  self.install_page,
                  FinishPage(self)):
            self.addPage(p)
        self.busy = False

    def set_busy(self, busy: bool):
        """While installing: no Back / Cancel / window close (interrupting would leave a half-installed system)."""
        self.busy = busy
        for b in (QWizard.BackButton, QWizard.CancelButton):
            self.button(b).setEnabled(not busy)

    def reject(self):
        if self.busy:
            QMessageBox.information(self, "Installation in progress",
                                    "Please wait until the installation has finished. Interrupting it now could leave the "
                                    "application half-installed.")
            return
        if self.failed:
            QMessageBox.information(self, "Goodbye", "The installation was rolled back; your data and any previous version "
                                    "are unchanged. Run the installer again when the problem is fixed "
                                    "(details are in the installation log). Goodbye!")
        super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)


class UninstallWizard(QWizard):
    def __init__(self, target: Path, delete_data: bool):
        super().__init__()
        self.setWindowTitle("Uninstall AI Job Market Intelligence")
        page = QWizardPage()
        page.setTitle("Uninstall")
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel(f"Remove the application from {target}?"))
        self.keep = QRadioButton("Keep my data and backups (recommended)")
        self.delete = QRadioButton("Delete everything, including the database and backups")
        (self.delete if delete_data else self.keep).setChecked(True)
        lay.addWidget(self.keep)
        lay.addWidget(self.delete)
        self.confirm = QLineEdit(placeholderText="type DELETE to confirm deleting all data")
        lay.addWidget(self.confirm)
        self.addPage(page)
        self.target = target

    def accept(self):
        from ..steps.core import uninstall
        if self.delete.isChecked() and self.confirm.text().strip() != "DELETE":
            QMessageBox.warning(self, "Uninstall", "Type DELETE to confirm removal of all data.")
            return
        res = uninstall(self.target, self.delete.isChecked())
        QMessageBox.information(self, "Uninstall", "The application was removed." +
                                ("" if self.delete.isChecked() else f"\nYour data was kept in {res['data_dir']}."))
        super().accept()


def run_gui(target: Path, payload: Path | None, portable: bool, uninstall: bool = False, delete_data: bool = False,
            location_fixed: bool = False) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    w = UninstallWizard(target, delete_data) if uninstall else InstallWizard(target, payload, portable, location_fixed)
    w.show()
    return app.exec()
