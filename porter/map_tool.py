"""Rob Run maps: index a map scene, draw a top-down overview, and export a chosen area.

usage (one-shot, JSON on stdin, JSON on stdout; called by desktop_backend.py):
  map-list   -> maps with their overview picture and bounds
  map-area   {map, rect:[x0,z0,x1,z1], ground, props, clutter} -> counts for the box
  map-export {same} -> scene package folder (+ preview) for the area
"""
import hashlib
import threading
import json
import os
import pickle
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import paths
from charbuild import picture_info, shader_info, texture_st

INDEX_VERSION = 10
# Unity's built-in meshes live in 'unity default resources', not in the game bundles (path ids are Unity's).
BUILTIN_MESHES = {10202: "Cube", 10206: "Cylinder", 10207: "Sphere", 10208: "Capsule", 10209: "Plane", 10210: "Quad"}
# half-sizes (x, y, z) of each built-in mesh, for the area boxes
BUILTIN_EXTENT = {10202: (.5, .5, .5), 10206: (.5, 1, .5), 10207: (.5, .5, .5), 10208: (.5, 1, .5),
                  10209: (5, 0, 5), 10210: (.5, .5, 0)}
CLUTTER_SIZE = 1.2  # metres: anything whose largest side is under this is "small clutter"

MAPS = {
    "city": {"label": "Looty Bay", "bundles": [], "scenes": "Locations/City_Standalone/"},
    "hub": {"label": "Lenny's Motel", "bundles": ["location-hub_standalone_scenes_all.bundle"],
            "scenes": "Locations/Hub_Standalone/"},
    "settlement": {"label": "Settlement",
                   "bundles": ["location-settlement-standalone_scenes_settlementadditive_standalone.bundle",
                               "location-settlement-standalone_scenes_settlement_standalone.bundle"],
                   "scenes": "Locations/Settlement_Standalone/"},
    "settlement2": {"label": "Settlement 2", "bundles": ["location-settlement2-standalone_scenes_all.bundle"],
                    "scenes": "Locations/Settlement2_Standalone/"},
    "prison": {"label": "Prison", "bundles": ["location-prison-standalone_scenes_all.bundle"],
               "scenes": "Locations/Prison_Standalone/"},
    "sectorcenter": {"label": "Sector Center", "bundles": ["location-sectorcenter-standalone_scenes_all.bundle"],
                     "scenes": "Locations/SectorCenter_Standalone/"},
    "global": {"label": "Global map", "bundles": ["space-global_scenes_all.bundle"]},
    "mainmenu": {"label": "Main menu", "bundles": ["space-mainmenu_scenes_all.bundle"]},
    "realm": {"label": "Realm", "bundles": ["space-realm_scenes_all.bundle"]},
}


def map_bundles(key):
    """Scene bundles of a map. Game updates rename some bundles to hashes, so fall back to the scene
    paths recorded by setup (scenes.json: scene path -> bundle)."""
    info = MAPS[key]
    found = [b for b in info["bundles"] if (paths.BUNDLES / b).is_file()]
    if found or "scenes" not in info:
        return found
    scenes_file = paths.DATA / "scenes.json"
    scenes = json.loads(scenes_file.read_text(encoding="utf-8")) if scenes_file.is_file() else {}
    return sorted({b for scene, b in scenes.items() if info["scenes"] in scene and (paths.BUNDLES / b).is_file()})


