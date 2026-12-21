"""Build the animation picture pack: one still (middle frame) of the default character per clip.

usage: build_clip_icons.py --out <zip> [--only <substring>] [--limit N]
Entries are sha256(clip name)[:16].png, the same naming as wearable-icons.zip.
"""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from zipfile import ZipFile

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402
import anim  # noqa: E402
from charbuild import PLAYER_BUNDLE, CharacterAssets, build_character  # noqa: E402
from desktop_backend import trs, pose_world, skin, surface, read_json  # noqa: E402

SIZE = 112          # stored icon size
SS = 2              # supersampling
YAW = np.radians(-28)


def pack_name(name):
    return hashlib.sha256(name.encode()).hexdigest()[:16] + ".png"


def load_base(folder):
    scene = read_json(folder / "scene.json")
    nodes = scene["nodes"]
    local, world, meshes = [], [], {}
    for i, node in enumerate(nodes):
        m = trs(node["p"], node["r"], node["s"])
        local.append(m)
        world.append(world[node["parent"]] @ m if node["parent"] >= 0 else m)
        mats = [x or "" for x in node.get("mats", [])]
        if ("mesh" in node and not re.search(r"_lod[1-9]\d*$", node["name"], re.I)
                and not (mats and all("FPV" in x or "Stencil" in x for x in mats))):
            with np.load(folder / (node["mesh"] + ".npz"), allow_pickle=False) as a:
                meshes[i] = {k: a[k] for k in a.files}
    colors = {}
    for name, mat in scene["mats"].items():
        path, tint = surface(folder, mat)
        col = np.array(tint, float)
        if path:
            try:
                im = Image.open(path.decode()).convert("RGBA").resize((32, 32))
                px = np.asarray(im, float).reshape(-1, 4)
                keep = px[:, 3] > 128
                if keep.any():
                    col = px[keep, :3].mean(0) / 255 * (tint if np.ptp(tint) > 0.05 else 1)
            except OSError:
                pass
        # light clay look: the default outfit is near-black and vanishes on the app's dark panels
        colors[name] = np.clip(0.3 * col + 0.7 * np.array([0.80, 0.82, 0.85]), 0, 1)
    return scene, local, world, meshes, colors


def posed(scene, local, world, meshes, colors, tracks):
    nodes = scene["nodes"]
    scene = dict(scene, anim={"tracks": tracks})
    pose, by_id = pose_world(scene, world, local, meshes, 0)
    out = []
    for i, mesh in meshes.items():
        node = nodes[i]
        v, n = mesh["v"], mesh.get("n", np.zeros_like(mesh["v"]))
        if node.get("skinned") and node.get("bones") and "bp" in mesh:
            v, n = skin(v, n, mesh, node["bones"], by_id, pose, world[i])
        else:
            m = pose[i] if node.get("attach") else world[i]
            v = v @ m[:3, :3].T + m[:3, 3]
            n = n @ np.linalg.pinv(m[:3, :3])
        if not len(v) or not np.isfinite(v).all():
            continue
        mats = node.get("mats", [])
        for key in (k for k in mesh if re.fullmatch(r"t\d+", k)):
            idx = int(key[1:])
            name = (mats[min(idx, len(mats) - 1)] or "") if mats else ""
            if "FPV" in name or "Stencil" in name or "glass" in name.lower():
                continue
            f = mesh[key]
            f = f[((f >= 0) & (f < len(v))).all(axis=1)]
            if len(f):
                out.append((v, n, f, colors.get(name, np.array([.55, .6, .65]))))
    return out


