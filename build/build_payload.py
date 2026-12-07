"""Build the offline installation payload for one target platform from three independent projects:
the Django project (jobmarketintel), the Control Board (jmi_desktop_control) and this installer.

    python build/build_payload.py --platform linux   [--project ../jobmarketintel] [--control ../jmi_desktop_control]
                                  --runtime-dir ~/.local/share/uv/python/cpython-3.12.x-linux-x86_64-gnu
    python build/build_payload.py --platform windows --runtime-url https://…-x86_64-pc-windows-msvc-install_only.tar.gz

Output: build/out/<platform>/payload/  (manifest.json, runtime/, wheelhouse/, frontend/)
Network is needed at BUILD time only (to download wheels); installing from the payload is fully offline.
Wheels for another OS are fetched with pip's --platform targeting, so the Windows payload can be prepared on Linux;
the Windows *installer executable* itself must still be frozen on Windows (PyInstaller does not cross-compile).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]           # jmi_installer project
WORKSPACE = HERE.parent


def project_version(pyproject: Path) -> str:
    import tomllib
    return tomllib.loads(pyproject.read_text())["project"]["version"]

PY_VERSION = "3.12"
# Microsoft C++ runtime (redistributable app-local per the VC++ licence); compiled wheels link against these
VC_DLLS = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll", "vcruntime140.dll",
           "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll")
SPACY_MODEL = ("en_core_web_sm", "3.8.0")
PLATFORMS = {
    "linux": {"uv": "x86_64-unknown-linux-gnu", "pip": ["manylinux_2_28_x86_64", "manylinux_2_17_x86_64", "manylinux2014_x86_64",
                                                         "manylinux_2_5_x86_64", "manylinux1_x86_64", "linux_x86_64"]},
    "windows": {"uv": "x86_64-pc-windows-msvc", "pip": ["win_amd64"]},
}


def sh(cmd, cwd=None):
    print("$", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, cwd=cwd)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lock(platform: str, project: Path, control: Path) -> Path:
    """One lock for everything that goes into the wheelhouse (project + control board + installer)."""
    out = HERE / "build" / "out" / f"{platform}.lock"
    out.parent.mkdir(parents=True, exist_ok=True)
    sh(["uv", "pip", "compile", project / "pyproject.toml", control / "pyproject.toml", HERE / "pyproject.toml",
        "--extra", "postgres", "--python-version", PY_VERSION, "--python-platform", PLATFORMS[platform]["uv"],
        "-o", out, "--quiet", "--no-header"])
    return out


def build_frontend(project: Path, skip: bool) -> Path:
    fe = project / "frontend"
    if not skip:
        npm = shutil.which("npm") or "npm"
        sh([npm, "ci", "--no-audit", "--no-fund"], cwd=fe)
        sh([npm, "run", "build"], cwd=fe)
    dist = fe / "dist"
    if not (dist / "index.html").exists():
        raise SystemExit("frontend/dist is missing — build the frontend first")
    return dist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", choices=list(PLATFORMS), required=True)
    ap.add_argument("--runtime-dir", help="extracted python-build-standalone install_only directory (e.g. a uv-managed Python)")
    ap.add_argument("--runtime-url", help="python-build-standalone install_only .tar.gz URL")
    ap.add_argument("--skip-frontend-build", action="store_true")
    ap.add_argument("--project", default=str(WORKSPACE / "jobmarketintel"), help="Django project source")
    ap.add_argument("--control", default=str(WORKSPACE / "jmi_desktop_control"), help="Control Board source")
    ap.add_argument("--out", default=str(HERE / "build" / "out"))
    ap.add_argument("--archive", action="store_true", help="also create payload .tar.gz")
    ap.add_argument("--vc-runtime-dir", help="windows: folder with the Microsoft C++ runtime DLLs to ship app-local "
                    "(e.g. C:\\Windows\\System32 of the build machine) — lets spaCy/NumPy load on a clean Windows")
    a = ap.parse_args()

    project, control = Path(a.project).resolve(), Path(a.control).resolve()
    __version__ = project_version(project / "pyproject.toml")
    control_version = project_version(control / "pyproject.toml")
    installer_version = project_version(HERE / "pyproject.toml")
    out = Path(a.out) / a.platform / "payload"
    shutil.rmtree(out, ignore_errors=True)
    wh = out / "wheelhouse"
    for d in (wh, out / "runtime", out / "frontend"):
        d.mkdir(parents=True)

    # 1. web UI
    dist = build_frontend(project, a.skip_frontend_build)
    with zipfile.ZipFile(out / "frontend" / "dist.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for f in dist.rglob("*"):
            if f.is_file():
                zf.write(f, f.relative_to(dist))

    # 2. wheels of the three independent projects
    for src in (project, control, HERE):
        sh([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-w", wh, src])

    # 3. dependencies (binary wheels for the target platform)
    lockfile = lock(a.platform, project, control)
    plat_args = [x for p in PLATFORMS[a.platform]["pip"] for x in ("--platform", p)]
    sh([sys.executable, "-m", "pip", "download", "-d", wh, "-r", lockfile, "--only-binary=:all:", "--implementation", "cp",
        "--python-version", PY_VERSION, *plat_args, "--no-deps"])
    name, ver = SPACY_MODEL
    model_url = f"https://github.com/explosion/spacy-models/releases/download/{name}-{ver}/{name}-{ver}-py3-none-any.whl"
    model_whl = wh / f"{name}-{ver}-py3-none-any.whl"
    print("downloading", model_url)
    urllib.request.urlretrieve(model_url, model_whl)  # noqa: S310 - fixed https URL at build time

    # 4. Python runtime
    rt = out / "runtime" / f"cpython-{PY_VERSION}-{a.platform}.tar.gz"
    if a.runtime_dir:
        src = Path(a.runtime_dir).expanduser()
        with tarfile.open(rt, "w:gz") as tf:
            tf.add(src, arcname="python")
        py_full = next(p.name for p in (src / "lib").glob("python3.*")) if (src / "lib").exists() else PY_VERSION
    elif a.runtime_url:
        print("downloading", a.runtime_url)
        urllib.request.urlretrieve(a.runtime_url, rt)  # noqa: S310
    else:
        raise SystemExit("--runtime-dir or --runtime-url is required")

    vc_files = []
    if a.platform == "windows" and a.vc_runtime_dir:
        vcd = out / "runtime" / "vcruntime"
        vcd.mkdir(parents=True, exist_ok=True)
        for dll in VC_DLLS:
            src = Path(a.vc_runtime_dir) / dll
            if src.exists():
                shutil.copy2(src, vcd / dll)
                vc_files.append(f"runtime/vcruntime/{dll}")
        missing = sorted(set(VC_DLLS) - {Path(f).name for f in vc_files})
        if "msvcp140.dll" in missing or "vcruntime140.dll" in missing:
            raise SystemExit(f"--vc-runtime-dir {a.vc_runtime_dir} lacks {missing}: install the VC++ 2015-2022 x64 "
                             "redistributable on the build machine")
    elif a.platform == "windows":
        print("WARNING: no --vc-runtime-dir: the installed app needs the Visual C++ 2015-2022 redistributable on the "
              "target PC", file=sys.stderr)

    # 5. third-party licence notice, read from the bundled wheels' metadata
    import email
    lines = ["Third-party components bundled with AI Job Market Intelligence", "=" * 64, "",
             f"CPython {PY_VERSION} (python-build-standalone) — PSF License", "React, Vite, Tailwind CSS, Plotly.js, lucide — MIT", ""]
    for w in sorted(wh.glob("*.whl")):
        with zipfile.ZipFile(w) as zf:
            meta_name = next((n for n in zf.namelist() if n.endswith(".dist-info/METADATA")), None)
            if not meta_name:
                continue
            m = email.message_from_bytes(zf.read(meta_name))
        lic = m.get("License-Expression") or (m.get("License") or "").splitlines()[0:1] or [""]
        lic = lic if isinstance(lic, str) else lic[0]
        if not lic:
            lic = next((c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License")), "see package")
        lines.append(f"{m['Name']} {m['Version']} — {lic[:80]}")
    (out / "THIRD_PARTY_LICENSES.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 6. manifest
    files = {str(p.relative_to(out)).replace("\\", "/"): sha256(p) for p in out.rglob("*") if p.is_file()}
    manifest = {"name": "JobMarketIntel", "version": __version__, "control_version": control_version,
                "installer_version": installer_version, "platform": a.platform, "python_version": PY_VERSION,
                "runtime": str(rt.relative_to(out)).replace("\\", "/"), "frontend": "frontend/dist.zip",
                "project_requirements": [f"jobmarketintel[postgres]=={__version__}", f"{name}=={ver}"],
                "control_requirements": [f"jmi-control=={control_version}", f"jmi-installer=={installer_version}"],
                "vc_runtime": vc_files,
                "files": files}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6
    print(f"payload ready: {out} ({len(files)} files, {size:.0f} MB)")
    if a.archive:
        arc = out.parent / f"jmi-payload-{__version__}-{a.platform}.tar.gz"
        with tarfile.open(arc, "w:gz") as tf:
            tf.add(out, arcname="payload")
        print("archive:", arc)


if __name__ == "__main__":
    main()