def trs(p, r, s):
    x, y, z, w = r
    m = np.eye(4)
    m[:3, :3] = np.array([
        [1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
        [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
        [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)],
    ]) * s
    m[:3, 3] = p
    return m


def environment(source):
    from charbuild import PreviewEnvironment
    bundles = paths.BUNDLES
    cab_map = json.loads(paths.cabmap_path().read_text(encoding="utf-8"))
    return PreviewEnvironment(bundles, cab_map), bundles


def comp(go, name):
    for c in go.m_Component:
        try:
            if c.component.type.name == name:
                return c.component
        except Exception:
            pass
    return None


def ref_key(ptr):
    obj = ptr.deref()
    return obj.assets_file.name, obj.path_id


def mesh_key(ptr):
    try:
        return ref_key(ptr)
    except Exception:
        if ptr.m_PathID in BUILTIN_MESHES:
            return "builtin", ptr.m_PathID
        raise


def mat_key(ptr):
    if not ptr.m_PathID:
        return None
    try:
        return ref_key(ptr)
    except Exception:
        return None  # built-in default material: plain grey


def _tidy(v, n, uv, t, outward=None):
    """Unity front faces: the plain cross product of (b-a, c-a) points out of the surface. Flip any triangle that doesn't."""
    v, t = np.array(v, np.float32), np.array(t, np.int32)
    face = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    want = np.array(n, np.float32)[t].sum(axis=1)
    t[(face * want).sum(axis=1) < 0] = t[(face * want).sum(axis=1) < 0][:, ::-1]
    return {"v": v, "n": np.array(n, np.float32), "uv": np.array(uv, np.float32), "t0": t}


def builtin_mesh(pid):
    """Unity's built-in primitives (they live in 'unity default resources', not in the game bundles)."""
    if pid == 10202:
        return builtin_cube()
    if pid in (10209, 10210):  # Plane 10 x 10 facing up, Quad 1 x 1 facing -Z
        h = 5.0 if pid == 10209 else 0.5
        corners = [(-h, -h), (h, -h), (h, h), (-h, h)]
        nrm = (0, 1, 0) if pid == 10209 else (0, 0, -1)
        v = [(a, 0, b) if pid == 10209 else (a, b, 0) for a, b in corners]
        return _tidy(v, [nrm] * 4, [(0, 0), (1, 0), (1, 1), (0, 1)], [(0, 1, 2), (0, 2, 3)])
    # Sphere (r .5), Cylinder (r .5, height 2), Capsule (r .5, height 2): lat/long surfaces
    rings, segs = (17 if pid == 10208 else 16), 32
    v, n, uv, t = [], [], [], []
    for i in range(rings + 1):
        phi = np.pi * i / rings
        for j in range(segs + 1):
            th = 2 * np.pi * j / segs
            d = np.array([np.sin(phi) * np.cos(th), np.cos(phi), np.sin(phi) * np.sin(th)])
            if pid == 10207:
                p, nn = 0.5 * d, d
            elif pid == 10208:
                p = 0.5 * d + np.array([0, 0.5 if d[1] >= 0 else -0.5, 0]); nn = d
            else:  # cylinder: wall only, caps added below
                y = 1 - 2 * i / rings
                p, nn = np.array([0.5 * np.cos(th), y, 0.5 * np.sin(th)]), np.array([np.cos(th), 0, np.sin(th)])
            v.append(p); n.append(nn); uv.append((j / segs, 1 - i / rings))
    for i in range(rings):
        for j in range(segs):
            a = i * (segs + 1) + j
            t += [(a, a + 1, a + segs + 1), (a + 1, a + segs + 2, a + segs + 1)]
    if pid == 10206:
        for y, ny in ((1, 1), (-1, -1)):
            c = len(v); v.append((0, y, 0)); n.append((0, ny, 0)); uv.append((.5, .5))
            for j in range(segs + 1):
                th = 2 * np.pi * j / segs
                v.append((0.5 * np.cos(th), y, 0.5 * np.sin(th))); n.append((0, ny, 0)); uv.append((.5 + .5 * np.cos(th), .5 + .5 * np.sin(th)))
            t += [(c, c + 1 + j, c + 2 + j) for j in range(segs)]
    return _tidy(v, n, uv, t)


def builtin_cube():
    f = [((0, 0, 1), (0, 1, 0)), ((0, 0, -1), (0, 1, 0)), ((1, 0, 0), (0, 1, 0)),
         ((-1, 0, 0), (0, 1, 0)), ((0, 1, 0), (0, 0, 1)), ((0, -1, 0), (0, 0, 1))]
    v, n, uv, t = [], [], [], []
    for nrm, up in f:
        nrm, up = np.array(nrm, float), np.array(up, float)
        side = np.cross(up, nrm)
        base = len(v)
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            v.append(0.5 * (nrm + a * side + b * up)); n.append(nrm); uv.append(((a + 1) / 2, (b + 1) / 2))
        t += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    return {"v": np.array(v, np.float32), "n": np.array(n, np.float32),
            "uv": np.array(uv, np.float32), "t0": np.array(t, np.int32)}


# Things we leave out on purpose (as the game does not draw them) and things the add-on cannot build yet.
# Anything else that fails to export is a PROBLEM and is reported to the user, never dropped silently.
TEXTURE_KEYS = ("_BaseMap", "_MainTex", "_BaseColorMap", "_BumpMap", "_NormalMap", "_MaskMap",
                "_BASE_COLOR_MAP", "_BUMP_MAP", "_GlassBaseMap")


def extra_maps(shader, num):
    """Pictures beyond the usual three that the add-on uses, by what the game's shader does with them."""
    keys = []
    if shader.endswith("Kefir_Solid"):
        if num.get("_Mode") in (1, 2): keys += ["_BlendNoise"]
        if num.get("_Mode") == 1: keys += ["_Layer1BaseMap", "_Layer1MaskMap", "_Layer1BumpMap"]
        if num.get("_SupportGrunge"): keys += ["_GrungeMap"]
        if num.get("_SupportEmission"): keys += ["_EmissionMap"]
    elif "Settlement_Blend" in shader: keys = ["_BlendNoise", "_AlphaNoise", "_Layer1BaseMap", "_Layer1MaskMap", "_Layer1BumpMap"]
    elif "Mask_Blend" in shader: keys = ["_Details_Mask"]
    elif "WindAnimated" in shader or "PropsBreakAnimation" in shader: keys = ["_EmissionMap"]
    elif "Settlement_Road" in shader or "City_Road" in shader:
        return {f"_Layer{i}{k}" for i in "01234RGBA" for k in ("BaseMap", "MaskMap", "BumpMap")} | {"_SplatMap", "_SplatMapNoiseMap", "_LayersMask"}
    elif "Decor_Transparent" in shader: keys = ["_DirtTex", "_GradientTex", "_SmoothnessMap"]
    elif "Glass_Interior" in shader: keys = ["_RoomAtlasMap", "_CurtainsBaseMap", "_GlassSmoothMap"]
    elif "Gradient_Linear" in shader: keys = ["_GradientTexture"]
    elif "Decal_MaskSwitch" in shader: keys = ["_DecalsAtlas"]
    elif "Kefir_Vehicle_Paint" in shader: keys = ["_PrintMap", "_Interior_Map", "_InteriorMap", "_NoisesMap"]
    return set(keys)
BY_DESIGN = ("hidden object", "disabled renderer", "shadow-only renderer", "blob shadow", "lower LOD copy",
             "mesh filled in at run time")
UNSUPPORTED = ("Light", "ParticleSystem", "ReflectionProbe", "Terrain", "SpriteRenderer", "TextMesh")


def collect(t, parent, active, nodes, renderers, lod_skip, skipped=None):
    """Walk a transform tree: nodes with local TRS, enabled mesh renderers, and LOD1+ renderers to skip.
    `skipped` gets (node, reason, detail) for everything that is left out."""
    if skipped is None:
        skipped = []
    go = t.m_GameObject.read()
    me = len(nodes)
    act = active and go.m_IsActive
    p, r, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
    nodes.append({"name": go.m_Name, "parent": parent,
                  "p": [p.x, p.y, p.z], "r": [r.x, r.y, r.z, r.w], "s": [s.x, s.y, s.z]})
    if act:
        lod = comp(go, "LODGroup")
        if lod is not None:
            levels = lod.read().m_LODs
            # Renderers shared by LOD0 and lower levels are drawn at LOD0: keep them (mark with "keep").
            for li, level in enumerate(levels):
                for entry in level.renderers:
                    try:
                        lod_skip.add(("keep", ref_key(entry.renderer)) if li == 0 else ref_key(entry.renderer))
                    except Exception:
                        pass
        for kind in UNSUPPORTED:
            if comp(go, kind) is not None:
                skipped.append((me, "not supported yet: " + kind, go.m_Name))
    skinned = False
    mr, mf = comp(go, "MeshRenderer"), comp(go, "MeshFilter")
    if mr is None or mf is None:
        mr = comp(go, "SkinnedMeshRenderer")
        skinned = mr is not None
    if mr is not None and (mf is not None or skinned):
        rd = mr.read()
        mesh = rd.m_Mesh if skinned else mf.read().m_Mesh
        if not act:
            skipped.append((me, "hidden object", go.m_Name))
        elif not rd.m_Enabled:
            skipped.append((me, "disabled renderer", go.m_Name))
        elif rd.m_CastShadows == 3:  # 3 = shadows only, never drawn
            skipped.append((me, "shadow-only renderer", go.m_Name))
        elif not mesh.m_PathID:
            skipped.append((me, "mesh filled in at run time", go.m_Name))
        else:
            try:
                renderers.append({"node": me, "self": ref_key(mr), "mesh": mesh_key(mesh), "skinned": skinned,
                                  "mats": [mat_key(m) for m in rd.m_Materials]})
            except Exception as error:
                skipped.append((me, "mesh missing from the game files", go.m_Name))
                print("skip renderer", go.m_Name, error, file=sys.stderr)
    for c in t.m_Children:
        try:
            collect(c.read(), me, act, nodes, renderers, lod_skip, skipped)
        except Exception as error:
            skipped.append((me, "child object unreadable", str(error)[:60]))
            print("missing child", error, file=sys.stderr)


def build_index(source, key):
    env, bundles = environment(source)
    scene_files = []
    for name in map_bundles(key):
        bundle = env.load_file(str(bundles / name))
        scene_files += [f for f in bundle.files.values() if hasattr(f, "objects")]
    nodes, renderers, lod_skip, skipped = [], [], set(), []

    def walk(t, parent, active):
        collect(t, parent, active, nodes, renderers, lod_skip, skipped)

    for f in scene_files:
        for obj in list(f.objects.values()):
            if obj.type.name in ("Transform", "RectTransform"):
                t = obj.read()
                if not (t.m_Father and t.m_Father.m_PathID):
                    walk(t, -1, True)
    lod_skip = {k for k in lod_skip if not isinstance(k[0], str) or k[0] != "keep"} - {k[1] for k in lod_skip if k[0] == "keep"}
    skipped += [(r["node"], "lower LOD copy", nodes[r["node"]]["name"]) for r in renderers if r["self"] in lod_skip]
    renderers = [r for r in renderers if r["self"] not in lod_skip]

    def helper(r):  # fake shadow blobs and shadow-only casters are not real geometry
        for k in r["mats"]:
            try:
                if k and re.search(r"BlobShadow|Shadowcaster", lookup(env, k).peek_name(), re.I):
                    return True
            except Exception:
                pass
        return False
    skipped += [(r["node"], "blob shadow", nodes[r["node"]]["name"]) for r in renderers if helper(r)]
    renderers = [r for r in renderers if not helper(r)]

    world = []
    for n in nodes:
        m = trs(n["p"], n["r"], n["s"])
        world.append(world[n["parent"]] @ m if n["parent"] >= 0 else m)

    bounds = {}
    for r in renderers:
        if r["mesh"] not in bounds and r["mesh"][0] == "builtin":
            bounds[r["mesh"]] = (np.zeros(3), np.array(BUILTIN_EXTENT[r["mesh"][1]], float), BUILTIN_MESHES[r["mesh"][1]])
        elif r["mesh"] not in bounds:
            mesh = env.find_file(r["mesh"][0]).objects[r["mesh"][1]].read()
            c, e = mesh.m_LocalAABB.m_Center, mesh.m_LocalAABB.m_Extent
            bounds[r["mesh"]] = (np.array([c.x, c.y, c.z]), np.array([e.x, e.y, e.z]), mesh.m_Name)
    lo, hi, kind = [], [], []
    for r in renderers:
        c, e, mesh_name = bounds[r["mesh"]]
        m = world[r["node"]]
        wc = m[:3, :3] @ c + m[:3, 3]
        we = np.abs(m[:3, :3]) @ e
        lo.append(wc - we)
        hi.append(wc + we)
        r["mesh_name"] = mesh_name
        name = nodes[r["node"]]["name"]
        if mesh_name.startswith("chunk(") or "terrain" in name.lower():
            kind.append(0)  # ground
        elif (2 * we).max() < CLUTTER_SIZE:
            kind.append(2)  # small clutter
        else:
            kind.append(1)  # buildings and props
    # Some ground cells carry a low-quality copy beside the full one; keep the best per cell.
    best = {}
    for r in renderers:
        if m := re.fullmatch(r"(chunk\(\d+,\d+\))_quality_(\d+)", r["mesh_name"]):
            best[m.group(1)] = max(best.get(m.group(1), 0), int(m.group(2)))
    keep = [not ((m := re.fullmatch(r"(chunk\(\d+,\d+\))_quality_(\d+)", r["mesh_name"]))
                 and int(m.group(2)) < best[m.group(1)]) for r in renderers]
    skipped += [(r["node"], "lower LOD copy", r["mesh_name"]) for r, k in zip(renderers, keep) if not k]
    renderers = [r for r, k in zip(renderers, keep) if k]
    lo, hi, kind = ([v for v, k in zip(values, keep) if k] for values in (lo, hi, kind))
    index = {"version": INDEX_VERSION, "nodes": nodes, "renderers": renderers,
             "lo": np.array(lo), "hi": np.array(hi), "kind": np.array(kind, np.int8),
             "skipped": summarize_skipped(skipped, world)}
    ground = index["kind"] == 0
    if ground.any():
        index["frame"] = [float(index["lo"][ground, 0].min()), float(index["lo"][ground, 2].min()),
                          float(index["hi"][ground, 0].max()), float(index["hi"][ground, 2].max())]
    else:
        c = (index["lo"] + index["hi"]) / 2
        index["frame"] = [*np.percentile(c[:, [0, 2]], 1, axis=0).tolist(), *np.percentile(c[:, [0, 2]], 99, axis=0).tolist()]
    return index, env, world


def summarize_skipped(skipped, world):
    """reason -> {"xz": positions, "names": object names (only for problems, kept small)}."""
    out = {}
    for node, reason, detail in skipped:
        e = out.setdefault(reason, {"xz": [], "names": []})
        e["xz"].append((world[node][0, 3], world[node][2, 3]))
        if reason not in BY_DESIGN:
            e["names"].append(detail)
    return {k: {"xz": np.array(v["xz"], np.float32), "names": v["names"]} for k, v in out.items()}


def area_report(index, rect):
    """Counts of what the game has inside the box but the export leaves out, split into by design / not supported / problems."""
    x0, z0, x1, z1 = select_rect(rect)
    report = {"problems": {}, "unsupported": {}, "by_design": {}, "samples": {}}
    for reason, e in index.get("skipped", {}).items():
        xz = e["xz"]
        inside = (xz[:, 0] >= x0) & (xz[:, 0] <= x1) & (xz[:, 1] >= z0) & (xz[:, 1] <= z1)
        n = int(inside.sum())
        if not n:
            continue
        group = "by_design" if reason in BY_DESIGN else "unsupported" if reason.startswith("not supported") else "problems"
        report[group][reason] = n
        if group == "problems":
            counts = {}
            for name, ok in zip(e["names"], inside):
                if ok:
                    counts[name] = counts.get(name, 0) + 1
            report["samples"][reason] = sorted(counts.items(), key=lambda kv: -kv[1])[:8]
    return report


def report_text(report, exported):
    lines = [f"{exported} objects exported."]
    if report["problems"]:
        lines.append("MISSING from this export (the game has them, the export could not build them):")
        for reason, n in report["problems"].items():
            top = ", ".join(f"{name} x{c}" for name, c in report["samples"].get(reason, []))
            lines.append(f"  {n} x {reason}: {top}")
    else:
        lines.append("Nothing is missing: every drawn object in the box was exported.")
    if report.get("flat"):
        lines.append("Look approximated (shader maps not built, shown as flat colour): " + ", ".join(
            f"{n} x {s}" for s, n in sorted(report["flat"].items(), key=lambda kv: -kv[1])))
    if report["unsupported"]:
        lines.append("Not built yet (the add-on has no support): " + ", ".join(
            f"{n} {r.split(': ', 1)[1]}" for r, n in report["unsupported"].items()))
    if report["by_design"]:
        lines.append("Left out on purpose (the game doesn't draw these): " + ", ".join(
            f"{n} {r}" for r, n in report["by_design"].items()))
    return "\n".join(lines)


HOUSES = {"00": "Trailer", "01": "Small house", "02": "Mansion"}
FENCES = {"1": "Metal and brick fence", "2": "Concrete fence", "3": "Hedge and plaster fence"}
PLOT_PREFAB = "Assets/Content/Generated/Plots/{0}/{0}_Runtime.prefab"


def prefab_tree(source, cache, store, path):
    """Nodes and renderers of one prefab (root at index 0), cached on disk per prefab."""
    target = cache_dir(cache, "_prefabs") / (safe(path.rsplit("/", 1)[-1]) + f"_{game_signature()}.pickle")
    if target.is_file():
        with target.open("rb") as f:
            return pickle.load(f)
    index = json.loads((paths.DATA / "index.json").read_text(encoding="utf-8"))
    item = next(i for i in index["items"] if i["path"] == path)
    env = store.env
    bundle = env.load_file(str(paths.BUNDLES / item["bundle"])) if not any(
        Path(k).name == item["bundle"] for k in env.files) else next(v for k, v in env.files.items() if Path(k).name == item["bundle"])
    hits = [v for f in list(bundle.files.values()) if (c := getattr(f, "container", None))
            for k, v in c.items() if k == path]
    root = next(h for h in hits if h.type.name == "GameObject").read()
    t = (comp(root, "Transform") or comp(root, "RectTransform")).read()
    nodes, renderers, lod_skip = [], [], set()
    collect(t, -1, True, nodes, renderers, lod_skip)
    nodes[0].update(p=[0, 0, 0], r=[0, 0, 0, 1])  # the plot spot supplies the placement
    renderers = [r for r in renderers if r["self"] not in lod_skip]
    for r in renderers:
        r["mesh_name"] = BUILTIN_MESHES[r["mesh"][1]] if r["mesh"][0] == "builtin" else lookup(env, r["mesh"]).peek_name()
    tree = {"nodes": nodes, "renderers": renderers}
    with target.open("wb") as f:
        pickle.dump(tree, f)
    return tree


def plot_spots(index):
    world = world_matrices(index["nodes"])
    return [{"id": i, "name": n["name"], "x": float(world[i][0, 3]), "z": float(world[i][2, 3])}
            for i, n in enumerate(index["nodes"]) if re.fullmatch(r"PlotSpot_\d+", n["name"])]


def cache_dir(cache, key):
    d = cache / "maps" / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def game_signature():
    """Changes whenever any game bundle changes, so cached indexes and exports from an older game build are rebuilt."""
    files = sorted(paths.BUNDLES.glob("*.bundle"))
    h = hashlib.sha1()
    for f in files:
        h.update(f"{f.name}:{f.stat().st_size}".encode())
    return f"{INDEX_VERSION}-{len(files)}-{h.hexdigest()[:12]}"


def load_index(source, cache, key):
    path = cache_dir(cache, key) / "index.pickle"
    if path.is_file():
        with path.open("rb") as f:
            index = pickle.load(f)
        if index.get("version") == INDEX_VERSION and index.get("signature") == game_signature():
            return index, None
    index, env, _ = build_index(source, key)
    index["signature"] = game_signature()
    tmp = path.with_suffix(".writing")
    with tmp.open("wb") as f:
        pickle.dump(index, f)
    tmp.replace(path)
    return index, env


def open_map(source, key):
    env, bundles = environment(source)
    for name in map_bundles(key):
        env.load_file(str(bundles / name))
    return env


def lookup(env, ref):
    return env.find_file(ref[0]).objects[ref[1]]


def safe(name):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:60]


