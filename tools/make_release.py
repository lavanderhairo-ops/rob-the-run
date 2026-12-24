"""Assemble the public Rob The Run release: app + scripts + minimal Python + Blender add-on. No game content.

usage: python make_release.py <version>
Build the app first: dotnet publish app -c Release -o app/bin/publish
Output: dist/RobTheRun-<version>/ and its .zip
"""
import importlib.metadata as md
import re
import shutil
import sys
import zipfile
from pathlib import Path

VERSION = sys.argv[1]
REPO = Path(__file__).resolve().parent.parent
PORTER = REPO / "porter"
PYTHON = Path(sys.base_prefix)
OUT = REPO / "dist" / f"RobTheRun-{VERSION}"
SCRIPTS = ["desktop_backend.py", "dump.py", "charbuild.py", "anim.py", "equipment_fit.py", "map_tool.py", "sky_tool.py", "look_tool.py",
           "paths.py", "layouts.json", "setup_data.py", "parts_scan.py", "build_wearable_icons.py", "build_clip_icons.py"]
APP = ["Rob The Run.exe", "Rob The Run.dll", "Rob The Run.deps.json", "Rob The Run.runtimeconfig.json"]
# UnityPy and what it needs to read meshes and textures. fmod (audio) is left out: its licence forbids
# redistribution and the porter never reads sound.
PACKAGES = ["UnityPy", "TypeTreeGeneratorAPI", "numpy", "Pillow", "tpk-ar", "typing-extensions", "attrs", "fsspec", "astc-encoder-py",
            "archspec", "etcpak", "texture2ddecoder", "brotli", "lz4"]
PY_SKIP = {"Lib/site-packages", "Scripts", "include", "libs", "tcl", "Lib/tkinter", "Lib/idlelib", "Lib/test",
           "Lib/turtledemo", "Doc", "Tools", "share"}
# Anything that came out of the game must never ship.
FORBIDDEN = (".bundle", "index.json", "parts.json", "clips.json", "cabmap.json", "wearable-icons.zip", "clip-icons.zip", "held-icons.zip", "tattoo_body.png", "tattoo_head.png", ".rrp", ".npz")


def copy_python(target):
    for item in PYTHON.rglob("*"):
        rel = item.relative_to(PYTHON).as_posix()
        if any(rel == s or rel.startswith(s + "/") for s in PY_SKIP) or "__pycache__" in rel:
            continue
        if item.is_file():
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)
    site = target / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    (site / "fmod_toolkit").mkdir()
    (site / "fmod_toolkit" / "__init__.py").write_text(FMOD_STUB, encoding="utf-8")
    for name in PACKAGES:
        dist = md.distribution(name)
        for f in dist.files or []:
            rel = str(f).replace("\\", "/")
            if rel.startswith("..") or "__pycache__" in rel or rel.endswith(".pyc"):
                continue
            src = Path(dist.locate_file(f))
            if src.is_file():
                dest = site / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)


FMOD_STUB = """# Placeholder: UnityPy imports fmod_toolkit for audio export. The real package carries FMOD's own
# libraries, which may not be redistributed, and Rob The Run never reads game audio.
def raw_to_wav(*args, **kwargs):
    raise RuntimeError("Audio export is not included in Rob The Run.")
"""


def notices():
    lines = ["Rob The Run includes these open-source components. Their full licence texts are in",
             "python\\LICENSE.txt (Python) and in each python\\Lib\\site-packages\\<name>.dist-info folder.", "",
             f"Python {sys.version.split()[0]} - Python Software Foundation License", ""]
    for name in PACKAGES:
        meta = md.metadata(name)
        licence = meta.get("License-Expression") or (meta.get("License") or "").split("\n")[0][:40]
        if not licence:
            licence = "; ".join(c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License"))
        lines.append(f"{meta['Name']} {meta['Version']} - {licence or 'see its dist-info folder'} - {meta.get('Home-page') or ''}".rstrip(" -"))
    lines += ["", "Rob The Run does not include any Rob Run game files, models, textures or other game content."]
    return "\n".join(lines) + "\n"


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for name in APP:
        shutil.copy2(REPO / "app" / "bin" / "publish" / name, OUT / name)
    (OUT / "porter").mkdir()
    for name in SCRIPTS:
        shutil.copy2(PORTER / name, OUT / "porter" / name)
    (OUT / "blender-addon").mkdir()
    shutil.make_archive(str(OUT / "blender-addon" / "robrun_porter_addon"), "zip", REPO / "blender-addon", "robrun_porter")
    shutil.copy2(REPO / "tools" / "README.txt", OUT / "README.txt")
    (OUT / "THIRD-PARTY-NOTICES.txt").write_text(notices(), encoding="utf-8")
    copy_python(OUT / "python")
    used = {m for p in (OUT / "porter").glob("*.py") for m in re.findall(r"^\s*(?:import|from) (\w+)", p.read_text(encoding="utf-8"), re.M)}
    missing = [m for m in sorted(used) if (PORTER / f"{m}.py").exists() and f"{m}.py" not in SCRIPTS]
    if missing:
        raise SystemExit(f"Scripts the app needs are not in SCRIPTS: {missing}")
    bad = [p for p in OUT.rglob("*") if p.is_file() and p.name.endswith(FORBIDDEN) and "site-packages" not in p.parts]
    if bad:
        raise SystemExit(f"Game-derived files found in the release: {bad[:5]}")
    archive = OUT.parent / (OUT.name + ".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(OUT.rglob("*")):
            if p.is_file():
                z.write(p, Path(OUT.name) / p.relative_to(OUT))
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"{OUT}  {size / 2**20:.0f} MB unpacked, zip {archive.stat().st_size / 2**20:.0f} MB")


if __name__ == "__main__":
    main()
