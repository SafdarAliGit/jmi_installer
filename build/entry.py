"""Entry script for the frozen installer (PyInstaller needs a top-level script)."""
import sys

from jmi_installer.wizard.main import main

if __name__ == "__main__":
    sys.exit(main())