def ref_name(ref, name):
    return f"{safe(name)}_{hashlib.sha1(f'{ref[0]}:{ref[1]}'.encode()).hexdigest()[:8]}"


class MapCache:
    """Meshes and textures are written once per map and shared by every export of it."""

    def __init__(self, source, cache, key):
        self.key = key
        self.root = cache_dir(cache, key)
        self.meshes = self.root / "meshes"
        self.textures = self.root / "textures"
        stamp = self.root / "game.sig"  # meshes/textures are named by game object ids: drop them when the game changed
        if not stamp.is_file() or stamp.read_text() != game_signature():
            import shutil
            shutil.rmtree(self.meshes, ignore_errors=True)
            shutil.rmtree(self.textures, ignore_errors=True)
            stamp.write_text(game_signature())
        self.meshes.mkdir(exist_ok=True)
        self.textures.mkdir(exist_ok=True)
        self.source = source
        self._env = None
        self.lock = threading.RLock()  # the warm-up thread and exports share one UnityPy environment
        self.mats = {}
        self.how = {}
        self.colors = {}

    @property
    def env(self):
        if self._env is None:
            self._env = open_map(self.source, self.key)
        return self._env

    def warm(self):
        """Open the map's bundles and every bundle they point at, so the first area export is quick."""
        with self.lock:
            env = self.env
            seen = set()
            for f in list(env.cabs.values()):
                for ext in getattr(f, 'externals', None) or []:
                    name = getattr(ext, 'path', None) or getattr(ext, 'name', None)
                    if name and name not in seen:
                        seen.add(name)
                        try: env.find_file(name)
                        except Exception: pass

    def mesh(self, ref, name):
        """Return the absolute npz path without the extension, as scene.json "mesh" wants it."""
        stem = self.meshes / ref_name(ref, name)
        path = stem.with_suffix(".npz")
        if not path.is_file() and ref[0] == "builtin":
            np.savez(path, **builtin_mesh(ref[1]))
        elif not path.is_file():
            from UnityPy.helpers.MeshHelper import MeshHandler
            m = lookup(self.env, ref).read()
            h = MeshHandler(m)
            h.process()
            nv = h.m_VertexCount
            arr = {"v": np.array(h.m_Vertices, np.float32).reshape(nv, -1)[:, :3]}
            if h.m_Normals is not None and len(h.m_Normals):
                arr["n"] = np.array(h.m_Normals, np.float32).reshape(nv, -1)[:, :3]
            if h.m_UV0 is not None and len(h.m_UV0):
                arr["uv"] = np.array(h.m_UV0, np.float32).reshape(nv, -1)[:, :2]
            for i in range(1, 6):  # further layouts: glow, dirt, car prints, road layers
                if (uv := getattr(h, f"m_UV{i}", None)) is not None and len(uv):
                    arr[f"uv{i}"] = np.array(uv, np.float32).reshape(nv, -1)[:, :2]
            if h.m_Colors is not None and len(h.m_Colors):  # where second layers and paint go
                c = np.array(h.m_Colors, np.float32).reshape(nv, -1)[:, :4]
                arr["vc"] = np.clip(c * (255 if c.max(initial=0) <= 1.0 else 1) + .5, 0, 255).astype(np.uint8)
            for i, t in enumerate(h.get_triangles()):
                arr[f"t{i}"] = np.array(t, np.int32).reshape(-1, 3)
            tmp = stem.with_name(stem.name + f".{os.getpid()}.npz")
            np.savez(tmp, **arr)
            tmp.replace(path)
        return str(stem)

    def texture(self, ptr):
        if not ptr or not ptr.m_PathID:
            return None
        try:
            obj = ptr.deref()
            ref = (obj.assets_file.name, obj.path_id)
            path = self.textures / (ref_name(ref, obj.peek_name()) + ".png")
            if str(path) not in self.how:
                picture = obj.read()
                self.how[str(path)] = picture_info(picture)
            if not path.is_file():
                image = picture.image
                tmp = path.with_name(path.stem + f".{os.getpid()}.png")
                image.save(tmp, compress_level=1)
                tmp.replace(path)
            return str(path)
        except Exception as error:
            print("texture", error, file=sys.stderr)
            return None

    def material(self, ref):
        """(name, dict) with absolute texture paths; names are made unique per material."""
        if ref is None:
            return "", None
        if ref not in self.mats:
            m = lookup(self.env, ref).read()
            name = ref_name(ref, m.m_Name)
            d = {"name": m.m_Name, "tex": {}, "col": {}}
            d.update(shader_info(m))
            floats, more = dict(m.m_SavedProperties.m_Floats), extra_maps(d.get("shader", ""), d["num"])
            for k, v in m.m_SavedProperties.m_TexEnvs:
                if k in TEXTURE_KEYS or k in more or re.fullmatch(r"_Layer[0-4]BaseMap|_SplatMap", k):
                    if (f := self.texture(v.m_Texture)):
                        d["tex"][k] = f
            # Shaders that name their maps differently: hand them to the add-on under the usual names.
            for want, alts in (("_BaseMap", ("_BASE_COLOR_MAP", "_GlassBaseMap")), ("_BumpMap", ("_BUMP_MAP",))):
                if want not in d["tex"]:
                    d["tex"][want] = next((d["tex"][a] for a in alts if a in d["tex"]), None) or d["tex"].get(want)
                    if d["tex"][want] is None:
                        del d["tex"][want]
            d["how"] = {k: self.how[f] for k, f in d["tex"].items() if f in self.how}
            d.setdefault("shader", "?")
            d["has_maps"] = sorted(k for k, v in m.m_SavedProperties.m_TexEnvs if v.m_Texture.m_PathID)
            if "_SplatMap" in d["tex"] and "_Layer0BaseMap" in d["tex"]:  # Kefir terrain: 5 ground layers mixed by a splat map
                world = floats.get("_SplatMapWorldSize", 1600.0)
                d["terrain"] = {"layers": [d["tex"].get(f"_Layer{i}BaseMap") for i in range(5)],
                                "tiling": [floats.get(f"_Layer{i}Tiling", 100.0) for i in range(5)],
                                "splat": d["tex"]["_SplatMap"], "world": world,
                                "origin": [-world / 2, -world / 2]}  # INFERENCE: splat centred on the world origin (matched against the overview)
            for k, v in m.m_SavedProperties.m_Colors:
                d["col"][k] = [v.r, v.g, v.b, v.a]
            if st := texture_st(m):
                d["st"] = st
            self.mats[ref] = (name, d)
        return self.mats[ref]

    def color(self, ref):
        """Average surface colour of a material, for the overview picture."""
        if ref not in self.colors:
            rgb = np.array([0.55, 0.55, 0.52])
            if ref is not None:
                try:
                    _, d = self.material(ref)
                    tint = d["col"].get("_BaseColor") or d["col"].get("_Color") or [1, 1, 1, 1]
                    base = next((d["tex"][k] for k in ("_BaseMap", "_MainTex", "_BaseColorMap") if k in d["tex"]), None)
                    if base:
                        from PIL import Image
                        with Image.open(base) as im:
                            rgb = np.asarray(im.convert("RGB").resize((1, 1), Image.BOX), float)[0, 0] / 255
                    rgb = np.clip(rgb * np.array(tint[:3]), 0, 1)
                except Exception as error:
                    print("colour", error, file=sys.stderr)
            self.colors[ref] = rgb
        return self.colors[ref]