def static_parts(folder):
    """An exported prop (held item): world-space meshes with its own colours, not clay."""
    scene, local, world, meshes, _ = load_base(folder)
    out = []
    for i, mesh in meshes.items():
        node, m = scene["nodes"][i], world[i]
        v = mesh["v"] @ m[:3, :3].T + m[:3, 3]
        n = mesh.get("n", np.zeros_like(mesh["v"])) @ np.linalg.pinv(m[:3, :3])
        mats = node.get("mats", [])
        for key in (k for k in mesh if re.fullmatch(r"t\d+", k)):
            idx = int(key[1:])
            name = (mats[min(idx, len(mats) - 1)] or "") if mats else ""
            if "FPV" in name or "Stencil" in name or "glass" in name.lower():
                continue
            f = mesh[key]
            f = f[((f >= 0) & (f < len(v))).all(axis=1)]
            if len(f):
                path, tint = surface(folder, scene["mats"].get(name, {}))
                col = np.array(tint, float)
                if path:
                    try:
                        px = np.asarray(Image.open(path.decode()).convert("RGB").resize((32, 32)), float)
                        col = px.reshape(-1, 3).mean(0) / 255
                    except OSError:
                        pass
                out.append((v, n, f, np.clip(col * 1.35 + 0.08, 0, 1)))
    return out


def build_held(target, limit=0):
    import desktop_backend
    index = read_json(paths.DATA / "index.json")["items"]
    held = [i for i, it in enumerate(index) if it["path"].endswith(".prefab")
            and it["path"].startswith("Assets/Content/Equipment/")
            and ((it["path"].startswith("Assets/Content/Equipment/Weapons/") and "/_" not in it["path"])
                 or "InHand" in it["name"])]
    if limit:
        held = held[:limit]
    cache = Path(__file__).resolve().parent / "desktop-cache"
    done, failed, t0 = 0, [], time.time()
    tmp = target.with_suffix(".writing")
    with ZipFile(tmp, "w") as archive:
        for k, i in enumerate(held):
            item = index[i]
            try:
                with redirect_stdout(sys.stderr):
                    reply = desktop_backend.prepare(Path(__file__).resolve().parent, cache, "asset", i)
                parts = static_parts(Path(reply["folder"]))
                if not parts:
                    raise ValueError("no meshes")
                # long axis sideways: look across the item's thinnest horizontal axis
                ext = np.ptp(np.concatenate([p[0] for p in parts]), axis=0)
                yaw = np.radians(90 if ext[2] > ext[0] else 0) + np.radians(-12)
                icon = rasterize(parts, yaw, tilt=np.radians(8))
                buf = io.BytesIO()
                icon.save(buf, "PNG", optimize=True)
                archive.writestr(pack_name(item["path"]), buf.getvalue())
                done += 1
            except Exception as error:
                failed.append((item["path"], str(error)))
            if k % 20 == 0:
                print(f"held {k}/{len(held)} {time.time() - t0:.0f}s", flush=True)
        archive.writestr("build-report.json", json.dumps({"done": done, "failed": failed}, indent=1))
    tmp.replace(target)
    print("held done", done, "failed", len(failed), f"{time.time() - t0:.0f}s", flush=True)


