"""System compatibility checks (run before installing)."""
from __future__ import annotations

import os
import platform
import shutil
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

MIN_DISK_GB = 2.5
MIN_RAM_GB = 2.0


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fatal: bool = True


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0


def pick_free_port(preferred: int, avoid: set[int] = frozenset()) -> int:
    for p in [preferred] + list(range(preferred + 10, preferred + 400, 10)):
        if p not in avoid and port_free(p):
            return p
    raise RuntimeError("no free TCP port found")


def os_check() -> Check:
    system = platform.system()
    if system == "Windows":
        ver = sys.getwindowsversion() if hasattr(sys, "getwindowsversion") else None
        ok = ver is not None and ver.major >= 10
        return Check("Operating system", ok, f"Windows {platform.release()} ({platform.version()})" +
                     ("" if ok else " — Windows 10 or 11 is required"))
    if system == "Linux":
        libc, ver = platform.libc_ver()
        ok = libc != "glibc" or tuple(int(x) for x in (ver or "2.31").split(".")[:2]) >= (2, 28)
        try:
            pretty = next((line.split("=", 1)[1].strip().strip('"') for line in Path("/etc/os-release").read_text().splitlines()
                           if line.startswith("PRETTY_NAME=")), "Linux")
        except OSError:
            pretty = "Linux"
        return Check("Operating system", ok, f"{pretty} ({libc} {ver})" + ("" if ok else " — glibc ≥ 2.28 required"))
    return Check("Operating system", False, f"{system} is not supported (Windows 10/11 or Linux)")


def arch_check() -> Check:
    m = platform.machine().lower()
    ok = m in ("x86_64", "amd64")
    return Check("Architecture", ok, m + ("" if ok else " — 64-bit x86 is required"))


def disk_check(target: Path) -> Check:
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 1e9
    return Check("Disk space", free >= MIN_DISK_GB, f"{free:.1f} GB free at {probe} (need {MIN_DISK_GB} GB)")


def ram_check() -> Check:
    try:
        import psutil
        total = psutil.virtual_memory().total / 1e9
    except Exception:  # noqa: BLE001 - psutil may be absent in the frozen installer; non-fatal
        return Check("Memory", True, "unknown", fatal=False)
    return Check("Memory", total >= MIN_RAM_GB, f"{total:.1f} GB RAM (need {MIN_RAM_GB} GB)", fatal=False)


# system libraries the Qt GUI (wizard + Control Board) loads on Linux; PySide6 wheels do not bundle them
# soname -> (apt, dnf, zypper, pacman) package
QT_SYSTEM_LIBS = {
    "libGL.so.1": ("libgl1", "libglvnd-glx", "libGL1", "libglvnd"),
    "libEGL.so.1": ("libegl1", "libglvnd-egl", "libEGL1", "libglvnd"),
    "libfontconfig.so.1": ("libfontconfig1", "fontconfig", "libfontconfig1", "fontconfig"),
    "libdbus-1.so.3": ("libdbus-1-3", "dbus-libs", "libdbus-1-3", "dbus"),
    "libxkbcommon.so.0": ("libxkbcommon0", "libxkbcommon", "libxkbcommon0", "libxkbcommon"),
    "libxkbcommon-x11.so.0": ("libxkbcommon-x11-0", "libxkbcommon-x11", "libxkbcommon-x11-0", "libxkbcommon-x11"),
    "libxcb-cursor.so.0": ("libxcb-cursor0", "xcb-util-cursor", "libxcb-cursor0", "xcb-util-cursor"),
    "libxcb-icccm.so.4": ("libxcb-icccm4", "xcb-util-wm", "libxcb-icccm4", "xcb-util-wm"),
    "libxcb-image.so.0": ("libxcb-image0", "xcb-util-image", "libxcb-image0", "xcb-util-image"),
    "libxcb-keysyms.so.1": ("libxcb-keysyms1", "xcb-util-keysyms", "libxcb-keysyms1", "xcb-util-keysyms"),
    "libxcb-render-util.so.0": ("libxcb-render-util0", "xcb-util-renderutil", "libxcb-render-util0", "xcb-util-renderutil"),
    "libX11-xcb.so.1": ("libx11-xcb1", "libX11-xcb", "libX11-xcb1", "libx11"),
}
PKG_TOOLS = (("apt-get", "sudo apt-get install -y"), ("dnf", "sudo dnf install -y"), ("zypper", "sudo zypper install -y"),
             ("pacman", "sudo pacman -S --needed"))


def missing_qt_libs() -> list[str]:
    import ctypes
    out = []
    for so in QT_SYSTEM_LIBS:
        try:
            ctypes.CDLL(so)
        except OSError:
            out.append(so)
    return out


def qt_libs_check() -> Check:
    """Linux: the Control Board is a Qt desktop app; without these libraries it cannot open its window."""
    missing = missing_qt_libs()
    if not missing:
        return Check("Desktop libraries", True, "all libraries needed by the Control Board window are present", fatal=False)
    idx, cmd = next(((i, c) for i, (tool, c) in enumerate(PKG_TOOLS) if shutil.which(tool)), (0, PKG_TOOLS[0][1]))
    pkgs = sorted({QT_SYSTEM_LIBS[m][idx] for m in missing})
    return Check("Desktop libraries", False, f"missing {', '.join(missing)} — the Control Board window will not open until "
                 f"you run: {cmd} {' '.join(pkgs)}", fatal=False)


def user_check(portable: bool) -> Check:
    """Linux: a per-user install done as root would land in /root and be unusable by the real user."""
    if os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return Check("User account", True, "normal user account", fatal=False)
    if portable or os.environ.get("JMI_ALLOW_ROOT") == "1":
        return Check("User account", True, "running as root (allowed for this portable install)", fatal=False)
    return Check("User account", False, "do not run the installer with sudo/as root: it installs for the current user. "
                 "Run it as your normal user (set JMI_ALLOW_ROOT=1 to override).")


def long_path_check(target: Path) -> Check:
    """Windows: Python packages have deep paths; with long paths disabled the install root must stay short."""
    enabled = False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            enabled = winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except OSError:
        pass
    n = len(str(target))
    if enabled or n <= 90:
        return Check("Path length", True, f"{n} characters" + (" (long paths enabled)" if enabled else ""), fatal=False)
    return Check("Path length", n <= 120, f"installation folder path is {n} characters and Windows long paths are disabled — "
                 "choose a shorter folder (e.g. C:\\JMI)", fatal=n > 120)


def run_all(target: Path, ports=(8740, 8741), portable: bool = False) -> tuple[list[Check], dict]:
    checks = [os_check(), arch_check(), disk_check(target), ram_check(), user_check(portable)]
    if sys.platform == "win32":
        checks.append(long_path_check(target))
    elif sys.platform.startswith("linux"):
        checks.append(qt_libs_check())
    web = pick_free_port(ports[0])
    nlp = pick_free_port(ports[1], {web})
    note = []
    if web != ports[0]:
        note.append(f"port {ports[0]} in use → using {web}")
    if nlp != ports[1]:
        note.append(f"port {ports[1]} in use → using {nlp}")
    checks.append(Check("Network ports", True, "; ".join(note) or f"{web}, {nlp} available", fatal=False))
    return checks, {"web_port": web, "nlp_port": nlp}