def world_matrices(nodes):
    world = []
    for n in nodes:
        m = trs(n["p"], n["r"], n["s"])
        world.append(world[n["parent"]] @ m if n["parent"] >= 0 else m)
    return world


def render_overview(index, store, path, size=2048):
    x0, z0, x1, z1 = index["frame"]
    scale = size / max(x1 - x0, z1 - z0)
    height = np.full(size * size, -np.inf)
    color = np.zeros((size * size, 3))
    world = world_matrices(index["nodes"])
    sun = np.array([0.35, 0.85, 0.4]) / np.linalg.norm([0.35, 0.85, 0.4])
    rng = np.random.default_rng(1)
    lo, hi = index["lo"], index["hi"]
    for i, r in enumerate(index["renderers"]):
        if hi[i, 0] < x0 or lo[i, 0] > x1 or hi[i, 2] < z0 or lo[i, 2] > z1:
            continue
        stem = store.mesh(r["mesh"], r["mesh_name"])
        with np.load(stem + ".npz") as a:
            v = a["v"].astype(np.float64)
            subs = [a[k] for k in sorted((k for k in a.files if re.fullmatch(r"t\d+", k)), key=lambda k: int(k[1:]))]
        m = world[r["node"]]
        v = v @ m[:3, :3].T + m[:3, 3]
        for si, t in enumerate(subs):
            t = t[((t >= 0) & (t < len(v))).all(axis=1)]
            if not len(t):
                continue
            mats = r["mats"]
            rgb = store.color(mats[min(si, len(mats) - 1)] if mats else None)
            a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
            normal = np.cross(b - a, c - a)
            length = np.linalg.norm(normal, axis=1)
            ok = length > 1e-9
            a, b, c, normal, length = a[ok], b[ok], c[ok], normal[ok], length[ok]
            normal /= length[:, None]
            normal *= np.where(normal[:, 1:2] < 0, -1, 1)
            shade = 0.45 + 0.55 * np.clip(normal @ sun, 0, 1)
            # Projected area in pixels decides how many points sample each triangle.
            area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 2] - a[:, 2]) - (c[:, 0] - a[:, 0]) * (b[:, 2] - a[:, 2])) / 2 * scale * scale
            count = np.minimum(np.ceil(area * 2.5).astype(np.int64) + 1, 200000)
            for start in range(0, len(count), 200000):
                sl = slice(start, start + 200000)
                n = count[sl]
                tri = np.repeat(np.arange(len(n)), n)
                u, w = rng.random(len(tri)), rng.random(len(tri))
                flip = u + w > 1
                u[flip], w[flip] = 1 - u[flip], 1 - w[flip]
                aa, bb, cc = a[sl][tri], b[sl][tri], c[sl][tri]
                p = aa + (bb - aa) * u[:, None] + (cc - aa) * w[:, None]
                px = ((p[:, 0] - x0) * scale).astype(np.int64)
                py = ((z1 - p[:, 2]) * scale).astype(np.int64)
                inside = (px >= 0) & (px < size) & (py >= 0) & (py < size)
                idx = (py * size + px)[inside]
                h = p[inside, 1]
                col = rgb * shade[sl][tri][inside, None]
                order = np.argsort(h, kind="stable")
                idx, h, col = idx[order], h[order], col[order]
                up = h > height[idx]
                idx, h, col = idx[up], h[up], col[up]
                height[idx] = h  # sorted ascending, so the highest sample at a pixel is written last
                color[idx] = col
    empty = ~np.isfinite(height)
    color[empty] = [0.13, 0.15, 0.17]
    from PIL import Image, ImageFilter
    image = Image.fromarray((np.clip(color, 0, 1) ** (1 / 1.1) * 255).astype(np.uint8).reshape(size, size, 3))
    image = image.filter(ImageFilter.MedianFilter(3))
    tmp = path.with_name(path.stem + f".{os.getpid()}.png")
    image.save(tmp)
    tmp.replace(path)