def rasterize(parts, yaw=YAW, tilt=0.0):
    c, s = np.cos(yaw), np.sin(yaw)
    ct, st = np.cos(tilt), np.sin(tilt)
    rot = np.array([[1, 0, 0], [0, ct, -st], [0, st, ct]]) @ np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    allv = np.concatenate([p[0] for p in parts]) @ rot.T
    lo, hi = allv.min(0), allv.max(0)
    R = SIZE * SS
    scale = (R * 0.9) / max(hi[0] - lo[0], hi[1] - lo[1], 1e-6)
    center = (lo + hi) / 2
    frame = np.zeros((R * R, 3), np.float32)
    alpha = np.zeros(R * R, np.uint8)
    depth = np.full(R * R, -np.inf)
    light = np.array([0.45, 0.6, 0.66]); light /= np.linalg.norm(light)
    for v, n, faces, col in parts:
        p = v @ rot.T
        pts = np.c_[-(p[:, 0] - center[0]) * scale + R / 2, -(p[:, 1] - center[1]) * scale + R / 2, p[:, 2]]
        nn = n @ rot.T
        tri = pts[faces]
        start = np.clip(np.floor(tri[:, :, :2].min(1)).astype(int), 0, R - 1)
        stop = np.clip(np.ceil(tri[:, :, :2].max(1)).astype(int), 0, R - 1)
        w, h = (stop - start + 1).T
        area = w * h
        ids = np.repeat(np.arange(len(faces)), area)
        if not len(ids):
            continue
        off = np.arange(len(ids)) - np.repeat(np.cumsum(area) - area, area)
        x = start[ids, 0] + off % w[ids]
        y = start[ids, 1] + off // w[ids]
        v0, v1, v2 = tri.transpose(1, 0, 2)
        e1, e2 = v1 - v0, v2 - v0
        det = (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])[ids]
        dx, dy = x + .5 - v0[ids, 0], y + .5 - v0[ids, 1]
        inv = np.divide(1, det, out=np.zeros_like(det), where=np.abs(det) > 1e-9)
        a = (dx * e2[ids, 1] - dy * e2[ids, 0]) * inv
        b = (dy * e1[ids, 0] - dx * e1[ids, 1]) * inv
        hit = (inv != 0) & (a >= 0) & (b >= 0) & (a + b <= 1)
        ids, a, b = ids[hit], a[hit], b[hit]
        pix = (y * R + x)[hit]
        z = v0[ids, 2] + a * e1[ids, 2] + b * e2[ids, 2]
        order = np.lexsort((-z, pix))
        _, first = np.unique(pix[order], return_index=True)
        win = order[first]
        better = z[win] > depth[pix[win]]
        win = win[better]
        fi = faces[ids[win]]
        wgt = np.c_[1 - a[win] - b[win], a[win], b[win]]
        normal = np.einsum("ni,nij->nj", wgt, nn[fi])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-9)
        shade = 0.42 + 0.7 * np.abs(normal @ light)
        q = pix[win]
        frame[q] = np.clip(col * shade[:, None], 0, 1) * 255
        alpha[q] = 255
        depth[q] = z[win]
    img = Image.fromarray(np.dstack([frame.reshape(R, R, 3).astype(np.uint8), alpha.reshape(R, R)]), "RGBA")
    return img.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def main():
    args = sys.argv
    target = Path(args[args.index("--out") + 1])
    only = args[args.index("--only") + 1] if "--only" in args else ""
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 0
    if "--held" in args:
        return build_held(target, limit)
    clips = [c for c in read_json(paths.DATA / "clips.json") if only.lower() in c.lower()]
    if limit:
        clips = clips[::max(1, len(clips) // limit)][:limit]
    assets = CharacterAssets(paths.DATA)
    work = Path(tempfile.mkdtemp(prefix="clipicons_"))
    bases, objects = {}, {}
    for g in ("m", "f"):
        with redirect_stdout(sys.stderr):
            build_character({"gender": g, "parts": [], "out": str(work / g)}, assets)
        bases[g] = load_base(work / g)
    for bundle in assets.bundles.values():
        for file in bundle.files.values():
            for o in getattr(file, "objects", {}).values():
                if o.type.name == "AnimationClip":
                    try:
                        objects.setdefault(o.peek_name(), o)
                    except Exception:
                        pass
    print(f"{len(objects)} clips in bundles, {len(clips)} wanted", flush=True)
    done, failed, t0 = 0, [], time.time()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".writing")
    with ZipFile(tmp, "w") as archive:
        for k, name in enumerate(clips):
            try:
                o = objects.get(name)
                if o is None:
                    raise ValueError("clip not in the character bundles")
                g = "f" if re.match(r"^(Anim_)?Woman_", name) else "m"
                scene, local, world, meshes, colors = bases[g]
                clip = o.read()
                total = max(1, int(round((clip.m_MuscleClip.m_StopTime - clip.m_MuscleClip.m_StartTime) * 30)) + 1)
                r = anim.decode(clip, scene["nodes"], fps=30, whole=False, frame=total // 2)
                if not r or not r[1]:
                    raise ValueError("no usable tracks")
                icon = rasterize(posed(scene, local, world, meshes, colors, {str(i): t for i, t in r[1].items()}))
                buf = io.BytesIO()
                icon.save(buf, "PNG", optimize=True)
                archive.writestr(pack_name(name), buf.getvalue())
                done += 1
            except Exception as error:
                failed.append((name, str(error)))
            if k % 50 == 0:
                print(f"{k}/{len(clips)} {time.time() - t0:.0f}s", flush=True)
        archive.writestr("build-report.json", json.dumps({"done": done, "failed": failed}, indent=1))
    tmp.replace(target)
    print("done", done, "failed", len(failed), f"{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
