# Moving to a new computer (Linux or Windows)

There are two different things you may want to move. Do the one that applies (or both).

| You want to… | Section |
|---|---|
| keep **developing / building** the three projects on the new machine | [A. Move the source workspace](#a-move-the-source-workspace-developers) |
| **use** the application on the new machine with your existing data | [B. Move an installation and its data](#b-move-an-installation-and-its-data-users) |

Linux ⇄ Windows works in every direction: the SQLite database, keys, uploads and reports are all portable.

---

## A. Move the source workspace (developers)

Copy **only the source**. Never copy `.venv/`, `build/out/`, `node_modules/`, `*.egg-info/` or `__pycache__/`:
they contain absolute paths and OS-specific binaries and will not work on the new machine.

### 1. On the old computer: pack the source
```bash
cd ~/pysites
tar --exclude='.venv' --exclude='node_modules' --exclude='build/out' --exclude='*.egg-info' \
    --exclude='__pycache__' --exclude='frontend/dist' -czf jmi-workspace.tar.gz \
    jobmarketintel jmi_desktop_control jmi_installer
```
(Better: put each project in git and `git clone` on the new machine.)

### 2. On the new computer: prerequisites
| | Linux (Debian/Ubuntu shown) | Windows 10/11 x64 |
|---|---|---|
| uv (Python manager) | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | `powershell -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| Python 3.12 | `uv python install 3.12` | `uv python install 3.12` |
| Node.js 22 (frontend build) | from nodejs.org or `nvm install 22` | installer from nodejs.org |
| Git | `sudo apt install git` | git-scm.com |
| Qt libraries (Control Board / wizard window) | `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1 libgl1 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libx11-xcb1` | built in |
| Packaging only | `sudo apt install dpkg-dev` + docker or podman (for `--portable-glibc`) | Inno Setup 6 (`choco install innosetup`) and the VC++ 2015-2022 x64 redistributable |

### 3. Recreate the three environments (each project has its own)
```bash
mkdir -p ~/pysites && cd ~/pysites && tar xzf jmi-workspace.tar.gz      # or git clone …

cd jobmarketintel      && uv venv --python 3.12 && uv pip install -e ".[dev]" && uv run python -m spacy download en_core_web_sm
(cd frontend && npm ci && npm run build)
cd ../jmi_desktop_control && uv venv --python 3.12 && uv pip install -e ".[dev]"
cd ../jmi_installer       && uv venv --python 3.12 && uv pip install -e ".[dev]"
```
On Windows use the same commands in PowerShell (`cd ..\jmi_desktop_control`, etc.).

### 4. Check everything works
```bash
cd ~/pysites/jobmarketintel      && uv run pytest -q
cd ~/pysites/jmi_desktop_control && QT_QPA_PLATFORM=offscreen uv run pytest -q
cd ~/pysites/jmi_installer       && uv run pytest -q
```

### 5. Build installers on the new machine
```bash
# Linux: payload + frozen wizard + AppImage + .deb (portable-glibc = runs on Ubuntu 20.04+/Debian 10+/RHEL 8+/Fedora…)
cd ~/pysites/jmi_installer && source .venv/bin/activate
rm -rf build/out/linux && build/build_linux.sh --portable-glibc
uv run pytest -q --run-installer           # real offline install / upgrade / rollback / transfer / uninstall
```
```powershell
# Windows (must be built ON Windows): payload + frozen wizard + Inno Setup .exe
cd $HOME\pysites\jmi_installer; .venv\Scripts\Activate.ps1
powershell -ExecutionPolicy Bypass -File build\build_windows.ps1
pytest -q --run-installer
```
Outputs: `build/out/linux/*.AppImage`, `*.deb` · `build\out\windows\JobMarketIntel-Setup-<version>.exe`.

---

## B. Move an installation and its data (users)

### 1. Old computer: export
Open a terminal and run the installer that is recorded for your installation (the Control Board uses the same one):

| OS | Command |
|---|---|
| Linux | `~/.local/share/jobmarketintel/control/venv/bin/python -m jmi_installer --export-data ~/jmi-transfer.zip` |
| Windows | `%LOCALAPPDATA%\JobMarketIntel\control\venv\Scripts\python.exe -m jmi_installer --export-data %USERPROFILE%\jmi-transfer.zip` |
| Portable install | add `--portable <the folder>` |

Add `--include-backups` to also take the backup history. The archive contains:
the database (consistent snapshot, safe while running), uploads, reports, trained models, **`secret.key`**
(without it saved passwords/API keys cannot be decrypted), `django.key`, and your settings.
Machine-specific settings (paths, interpreter) are not copied.

> Keep `jmi-transfer.zip` private: it contains the encryption key for your stored credentials.

### 2. New computer: install, then import
1. Run the installer for that OS (`JobMarketIntel-Setup-<version>.exe` on Windows; the `.AppImage` or `.deb` on Linux —
   **as your normal user, not with sudo**). Complete the wizard.
2. Import:

| OS | Command |
|---|---|
| Linux | `~/.local/share/jobmarketintel/control/venv/bin/python -m jmi_installer --import-data ~/jmi-transfer.zip` |
| Windows | `%LOCALAPPDATA%\JobMarketIntel\control\venv\Scripts\python.exe -m jmi_installer --import-data %USERPROFILE%\jmi-transfer.zip` |

The import stops the services, saves the new machine's current database as a `pre-import` backup, restores your data
and keys, and runs the database migrations. A transfer from an **older** application version is therefore upgraded
automatically. Ports stay as chosen on the new machine.

3. Start the **JMI Control Board** and log in with your old accounts.

### Portable installs
A portable installation (everything in one folder) can simply be copied **to the same OS**. Re-run the installer on the
copied folder once (`jmi-setup --portable <folder>`) so the launchers and Python environments point to the new location.
Between Linux and Windows use export/import as above (the Python runtime inside the folder is OS-specific).

### PostgreSQL installations
`--export-data` handles SQLite. With PostgreSQL, move the database with `pg_dump -Fc` / `pg_restore`, and copy the config
folder (`config.toml`, **`secret.key`**, `django.key`) to the new machine's config folder before starting the services.