GROUND_MARGIN = 10.0  # metres of ground kept around the box


def select_rect(rect, margin=0.0):
    return (min(rect[0], rect[2]) - margin, min(rect[1], rect[3]) - margin,
            max(rect[0], rect[2]) + margin, max(rect[1], rect[3]) + margin)


def crop_ground(stem, matrix, rect, target):
    """Keep only the ground triangles over the box, so big tiles don't spill far past the selection."""
    x0, z0, x1, z1 = rect
    with np.load(stem + ".npz") as a:
        arr = {k: a[k] for k in a.files}
    v = arr["v"].astype(np.float64) @ matrix[:3, :3].T + matrix[:3, 3]
    used = np.zeros(len(v), bool)
    for k in [k for k in arr if re.fullmatch(r"t\d+", k)]:
        t = arr[k]
        t = t[((t >= 0) & (t < len(v))).all(axis=1)]
        c = v[t].mean(axis=1)
        arr[k] = t[(c[:, 0] >= x0) & (c[:, 0] <= x1) & (c[:, 2] >= z0) & (c[:, 2] <= z1)]
        used[arr[k].ravel()] = True
    # Drop unused vertices and renumber.
    new_index = np.cumsum(used) - 1
    for k in list(arr):
        if re.fullmatch(r"t\d+", k):
            arr[k] = new_index[arr[k]].astype(np.int32)
        elif k in ("v", "n", "uv", "uv1", "uv2", "uv3", "uv4", "uv5", "vc"):
            arr[k] = arr[k][used]
    np.savez(str(target) + ".npz", **arr)
    return str(target)


