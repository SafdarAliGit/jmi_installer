# JMI Installer

> **Double-click launchers**: `Setup`, `Run Installer` (wizard; builds the payload first if missing), `Build Installer` (Linux → AppImage + .deb in `build/out/linux`; Windows → setup .exe in `build\out\windows`). Linux: the `.desktop` files · Windows: the `.bat` files. Scripts in `launchers/`.

Independent installer, upgrader and uninstaller for the **AI Job Market Intelligence** Django project and the
**JMI Control Board**. It does not import either project: it installs their wheels from an offline payload and talks to
them through the runtime contract (`jobmarketintel/documentation/runtime-contract.md`).

What an installation does (GUI wizard or `--headless`): system check (OS, arch, disk, RAM, free ports) → bundled Python
3.12 → project venv (`venvs/<version>`) → Control Board venv (`control/venv`) → web UI → `config.toml` → database
(backup + migration on a copy for upgrades) → reference data → administrator → launchers/shortcuts → start + health check.
Failures roll back to the previous version and data.

## Workspace
```
pysites/
  jobmarketintel/        Django project            (its own .venv)
  jmi_desktop_control/   Control Board             (its own .venv)
  jmi_installer/         this project              (its own .venv)
```

## Use
```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"
python build/build_payload.py --platform linux --runtime-dir ~/.local/share/uv/python/cpython-3.12.*-linux-x86_64-gnu
python -m jmi_installer                                   # GUI wizard
JMI_ADMIN_PASSWORD=… python -m jmi_installer --headless --admin-user admin [--portable DIR]
python -m jmi_installer --upgrade --payload newer-payload.tar.gz
python -m jmi_installer --rollback --headless
python -m jmi_installer --uninstall [--delete-data]
python -m jmi_installer --export-data jmi-transfer.zip    # old computer: DB + files + keys + settings
python -m jmi_installer --import-data jmi-transfer.zip    # new computer, after installing
```
Moving the workspace or an installation to a new Linux/Windows computer: see [MOVING.md](MOVING.md).

### Options at install time (wizard pages or flags; on upgrades the previous choice is kept)
| | Flags | Default |
|---|---|---|
| Database | `--db sqlite` · `--db postgresql --pg-host H --pg-port 5432 --pg-name jmi --pg-user jmi` (password: `JMI_PG_PASSWORD`; login, CREATE rights and PostgreSQL ≥ 13 are checked before anything changes) | SQLite |
| Daily backup | `--auto-backup/--no-auto-backup --backup-keep 14` — systemd user timer (else crontab) / Windows Task Scheduler, runs `jmi-setup --backup`; manual and pre-upgrade backups are never pruned. PostgreSQL needs `pg_dump`. | on |
| Start at login | `--autostart/--no-autostart` — XDG autostart / Startup folder, starts the Control Board with `--start-all` | off |

Maintenance: `--backup [--keep N]` · `--diagnostics FILE.zip` (logs, system check, versions, redacted config — no data, no keys;
written automatically when an installation fails; also "Collect diagnostics…" on the Control Board's Logs page).

### Releases
* **Signing (Windows):** `build\build_windows.ps1 -SignPfx cert.pfx` (`$env:SIGN_PASSWORD`) or `-SignThumbprint <sha1>`
  signs the wizard, setup.exe and its uninstaller; CI uses the `SIGN_PFX_BASE64` / `SIGN_PASSWORD` secrets.
  **Linux:** `GPG_SIGN_KEY=<id> build/build_linux.sh` adds detached `.asc` signatures.
* **Checksums:** every build writes `<package>.sha256` and `SHA256SUMS`. Publish them next to the packages: the Control
  Board refuses an update whose checksum does not match and asks before running one it cannot verify (signed Windows
  .exe files are accepted on their signature).
* **Silent Windows install:** `JobMarketIntel-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /JMIARGS="--headless --admin-user admin"`
  (`JMI_ADMIN_PASSWORD` in the environment); `unins000.exe /VERYSILENT` uninstalls and keeps the data. The bundled package
  in `setup\payload` is deleted after a successful install.
* **Clean-machine tests (CI):** the real AppImage is installed headless on fresh Ubuntu 20.04/22.04/24.04, Debian 11/12,
  Fedora 41, Rocky 8 and openSUSE Leap containers (plus `apt install` of the .deb); the real setup.exe is installed and
  uninstalled silently on Windows Server 2022/2025. A truly clean Windows 10/11 (no VC++ runtime, no Python) is best
  checked once per release in Windows Sandbox or a fresh VM.
* PostgreSQL integration test: `JMI_TEST_PG_BIN=<dir with initdb/pg_ctl/pg_dump> pytest --run-installer`
  (e.g. from `pip install pgserver`).
Packaging: `build/build_linux.sh --portable-glibc` (frozen wizard built in a manylinux_2_28 container so it runs on any
glibc ≥ 2.28 distro, AppImage, .deb with its Qt library dependencies) · `build\build_windows.ps1` on Windows (Inno Setup .exe).
CI for the three-project workspace: `ci/build.yml`.

## Tests
`pytest` (unit) · `pytest --run-installer` (real offline install, upgrade, failed-upgrade rollback, rollback, uninstall).
# jmi_installer
