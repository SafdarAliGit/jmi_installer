# PyInstaller spec for the JMI installer wizard (onedir). Build on the target OS:
#   pyinstaller build/jmi_installer.spec --distpath build/out/<platform>/dist
# The payload directory is placed next to the frozen executable by the packaging scripts.
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent   # jmi_installer project
block_cipher = None

a = Analysis(
    [str(ROOT / "build" / "entry.py")],
    pathex=[str(ROOT)],
    datas=[],
    hiddenimports=["jmi_installer.wizard.gui", "jmi_installer.steps.core", "jmi_installer.steps.syscheck",
                   "jmi_installer.steps.shortcuts", "jmi_installer.contract", "jmi_installer.dbtools",
                   "jmi_installer.steps.integration", "jmi_installer.steps.diagnostics", "jmi_installer.steps.transfer",
                   "jmi_installer.checksums",
                   "platformdirs", "tomli_w", "psutil"],
    excludes=["django", "spacy", "sklearn", "pandas", "numpy", "scipy", "torch", "matplotlib", "PySide6.QtWebEngineCore",
              "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtPdf", "cryptography"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="jmi-setup", console=False, upx=False,
          icon=str(ROOT / "build" / "jmi.ico") if sys.platform == "win32" and (ROOT / "build" / "jmi.ico").exists() else None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="jmi-setup")