def select(index, rect, ground=True, props=True, clutter=True):
    x0, z0, x1, z1 = min(rect[0], rect[2]), min(rect[1], rect[3]), max(rect[0], rect[2]), max(rect[1], rect[3])
    lo, hi, kind = index["lo"], index["hi"], index["kind"]
    centre = (lo + hi) / 2
    inside = (centre[:, 0] >= x0) & (centre[:, 0] <= x1) & (centre[:, 2] >= z0) & (centre[:, 2] <= z1)
    touches = (hi[:, 0] >= x0) & (lo[:, 0] <= x1) & (hi[:, 2] >= z0) & (lo[:, 2] <= z1)
    wanted = np.where(kind == 0, touches & ground, inside & np.where(kind == 1, props, clutter))
    return np.flatnonzero(wanted)


STORES = {}


def store_for(source, cache, key):
    if (cache, key) not in STORES:
        STORES[(cache, key)] = MapCache(source, cache, key)
    return STORES[(cache, key)]


def boxes(index, path):
    """Compact per-object boxes so the app can count a selection live while dragging."""
    lo, hi, kind = index["lo"], index["hi"], index["kind"]
    rows = np.c_[lo[:, 0], lo[:, 2], hi[:, 0], hi[:, 2], kind].round(2).tolist()
    tmp = path.with_suffix(".writing")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    tmp.replace(path)


