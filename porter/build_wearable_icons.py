"""Build the desktop wearables icon pack from the user's Rob Run bundles."""
from collections import Counter
import hashlib
import io
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

import numpy as np
from PIL import Image
import UnityPy
from UnityPy.helpers.MeshHelper import MeshHandler


SIZE = 96
BASE_TEXTURES = ("_BaseMap", "_MainTex", "_BaseColorMap")


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pack_name(part_id):
    return hashlib.sha256(part_id.encode()).hexdigest()[:16] + ".png"


def fit_icon(image):
    image = image.convert("RGBA")
    bounds = image.getbbox()
    if not bounds:
        return None
    image = image.crop(bounds)
    image.thumbnail((SIZE - 8, SIZE - 8), Image.Resampling.LANCZOS)
    icon = Image.new("RGBA", (SIZE, SIZE))
    icon.alpha_composite(image, ((SIZE - image.width) // 2, (SIZE - image.height) // 2))
    return icon


def first(items):
    return items[0] if isinstance(items, list) and items else items


def resolve(owner, ptr, files):
    if not ptr or not ptr.get("m_PathID"):
        return None
    if ptr["m_FileID"]:
        cab = Path(owner.externals[ptr["m_FileID"] - 1].path).name.lower()
        owner = files.get(cab)
    return owner.objects.get(ptr["m_PathID"]) if owner else None


def material(obj, texture_cache, slot):
    fallback = [0.62, 0.39, 0.28] if slot == "head" else [0.46, 0.57, 0.64]
    if not obj:
        return None, np.array(fallback), False
    prop = obj.read().m_SavedProperties
    colors = {key: [c.r, c.g, c.b] for key, c in prop.m_Colors}
    textures = dict(prop.m_TexEnvs)
    image = None
    for key in BASE_TEXTURES:
        if key in textures and textures[key].m_Texture.m_PathID:
            p = textures[key].m_Texture
            tex = p.deref()
            identifier = (tex.assets_file.name, tex.path_id)
            if identifier not in texture_cache:
                im = tex.read().image.convert("RGBA")
                im.thumbnail((300, 300), Image.Resampling.LANCZOS)
                texture_cache[identifier] = np.asarray(im)
            image = texture_cache[identifier]
            break
    hair = [value for key, value in colors.items() if key.startswith("_HairColor")]
    tint = np.mean(hair, axis=0) * 1.65 if hair else colors.get("_BaseColor", colors.get("_Color", fallback))
    return image, np.clip(tint, 0, 1), bool(hair)


def rasterize(mesh, surfaces, slot):
    vertices = np.asarray(mesh.m_Vertices)[:, :3]
    angle = np.radians(22 if slot in ("bag", "hair") else 12)
    if slot == "bag":
        angle += np.pi
    c, s = np.cos(angle), np.sin(angle)
    ax = np.radians(12 if slot == "hair" else 4)
    cy, sy = np.cos(ax), np.sin(ax)
    points = vertices @ np.array([[c, s*sy, -s*cy], [0, cy, sy], [s, -c*sy, c*cy]])
    lo, hi = points.min(0), points.max(0)
    points[:, :2] = ((points[:, :2] - (lo + hi)[:2] * 0.5) *
                     ((SIZE - 11) / max(*(hi - lo)[:2], 1e-6))) * [1, -1] + SIZE / 2
    uv = np.asarray(mesh.m_UV0)[:, :2] if mesh.m_UV0 is not None and len(mesh.m_UV0) else np.zeros((len(points), 2))
    normals = np.asarray(mesh.m_Normals)[:, :3] if mesh.m_Normals is not None and len(mesh.m_Normals) else None
    frame = np.zeros((SIZE * SIZE, 4), dtype=np.uint8)
    depth = np.full(SIZE * SIZE, -np.inf)
    for group, faces in enumerate(mesh.get_triangles()):
        if not len(faces):
            continue
        image, tint, hair = surfaces[min(group, len(surfaces) - 1)]
        faces = np.asarray(faces)
        p = points[faces]
        start = np.clip(np.floor(p[:, :, :2].min(axis=1)).astype(int), 0, SIZE - 1)
        stop = np.clip(np.ceil(p[:, :, :2].max(axis=1)).astype(int), 0, SIZE - 1)
        # Generate only the pixels in each triangle's screen-space bounding box.
        width, height = (stop - start + 1).T
        area = width * height
        ids = np.repeat(np.arange(len(faces)), area)
        if not len(ids):
            continue
        offset = np.arange(len(ids)) - np.repeat(np.cumsum(area) - area, area)
        x = start[ids, 0] + offset % width[ids]
        y = start[ids, 1] + offset // width[ids]
        v0, v1, v2 = p.transpose(1, 0, 2)
        e1, e2 = v1 - v0, v2 - v0
        det = (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])[ids]
        dx, dy = x + 0.5 - v0[ids, 0], y + 0.5 - v0[ids, 1]
        inv = np.divide(1, det, out=np.zeros_like(det), where=np.abs(det) > 1e-8)
        u = (dx * e2[ids, 1] - dy * e2[ids, 0]) * inv
        v = (dy * e1[ids, 0] - dx * e1[ids, 1]) * inv
        hit = (inv != 0) & (u >= 0) & (v >= 0) & (u + v <= 1)
        ids, u, v = ids[hit], u[hit], v[hit]
        pix = (y * SIZE + x)[hit]
        z = v0[ids, 2] + u * e1[ids, 2] + v * e2[ids, 2]
        weight = np.c_[1 - u - v, u, v]
        if image is not None:
            tex = np.einsum("ni,nij->nj", weight, uv[faces[ids]])
            iy = np.floor((1 - tex[:, 1]) * image.shape[0]).astype(int) % image.shape[0]
            ix = np.floor(tex[:, 0] * image.shape[1]).astype(int) % image.shape[1]
            texel = image[iy, ix]
            rgb = texel[:, :3].astype(float)
            if hair:
                rgb = rgb.mean(axis=1, keepdims=True) * tint
            opacity = texel[:, 3] if slot in ("hair", "beard", "mask") else np.full(len(z), 255)
        else:
            rgb = np.broadcast_to(tint * 255, (len(z), 3))
            opacity = np.full(len(z), 255)
        visible = (opacity >= 64) & (z > depth[pix])
        indices = np.flatnonzero(visible)
        if not len(indices):
            continue
        sorted_hits = indices[np.lexsort((-z[indices], pix[indices]))]
        _, starts = np.unique(pix[sorted_hits], return_index=True)
        winners = sorted_hits[starts]
        if normals is not None:
            normal = np.einsum("ni,nij->nj", weight[winners], normals[faces[ids[winners]]])
            light = np.abs(normal @ np.array([-0.38, 0.64, -0.65 if slot == "bag" else 0.65]))
        else:
            light = 0.6
        shade = 0.61 + 0.42 * np.broadcast_to(light, (len(winners),))
        frame[pix[winners], :3] = np.clip(rgb[winners] * shade[:, None], 0, 255)
        frame[pix[winners], 3] = 255
        depth[pix[winners]] = z[winners]
    return Image.fromarray(frame.reshape(SIZE, SIZE, 4))


def render(part, files, textures):
    def find(pid):
        cab, path = pid.rsplit(":", 1)
        return files[cab.lower()].objects[int(path)]

    desc = find(part["id"])
    tree = desc.read_typetree()
    mesh = resolve(desc.assets_file, first(tree.get("Lods")), files)
    if not mesh:
        return None
    mat_desc = find(part["mat_id"]) if part.get("mat_id") else desc
    mat = mat_desc.read_typetree() if mat_desc != desc else tree
    pointers = mat.get("Materials") or [mat.get("Material") or mat.get("BagMaterial")]
    mats = [resolve(mat_desc.assets_file, pointer, files) for pointer in pointers]
    if part["slot"] == "beard" and not any(mats):
        style = re.sub(r"^beard_|_head_\d+$", "", part["name"])
        mats = sorted((obj for obj in desc.assets_file.objects.values()
                       if obj.type.name == "Material" and obj.peek_name().startswith("m_beard_" + style + "_")),
                      key=lambda obj: obj.peek_name()) or [None]
    surfaces = [material(obj, textures, part["slot"]) for obj in mats]
    handler = MeshHandler(mesh.read())
    handler.process()
    return fit_icon(rasterize(handler, surfaces, part["slot"]))


def main(target):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import paths
    bundles, source = paths.BUNDLES, paths.DATA
    deps = load_json(source / "index.json")["deps"]
    parts = {(part["slot"], part["gender"], part["name"]): part for part in reversed(load_json(source / "parts.json"))
             if part.get("id") and part["slot"] != "other" and part["name"] != "no_keychain"}
    sprite_bundles = ("ui-skincenter-icons_assets_mask.bundle", "ui-skincenter-icons_assets_keychain.bundle")
    sprites = {}
    for bundle in (b for b in sprite_bundles if b in deps):  # renamed in newer game builds: drawn instead
        env = UnityPy.load(*(str(bundles / dep) for dep in deps[bundle]))
        for obj in env.objects:
            if obj.type.name == "Sprite":
                sprites[obj.peek_name()] = fit_icon(obj.read().image)

    missing = [part for part in parts.values() if not sprites.get(part["name"])]
    needed = {dep for part in missing for dep in deps.get(part["bundle"], [part["bundle"]])}
    env = UnityPy.load(*(str(bundles / dep) for dep in sorted(needed)))
    files = {name.lower(): file for bundle in env.files.values() for name, file in getattr(bundle, "files", {}).items()}
    textures, counts, failures = {}, Counter(), []
    with ZipFile(target, "w") as archive:
        for part in sorted(parts.values(), key=lambda p: (p["slot"], p["name"])):
            try:
                icon = sprites.get(part["name"])
                if icon:
                    method = "original sprite"
                else:
                    method = "model thumbnail"
                    icon = render(part, files, textures)
                if not icon:
                    raise ValueError("no image")
                encoded = io.BytesIO()
                icon.save(encoded, format="PNG", optimize=True)
                archive.writestr(pack_name(part["id"]), encoded.getvalue())
                counts[method] += 1
            except Exception as error:
                failures.append((part["slot"], part["name"], str(error)))
        archive.writestr("build-report.json", json.dumps({"counts": counts, "missing": failures}, indent=2))
    print(dict(counts), "missing:", failures, flush=True)


if __name__ == "__main__":
    # usage: build_wearable_icons.py --out <zip>   (bundles and catalogs from paths.py)
    main(Path(sys.argv[sys.argv.index("--out") + 1]))
