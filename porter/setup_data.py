"""One-time setup: read the user's own Rob Run install and build the porter's catalogs.

Writes into ROBRUN_DATA (see paths.py):
  index.json   every prefab / mesh, its bundle and the bundles it needs
  cabmap.json  Unity file name -> bundle, for loading dependencies on demand
  clips.json   animation clips the character builder can play
  parts.json   character customizer parts            (parts_scan.py)
  wearable-icons.zip  dropdown pictures               (build_wearable_icons.py)
  clip-icons.zip / held-icons.zip  animation stills and held item pictures (build_clip_icons.py)
  setup.json   which game files the catalogs were built from
Nothing is copied out of the game folder; bundles are only read.
Progress lines on stdout: "PROGRESS <done> <total> <text>".
"""
import json
import os
import re
import runpy
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import paths  # noqa: E402

PLAYER_BUNDLE = "character_assets_.bundle"


def progress(done, total, text):
    print(f"PROGRESS {done} {total} {text}", flush=True)


def fingerprint(folder):
    files = sorted(folder.glob("*.bundle"))
    return {"count": len(files), "bytes": sum(f.stat().st_size for f in files),
            "newest": max((f.stat().st_mtime for f in files), default=0)}


def write_json(path, value):
    tmp = path.with_suffix(".writing")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    tmp.replace(path)


def scan(bundles, data):
    import UnityPy
    files = sorted(f.name for f in bundles.glob("*.bundle"))
    cab2bun, bun_ext, items, clip_names, scenes = {}, {}, [], {}, {}
    t0 = time.time()
    for i, f in enumerate(files):
        progress(i, len(files), f"Reading game files ({i + 1} of {len(files)})")
        try:
            env = UnityPy.load(str(bundles / f))
        except Exception as error:
            print("skip", f, error, file=sys.stderr)
            continue
        ext = set()
        for sf in env.files.values():
            for cab, obj in getattr(sf, "files", {}).items():
                cab2bun[cab.lower()] = f
                for x in getattr(obj, "externals", []) or []:
                    ext.add(os.path.basename(x.path).lower())
        bun_ext[f] = sorted(ext)
        before = len(items)
        for path in env.container.keys():
            if path.lower().endswith(".unity"):
                scenes[path] = f
            if path.lower().endswith((".prefab", ".fbx")) and "/Animations/" not in path:
                parts = path.split("/")
                items.append({"path": path, "name": os.path.splitext(parts[-1])[0], "bundle": f,
                              "cat": f.split("_")[0].split("-")[0], "folder": "/".join(parts[-3:-1])})
        meshes, clips = set(), set()
        for o in env.objects:
            if o.type.name == "AnimationClip":
                try:
                    clips.add(o.peek_name())
                except Exception:
                    pass
            elif o.type.name == "Mesh" and len(items) == before:
                try:
                    n = o.peek_name()
                except Exception:
                    continue
                if n in meshes or ("_lod" in n.lower() and not n.lower().endswith("lod0")):
                    continue
                meshes.add(n)
        if len(items) == before:
            items += [{"path": "MESH:" + n, "name": n, "bundle": f, "cat": f.split("_")[0].split("-")[0],
                       "folder": f.split("_")[0]} for n in sorted(meshes)]
        if clips:
            clip_names[f] = sorted(clips)

    def closure(b):
        seen, todo = {b}, [b]
        while todo:
            for cab in bun_ext.get(todo.pop(), []):
                nb = cab2bun.get(cab)
                if nb and nb not in seen:
                    seen.add(nb)
                    todo.append(nb)
        return sorted(seen)

    deps = {b: closure(b) for b in bun_ext}
    name_hashed(items, deps)
    write_json(data / "index.json", {"items": items, "deps": deps})
    write_json(data / "cabmap.json", cab2bun)
    write_json(data / "scenes.json", scenes)
    playable = sorted({c for b in deps.get(PLAYER_BUNDLE, []) for c in clip_names.get(b, [])})
    write_json(data / "clips.json", playable)
    print(f"index: {len(items)} items, {len(playable)} clips, {time.time() - t0:.0f}s", file=sys.stderr, flush=True)


HASHED = re.compile(r"[0-9a-f]{32}\.bundle")
CONTENT_CATS = {"equipment": "equipement", "weapons": "weapon", "vehicles": "vehicle", "npcs": "npc", "vfx": "equipement"}


def name_hashed(items, deps):
    """Newer game builds name many bundles by hash. Give their models the category and folder of the
    named bundle that uses them (e.g. location-settlement), else of their asset path."""
    users = {}
    for bundle, needed in deps.items():
        if not HASHED.fullmatch(bundle):
            for dep in needed:
                if HASHED.fullmatch(dep):
                    users.setdefault(dep, []).append(bundle)
    for item in items:
        if not HASHED.fullmatch(item["bundle"]):
            continue
        owners = sorted((b for b in users.get(item["bundle"], []) if not b.startswith("shared")),
                        key=lambda b: (len(deps.get(b, [])), b))
        if item["path"].startswith("Assets/Content/"):
            part = item["path"].split("/")[2]
            item["cat"] = CONTENT_CATS.get(part.lower(), part.lower())
            item["folder"] = "/".join(item["path"].split("/")[-3:-1])
        elif owners:
            owner = owners[0].split("_")[0]
            item["cat"], item["folder"] = owner.split("-")[0], owner
        else:
            item["cat"], item["folder"] = "shared", "loose meshes"


def run_script(name, *args):
    saved = sys.argv
    sys.argv = [str(HERE / name), *map(str, args)]
    try:
        runpy.run_path(str(HERE / name), run_name="__main__")
    except SystemExit as stop:
        if stop.code not in (None, 0):
            raise RuntimeError(f"{name} stopped with code {stop.code}")
    finally:
        sys.argv = saved


def main():
    bundles, data = paths.BUNDLES, paths.DATA
    if not (bundles / PLAYER_BUNDLE).is_file():
        raise SystemExit(f"Rob Run's game files were not found in {bundles}")
    data.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    scan(bundles, data)
    progress(1, 5, "Finding character parts")
    run_script("parts_scan.py")
    progress(2, 5, "Drawing pictures for the character builder")
    run_script("build_wearable_icons.py", "--out", data / "wearable-icons.zip")
    progress(3, 5, "Drawing animation pictures")
    run_script("build_clip_icons.py", "--out", data / "clip-icons.zip")
    progress(4, 5, "Drawing held item pictures")
    run_script("build_clip_icons.py", "--held", "--out", data / "held-icons.zip")
    write_json(data / "setup.json", {"version": 3, "game": fingerprint(bundles), "seconds": round(time.time() - t0)})
    progress(5, 5, "Done")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:
        print(f"ERROR {error}", flush=True)
        sys.exit(1)