def overview(source, cache, key):
    index, _ = load_index(source, cache, key)
    picture = cache_dir(cache, key) / "overview.png"
    box_file = cache_dir(cache, key) / "boxes.json"
    if not picture.is_file():
        render_overview(index, store_for(source, cache, key), picture)
    if not box_file.is_file():
        boxes(index, box_file)
    store = store_for(source, cache, key)
    threading.Thread(target=store.warm, daemon=True).start()  # while the user drags a box
    return {"overview": str(picture), "boxes": str(box_file), "frame": index["frame"], "plots": plot_spots(index),
            "houses": HOUSES, "fences": FENCES}


def map_list(source, cache):
    out = []
    for key, info in MAPS.items():
        if map_bundles(key):  # only maps this game version has
            out.append({"key": key, "label": info["label"]})
    return {"maps": out}


def area(source, cache, job):
    index, _ = load_index(source, cache, job["map"])
    chosen = select(index, job["rect"], job.get("ground", True), job.get("props", True), job.get("clutter", True))
    kind = index["kind"][chosen]
    return {"ground": int((kind == 0).sum()), "props": int((kind == 1).sum()), "clutter": int((kind == 2).sum()),
            "unique": len({index["renderers"][i]["mesh"] for i in chosen})}


def export(source, cache, job, folder):
    key = job["map"]
    index, _ = load_index(source, cache, key)
    store = store_for(source, cache, key)
    with store.lock:
        return _export(source, cache, job, folder, key, index, store)


