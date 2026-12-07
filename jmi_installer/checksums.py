"""Verify a downloaded installer / update package before running it (kept in sync with jmi_control/package_verify.py).

A package is *verified* when
  * a ``<file>.sha256`` sidecar or a ``SHA256SUMS`` file next to it lists the same SHA-256 (the build writes both), or
  * on Windows, the .exe carries a valid Authenticode signature.
A checksum that does not match is always an error.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def expected_sha256(path: Path) -> str | None:
    path = Path(path)
    side = path.with_name(path.name + ".sha256")
    sums = path.with_name("SHA256SUMS")
    for f in (side, sums):
        try:
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].lstrip("*") == path.name:
                    return parts[0].lower()
                if f is side and len(parts) == 1 and len(parts[0]) == 64:
                    return parts[0].lower()
        except OSError:
            continue
    return None


def authenticode_status(path: Path) -> str | None:
    if sys.platform != "win32" or Path(path).suffix.lower() != ".exe":
        return None
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            f"(Get-AuthenticodeSignature -LiteralPath '{str(path).replace(chr(39), chr(39) * 2)}').Status"],
                           capture_output=True, text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def verify_package(path: Path) -> tuple[str, str]:
    """('ok' | 'mismatch' | 'unverified', human readable message)."""
    path = Path(path)
    want = expected_sha256(path)
    if want:
        got = sha256(path)
        if got != want:
            return "mismatch", (f"{path.name} is damaged or was modified: its SHA-256 is {got[:16]}…, the published "
                                f"checksum is {want[:16]}…. Download it again.")
        return "ok", f"checksum verified ({want[:16]}…)"
    sig = authenticode_status(path)
    if sig == "Valid":
        return "ok", "valid digital signature"
    if sig and sig not in ("NotSigned", "UnknownError"):
        return "mismatch", f"{path.name} has an invalid digital signature ({sig})"
    return "unverified", (f"{path.name} cannot be verified: no {path.name}.sha256 / SHA256SUMS file next to it"
                          + (" and no digital signature" if sig else "") + ".")
