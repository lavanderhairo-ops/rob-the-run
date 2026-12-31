import time
"""Prepare native previews using the same scene packages the Blender add-on reads."""
import hashlib
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import look_tool
import paths


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def trs(position, rotation, scale):
    x, y, z, w = rotation
    matrix = np.eye(4)
    matrix[:3, :3] = np.array([
        [1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
        [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
        [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)],
    ]) * scale
    matrix[:3, 3] = position
    return matrix


def pose_world(scene, world, local, meshes, frame=0):
    """Recover the rest transforms from the bind poses actually used by each mesh."""
    nodes = scene["nodes"]
    by_id = {node["id"]: i for i, node in enumerate(nodes)}
    rest = {}
    for i, mesh in meshes.items():
        if "bp" not in mesh or not nodes[i].get("bones"):
            continue
        bones = nodes[i]["bones"]
        for bone in np.unique(mesh["bi"][mesh["bw"] > 0]):
            if not 0 <= bone < min(len(bones), len(mesh["bp"])):
                continue
            k = by_id.get(bones[bone])
            if k is not None and k not in rest and not nodes[k].get("bone"):
                rest[k] = world[i] @ np.linalg.inv(mesh["bp"][bone])
    tracks = (scene.get("anim") or {}).get("tracks", {})
    bind, pose = [], []
    for i, node in enumerate(nodes):
        parent = node["parent"]
        parent_bind = bind[parent] if parent >= 0 else np.eye(4)
        basis = np.linalg.solve(parent_bind, rest[i]) if i in rest else local[i]
        bind.append(rest.get(i, parent_bind @ basis))
        if frames := tracks.get(str(i)):
            position, rotation, scale = frames[min(frame, len(frames) - 1)]
            rest_scale = np.linalg.norm(basis[:3, :3], axis=0)
            if np.linalg.det(basis[:3, :3]) < 0:
                rest_scale[0] *= -1
            if rotation is not None:
                basis = trs(basis[:3, 3] if position is None else position, rotation,
                            rest_scale if scale is None else scale)
            else:
                basis = basis.copy()
                if position is not None:
                    basis[:3, 3] = position
                if scale is not None:
                    basis[:3, :3] *= np.divide(scale, rest_scale, out=np.ones(3), where=rest_scale != 0)
        pose.append(pose[parent] @ basis if parent >= 0 else basis)
    return pose, by_id


def skin(vertices, normals, mesh, bones, by_id, pose, fallback):
    matrices = np.stack([
        pose[by_id[pid]] @ bind if pid in by_id else fallback
        for pid, bind in zip(bones, mesh["bp"])
    ])
    indices = mesh["bi"]
    valid = (indices >= 0) & (indices < len(matrices))
    weights = np.where(valid, mesh["bw"], 0)
    blend = np.einsum("nk,nkij->nij", weights, matrices[indices.clip(0, len(matrices)-1)])
    total = weights.sum(axis=1)
    blend[total <= 0] = fallback
    blend /= np.where(total > 0, total, 1)[:, None, None]
    return (np.einsum("nij,nj->ni", blend[:, :3, :3], vertices) + blend[:, :3, 3],
            np.einsum("nij,nj->ni", blend[:, :3, :3], normals))


def surface(directory, mat):
    color = mat.get("col", {})
    textures = mat.get("tex", {})
    if "Vehicle_Glass" in mat.get("shader", ""):
        return b"", np.clip((color.get("_FrontGlassColor") or [.2, .2, .2])[:3], 0, 1)
    if done := flat_picture(directory, mat):
        return str(done).encode("utf-8"), np.ones(3)
    texture = next((textures[k] for k in ("_BaseMap", "_MainTex", "_BaseColorMap")
                    if textures.get(k)), "")
    path = directory / texture
    tint = color.get("_BaseColor") or color.get("_Color") or [0.55, 0.62, 0.68, 1]
    return (str(path) if path.is_file() else "").encode("utf-8"), np.clip(tint[:3], 0, 1)


def paint_zones(directory, mat, mesh, faces, name):
    """Rob Run car paint: split by the vertex-colour zones (see the add-on's car_paint) -> [(name, faces, colour, print)].
    Tyres, plastics and the engine keep the texture; with a colour the zone is flat, with a print it has the livery on it."""
    col, num, vc = mat.get("col", {}), mat.get("num", {}), mesh.get("vc")
    if vc is None or "_MainColor" not in col or "_DiskColor" not in col or "Vehicle_Paint" not in mat.get("shader", "Vehicle_Paint"):
        return [(name, faces)]
    r, g, b = (vc[faces].astype(np.float32).mean(axis=1) / 255)[:, :3].T
    second = r < .1
    hull = r < .9
    if num.get("_MoldingsFromHull"):
        hull |= (g >= .7) & (g < .9)
    zones = [(hull & ~second, "_MainColor"), (hull & second, "_SubColor" if "_SubColor" in col else "_MainColor"),
             (~hull & (b < .1), "_DiskColor"), (~hull & (b >= .7) & (b < .9), "_AntichromeColor")]
    out, left = [], np.ones(len(faces), bool)
    for where, key in zones:
        where = where & left
        left &= ~where
        if not where.any():
            continue
        art = None
        if key in ("_MainColor", "_SubColor") and "uv3" in mesh and num.get("_UsingPrint", 1) and (
                num.get("_ApplyPrintWithoutMask") or not num.get("_ApplyPrintOnSubcolor") or key == "_MainColor"):
            art = livery(directory, mat, col[key], key)
        out.append((name, faces[where], col.get(key) or [.1, .1, .1], art))
    if left.any():
        out.append((name, faces[left]))
    return out


def livery(directory, mat, color, key):
    """The car's print on its paint -> picture file, or None when it has no print."""
    source = directory / (mat.get("tex", {}).get("_PrintMap") or "?")
    if not source.is_file():
        return None
    from PIL import Image
    target = directory / f"{safe_name(mat['name'])}{key}.preview.png"
    if not target.is_file():
        image = Image.open(source).convert("RGBA")
        image.thumbnail((1024, 1024))
        under = Image.new("RGBA", image.size, tuple(int(255 * min(max(c, 0), 1) + .5) for c in color[:3]) + (255,))
        Image.alpha_composite(under, image).convert("RGB").save(target, compress_level=1)
    return target


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def flat_picture(directory, mat):
    """Walls and props the game tints through a mask: the finished colours as one picture. The formulas are the add-on's
    (lib.game_surface), without the second layer that is painted into the mesh. None: the plain texture will do."""
    sh, col, tex, num = mat.get("shader", ""), mat.get("col", {}), mat.get("tex", {}), mat.get("num", {})
    solid = sh.endswith("Kefir_Solid")
    split = solid and num.get("_Mode") == 4 or "Solid_Mask_Blend" in sh or "PropsBreakAnimation" in sh and "Glass" not in sh
    if not (split or solid or "WindAnimated" in sh) or not num or not tex.get("_MaskMap"):
        return None
    from PIL import Image
    target = directory / f"{safe_name(mat['name'])}.preview.png"
    if target.is_file():
        return target
    linear = look_tool.linear
    paint = lambda k: linear(np.clip(np.array((col.get(k) or (1, 1, 1))[:3], np.float32), 0, 1))
    mask = Image.open(directory / tex["_MaskMap"]).convert("RGBA")
    mask.thumbnail((512, 512))
    base = Image.open(directory / tex["_BaseMap"]).convert("RGBA").resize(mask.size) if tex.get("_BaseMap") else Image.new("RGBA", mask.size, "white")
    m, px = np.asarray(mask, np.float32) / 255, np.asarray(base, np.float32) / 255
    c, first, second = linear(px[..., :3]), paint("_BaseColor"), paint("_BaseColorSecondary" if solid or "Wind" in sh else "_Base_Color_A")
    if split:
        c = c * (1 + m[..., 2:3] * (first - 1))
        c = c * (1 + m[..., 3:] * (second - 1))
    else:
        c = c * (first + m[..., 3:] * (second - first))
    out = np.where(c <= .0031308, c * 12.92, 1.055 * np.maximum(c, 1e-9) ** (1 / 2.4) - .055)
    out = np.dstack([out, px[..., 3:] if mat.get("cutout") is not None or "Wind" in sh else np.ones_like(px[..., 3:])])
    Image.fromarray((np.clip(out, 0, 1) * 255 + .5).astype(np.uint8)).save(target, compress_level=1)
    return target


def make_preview(directory, target, daylight_skin=False, frame=0):
    scene = read_json(directory / "scene.json")
    nodes = scene["nodes"]
    helper = re.compile("Glass_Underwater|Shadowcaster|^MapLayer")  # drawn by the game in special cases only
    lone = all(helper.search(m or "") for n in nodes if "mesh" in n for m in n.get("mats", []))
    local, world, meshes = [], [], {}
    for i, node in enumerate(nodes):
        matrix = trs(node["p"], node["r"], node["s"])
        parent = node["parent"]
        local.append(matrix)
        world.append(world[parent] @ matrix if parent >= 0 else matrix)
        materials = [m or "" for m in node.get("mats", [])]
        if ("mesh" in node and not re.search(r"_lod[1-9]\d*$", node["name"], re.I)
                and "DoubleRenderer" not in node["name"]  # a car's upside-down copy for floor reflections
                and not (materials and all("FPV" in m or "Stencil" in m or not lone and helper.search(m) or re.search("Vehicle_(Lamp|BlobShadow)", scene["mats"].get(m, {}).get("shader", ""))
                                           for m in materials))):
            with np.load(directory / (node["mesh"] + ".npz"), allow_pickle=False) as archive:
                meshes[i] = {key: archive[key] for key in archive.files}
    character = scene.get("character")
    pose, by_id = pose_world(scene, world, local, meshes, frame) if character else (world, {})
    # Publish only a complete file, even if a preview request is interrupted.
    tmp = target.with_suffix(f".{os.getpid()}.writing")
    count = 0
    with tmp.open("wb") as stream:
        stream.write((b"RRP2" if daylight_skin else b"RRP1") + struct.pack("<I", 0))
        for i, mesh in meshes.items():
            node = nodes[i]
            vertices = mesh["v"]
            normals = mesh.get("n", np.zeros_like(vertices))
            bones = node.get("bones")
            if character and node.get("skinned") and bones and "bp" in mesh:
                vertices, normals = skin(vertices, normals, mesh, bones, by_id, pose, world[i])
            else:
                matrix = pose[i] if character and node.get("attach") else world[i]
                vertices = vertices @ matrix[:3, :3].T + matrix[:3, 3]
                normals = normals @ np.linalg.pinv(matrix[:3, :3])
            if not len(vertices) or not np.isfinite(vertices).all():
                continue
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
            uv = mesh.get("uv", np.zeros((len(vertices), 2)))
            uv = np.nan_to_num(uv, nan=0.0, posinf=0.0, neginf=0.0) * [1, -1] + [0, 1]
            # Mirror Unity's left-handed X axis for WPF and maintain triangle winding.
            packed = np.c_[vertices * [-1, 1, 1], normals * [-1, 1, 1], uv].astype("<f4")
            materials = node.get("mats", [])
            groups = []
            for key in sorted((k for k in mesh if re.fullmatch(r"t\d+", k)), key=lambda k: int(k[1:])):
                index = int(key[1:])
                name = (materials[min(index, len(materials)-1)] or "") if materials else ""
                if "FPV" in name or "Stencil" in name:
                    continue
                faces = mesh[key]
                keep = ((faces >= 0) & (faces < len(vertices))).all(axis=1)
                faces = faces[keep]
                if len(faces):
                    groups.extend(paint_zones(directory, scene["mats"].get(name, {}), mesh, faces, name))
            if not groups:
                continue
            printed = [g for g in groups if len(g) > 3 and g[3]]  # liveries have a layout of their own
            groups = [g for g in groups if not (len(g) > 3 and g[3])]
            layers = []
            for name, faces, *flat in groups if scene.get("tattoo") and "uv2" in mesh else ():
                mat = scene["mats"].get(name, {})
                sheet = scene["tattoo"].get("head" if "head" in name.lower() else "body")
                if sheet and look_tool.is_skin(name, mat):
                    layer = look_tool.ink_layer(directory, f"{node['mesh']}_{len(layers)}", mesh, faces, name, mat, sheet)
                    if layer:
                        layers.append(layer)
            stream.write(struct.pack("<II", len(vertices), len(groups)))
            stream.write(packed.tobytes())
            for name, faces, *flat in groups:
                texture, tint = surface(directory, scene["mats"].get(name, {}))
                paint = (scene.get("face") or {}).get("paint")
                if (scene.get("skin") or paint and "head" in name.lower()) and look_tool.is_skin(name, scene["mats"].get(name, {})):
                    texture = look_tool.tinted(directory, name, scene["mats"][name], scene.get("skin") or (1, 1, 1), paint).encode("utf-8")
                if flat:  # a car paint zone: one flat colour
                    texture, tint = b"", np.clip(flat[0][:3], 0, 1)
                stream.write(struct.pack("<II3f", faces.size, len(texture), *tint))
                if daylight_skin:
                    stream.write(struct.pack("<f", .33 if "glass" in name.lower() else 1))
                stream.write(texture)
                stream.write(faces.astype("<i4").tobytes())
            count += 1
            for name, faces, color, art in printed:
                o = scene["mats"][name].get("col", {}).get("_PrintOffset") or (0, 0, 1, 1)
                place = (mesh["uv3"] * o[2:] + o[:2]) * [1, -1] + [0, 1]
                stream.write(struct.pack("<II", len(vertices), 1))
                stream.write(np.c_[packed[:, :6], place].astype("<f4").tobytes())
                texture = str(art).encode("utf-8")
                stream.write(struct.pack("<II3f", faces.size, len(texture), 1, 1, 1))
                if daylight_skin:
                    stream.write(struct.pack("<f", 1))
                stream.write(texture)
                stream.write(faces.astype("<i4").tobytes())
                count += 1
            for texture, faces in layers:  # the ink lies half a millimetre above the skin
                place = mesh["uv2"] * [1, -1] + [0, 1]
                stream.write(struct.pack("<II", len(vertices), 1))
                stream.write(np.c_[(vertices + normals * .0005) * [-1, 1, 1], normals * [-1, 1, 1], place].astype("<f4").tobytes())
                texture = texture.encode("utf-8")
                stream.write(struct.pack("<II3f", faces.size, len(texture), 1, 1, 1))
                if daylight_skin:
                    stream.write(struct.pack("<f", .999))  # below 1: drawn after the solid surfaces
                stream.write(texture)
                stream.write(faces.astype("<i4").tobytes())
                count += 1
        stream.seek(4)
        stream.write(struct.pack("<I", count))
    tmp.replace(target)
    return count


def run_worker(script, args, source, cache):
    env = dict(os.environ, ROBRUN_SOURCE=str(source))
    if paths.cabmap_path().is_file():
        env["ROBRUN_CABMAP"] = str(paths.cabmap_path())
    worker = subprocess.run([sys.executable, "-IB", str(script), *map(str, args)],
                            cwd=cache, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", timeout=1750)
    if worker.returncode:
        lines = worker.stdout.strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"Exporter exited with code {worker.returncode}.")


def dump_here(source, cache, args):
    """Run dump.py in this process: one Python start per preview instead of two."""
    import runpy
    saved = sys.argv, os.getcwd(), os.environ.get("ROBRUN_CABMAP")
    if paths.cabmap_path().is_file():
        os.environ["ROBRUN_CABMAP"] = str(paths.cabmap_path())
    sys.argv = [str(source / "dump.py"), *map(str, args)]
    os.chdir(cache)
    try:
        with redirect_stdout(sys.stderr):
            runpy.run_path(str(source / "dump.py"), run_name="__main__")
    finally:
        sys.argv = saved[0]
        os.chdir(saved[1])
        if saved[2] is None:
            os.environ.pop("ROBRUN_CABMAP", None)


def prepare(source, cache, action, payload, build_preview=None):
    root = Path(__file__).resolve().parent
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / "out"
    out.mkdir(exist_ok=True)
    if action == "asset":
        index = read_json(paths.DATA / "index.json")
        item = index["items"][payload]
        key = re.sub(r"[^A-Za-z0-9_.-]+", "_", item["path"])[-120:]
        # "export6": raise it when dump.py writes something new (5 = shader settings, UV1; 6 = how pictures are read, more UV layouts), so old exports are not reused.
        fingerprint = hashlib.sha256((json.dumps(item, sort_keys=True) + "export6").encode()).hexdigest()[:16]
        key = f"{key[:80]}_{fingerprint}"
        folder = out / key
        if not ((folder / ".complete").is_file() and (folder / "scene.json").is_file()):
            deps = index["deps"].get(item["bundle"], [item["bundle"]])
            bundles = [paths.BUNDLES / name
                       for name in [item["bundle"], *(d for d in deps if d != item["bundle"])]]
            dump_here(source, cache, [key, item["path"], "", *bundles])
            (folder / ".complete").touch()
        want_preview = True
    elif action == "map":
        sys.path.insert(0, str(root))
        import map_tool
        if "overview" in payload:
            return map_tool.overview(source, cache, payload["overview"])
        if payload.get("list"):
            return map_tool.map_list(source, cache)
        if payload.get("looks"):
            return look_tool.options(cache)
        if payload.get("skies"):
            import sky_tool
            return sky_tool.sky_list()
        if "sky" in payload:
            import sky_tool
            return {"folder": str(sky_tool.export(cache, payload["sky"], map_tool.game_signature()))}
        job = {k: payload[k] for k in ("map", "rect", "ground", "props", "clutter")}
        if payload.get("plots"):
            job["plots"] = {str(k): v for k, v in sorted(payload["plots"].items()) if v.get("house") or v.get("fence")}
        job["rect"] = [round(float(v), 1) for v in job["rect"]]
        fingerprint = hashlib.sha256(json.dumps(dict(job, game=map_tool.game_signature()), sort_keys=True).encode()).hexdigest()[:16]
        folder = out / f"map_{job['map']}_{fingerprint}"
        if not ((folder / ".complete").is_file() and (folder / "scene.json").is_file()):
            with redirect_stdout(sys.stderr):
                map_tool.export(source, cache, job, folder)
            (folder / ".complete").touch()
        want_preview = True
    else:
        job = payload
        fingerprint = hashlib.sha256(json.dumps(job, sort_keys=True).encode()).hexdigest()[:16]
        want_preview = action != "character-export"
        fast_preview = action in ("character-preview", "character-preview-legacy")
        prefix = {"character-preview": "character_preview_v7_", "character-preview-legacy": "character_preview_v2_",
                  "character-export": "character_v5_"}
        folder = out / (prefix.get(action, "character_v1_") + fingerprint)
        if not ((folder / ".complete").is_file() and (folder / "scene.json").is_file()):
            spec = out / (folder.name + ".job.json")
            work = dict(job, out=str(folder))
            if fast_preview:
                work["preview_textures"] = str(cache / "character-textures-v2")
            if fast_preview and build_preview is not None:
                build_preview(work)
            else:
                spec.write_text(json.dumps(work), encoding="utf-8")
                run_worker(root / "charbuild.py", [spec], source, cache)
            (folder / ".complete").touch()

    scene_file = folder / "scene.json"
    if not scene_file.is_file():
        raise RuntimeError("The export did not produce a scene. Check the copied Rob Run bundles.")
    if not want_preview:
        return {"folder": str(folder)}
    if action != "asset" and isinstance(payload, dict) and payload.get("strip"):
        anim_info = read_json(scene_file).get("anim") or {}
        total = int(anim_info.get("frames") or 1)
        count = max(1, min(int(payload["strip"]), total))
        indices = sorted({round(i * (total - 1) / max(1, count - 1)) for i in range(count)})
        strip_files = []
        cutoff = time.time() - 2 * 3600  # scrub strips are big: keep only recent ones
        for old in cache.glob("*_f*.rrp"):
            try:
                if old.stat().st_mtime < cutoff: old.unlink()
            except OSError: pass
        for f in indices:
            target = cache / f"{folder.name}_f{f}.rrp"
            if not target.is_file():
                make_preview(folder, target, daylight_skin=(action == "character-preview"), frame=f)
            strip_files.append(str(target))
        return {"folder": str(folder), "strip": strip_files, "indices": indices, "frames": total}
    preview = cache / (folder.name + ".rrp")
    if not preview.is_file() or preview.stat().st_mtime < scene_file.stat().st_mtime:
        count = make_preview(folder, preview, daylight_skin=(action == "character-preview"))
    else:
        with preview.open("rb") as stream:
            count = struct.unpack("<4sI", stream.read(8))[1]
    total = 0
    try:
        total = int((read_json(scene_file).get("anim") or {}).get("total") or 0)
    except (OSError, ValueError, AttributeError):
        pass
    return {"folder": str(folder), "preview": str(preview), "meshes": count, "frames": total}


def serve_character(source, cache, action):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from charbuild import PLAYER_BUNDLE, CharacterAssets, build_character

    assets = CharacterAssets(source)
    first_request = True

    def build(job):
        with redirect_stdout(sys.stderr):
            build_character(job, assets)

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            job = json.loads(line)
            if isinstance(job, dict) and job.get("warm"):
                if not assets.bundles:
                    assets.load({PLAYER_BUNDLE} if assets.cab_map else set(assets.deps[PLAYER_BUNDLE]))
                print("{}", flush=True)
                continue
            result = prepare(source, cache, action, job, build)
        except Exception as error:
            result = {"error": str(error)}
        print(json.dumps(result, ensure_ascii=True), flush=True)
        if first_request and not assets.bundles and "error" not in result:
            # A disk-cached opening preview is already visible while the next edit warms up.
            try:
                assets.load({PLAYER_BUNDLE} if assets.cab_map else set(assets.deps[PLAYER_BUNDLE]))
            except Exception as error:
                print(str(error), file=sys.stderr, flush=True)
        first_request = False


if __name__ == "__main__":
    try:
        source, cache = map(lambda value: Path(value).resolve(), sys.argv[1:3])
        if sys.argv[3] == "serve-asset":
            import UnityPy  # noqa: F401  (warm import before the first request)
            for line in sys.stdin:
                if not line.strip():
                    continue
                try:
                    request = json.loads(line)
                    if isinstance(request, dict) and request.get("warm"):
                        # App start: pay the one-time import and type-table costs before the first click.
                        sys.path.insert(0, str(Path(__file__).resolve().parent))
                        import charbuild  # noqa: F401
                        from UnityPy.helpers import Tpk
                        Tpk.get_common_strings()
                        print("{}", flush=True)
                        continue
                    result = prepare(source, cache, "map" if isinstance(request, dict) else "asset", request)
                except BaseException as error:
                    result = {"error": str(error) or type(error).__name__}
                print(json.dumps(result, ensure_ascii=True), flush=True)
            sys.exit(0)
        if sys.argv[3] in ("serve-character", "serve-character-fit"):
            action = "character-preview" if sys.argv[3] == "serve-character-fit" else "character-preview-legacy"
            serve_character(source, cache, action)
            sys.exit(0)
        request = json.load(sys.stdin)
        result = prepare(source, cache, sys.argv[3], request)
        print(json.dumps(result, ensure_ascii=True))
    except Exception as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True))
        sys.exit(1)