def _export(source, cache, job, folder, key, index, store):
    chosen = select(index, job["rect"], job.get("ground", True), job.get("props", True), job.get("clutter", True))
    nodes = index["nodes"]
    keep = set()
    for i in chosen:
        n = index["renderers"][i]["node"]
        while n >= 0 and n not in keep:
            keep.add(n)
            n = nodes[n]["parent"]
    # Houses and fences chosen for plot spots inside the box.
    x0, z0, x1, z1 = select_rect(job["rect"])
    placed = []
    spots = {p["id"]: p for p in plot_spots(index)}
    for spot, choice in (job.get("plots") or {}).items():
        p = spots.get(int(spot))
        if p is None or not (x0 <= p["x"] <= x1 and z0 <= p["z"] <= z1):
            continue
        for kind, prefix in (("house", "playerhousebase_"), ("fence", "compound_wall_")):
            if choice.get(kind):
                placed.append((int(spot), prefix + choice[kind]))
        n = int(spot)
        while n >= 0 and n not in keep:
            keep.add(n)
            n = nodes[n]["parent"]
    if not len(chosen) and not placed:
        raise ValueError("Nothing is inside that box. Drag a bigger area or tick more object types.")
    order = sorted(keep)
    remap = {old: new for new, old in enumerate(order)}
    out = [{"name": nodes[o]["name"], "id": new, "parent": remap.get(nodes[o]["parent"], -1), "active": True,
            "p": nodes[o]["p"], "r": nodes[o]["r"], "s": nodes[o]["s"]} for new, o in enumerate(order)]
    mats = {}
    folder.mkdir(parents=True, exist_ok=True)
    world = world_matrices(nodes)
    x0, z0, x1, z1 = select_rect(job["rect"], margin=GROUND_MARGIN)
    for i in chosen:
        r = index["renderers"][i]
        node = out[remap[r["node"]]]
        node["mesh"] = store.mesh(r["mesh"], r["mesh_name"])
        if index["kind"][i] == 0:
            node["mesh"] = crop_ground(node["mesh"], world[r["node"]], (x0, z0, x1, z1), folder / f"ground_{i}")
        names = []
        for ref in r["mats"]:
            name, d = store.material(ref)
            if d is not None:
                mats[name] = dict(d, name=name)
            names.append(name)
        node["mats"] = names
    for spot, name in placed:
        tree = prefab_tree(source, cache, store, PLOT_PREFAB.format(name))
        base = len(out)
        for j, n in enumerate(tree["nodes"]):
            out.append({"name": n["name"], "id": base + j, "active": True, "p": n["p"], "r": n["r"], "s": n["s"],
                        "parent": remap[spot] if n["parent"] < 0 else base + n["parent"]})
        for r in tree["renderers"]:
            node = out[base + r["node"]]
            node["mesh"] = store.mesh(r["mesh"], r["mesh_name"])
            names = []
            for ref in r["mats"]:
                name_, d = store.material(ref)
                if d is not None:
                    mats[name_] = dict(d, name=name_)
                names.append(name_)
            node["mats"] = names
    report = area_report(index, job["rect"])
    flat = {}  # objects whose material has texture maps we don't build: they export as flat colour
    for node in out:
        for mn in node.get("mats", []):
            d = mats.get(mn)
            if d and d.get("has_maps") and not d["tex"].get("_BaseMap") and not d.get("terrain") and not re.search(r"glass|water|decal|light|solid|gradient", d["shader"] + d["name"], re.I):
                flat[d["shader"]] = flat.get(d["shader"], 0) + 1
    report["flat"] = flat
    text = report_text(report, len(chosen))
    (folder / "report.txt").write_text(text, encoding="utf-8")
    print(text, file=sys.stderr)
    tmp = folder / "scene.json.writing"
    tmp.write_text(json.dumps({"nodes": out, "mats": mats, "map": key, "rect": job["rect"],
                               "report": {"text": text, "missing": sum(report["problems"].values())}}), encoding="utf-8")
    tmp.replace(folder / "scene.json")
    return len(chosen)


if __name__ == "__main__":
    import time
    cache = Path(sys.argv[1]).resolve()
    for key in sys.argv[2:] or MAPS:
        t = time.time()
        index, _ = load_index(HERE, cache, key)
        print(key, "index", f"{time.time() - t:.1f}s", "renderers", len(index["renderers"]), "frame", np.round(index["frame"]))
        t = time.time()
        render_overview(index, MapCache(HERE, cache, key), cache_dir(cache, key) / "overview.png")
        print(key, "overview", f"{time.time() - t:.1f}s")
