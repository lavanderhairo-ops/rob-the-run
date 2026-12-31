"""Skin colours and tattoos of a character: the lists for the app, the tattoo sheet, and the pictures for the app's preview.

How the game does it (read from its character shader): the skin colour multiplies the skin; the tattoos are one ink sheet per
gender that multiplies the skin after that, laid on with its own texture layout (the third UV set of every head and body).
The sheet's alpha holds the number of the tattoo times 8. The game shows 1 up to the number unlocked; here any can be picked.
"""
import os
from pathlib import Path

import numpy as np
from PIL import Image

import paths

# key, name, the picker's colour, what the skin is multiplied with (sRGB). The game keeps them as two sets of six.
SKINS = [
    ("standard1", "Skin 1", "F5DBC2", (.9333, .8980, .8275)), ("standard2", "Skin 2", "E9C5A3", (.9137, .8824, .8039)),
    ("standard3", "Skin 3", "CEA481", (.8902, .8471, .7647)), ("standard4", "Skin 4", "B58665", (.8500, .8181, .7225)),
    ("standard5", "Skin 5", "9F745A", (.8392, .7765, .6784)), ("standard6", "Skin 6", "926B53", (.7500, .7098, .6375)),
    ("afro1", "Skin 7", "926E56", (.5804, .5373, .4510)), ("afro2", "Skin 8", "846F55", (.5686, .5490, .5176)),
    ("afro3", "Skin 9", "7F6351", (.5176, .4706, .3882)), ("afro4", "Skin 10", "695B4D", (.5451, .5020, .4235)),
    ("afro5", "Skin 11", "5C503F", (.4745, .4196, .3333)), ("afro6", "Skin 12", "565350", (.4039, .4157, .4196))]
# number on the sheet: (name, the game's picture of it)
TATTOOS = {
    19: ("Crown, chest", "Tattoo_Crown"), 5: ("Eagle, right chest", "Tattoo_Eagle"), 8: ("Eagle, left chest", "Tattoo_Eagle"),
    3: ("Laughing mask, belly", "Tattoo_Funny_mask"), 6: ("Crying mask, belly", "Tattoo_Sad_mask"),
    10: ("Trust no one, belly", "Tattoo_Trust_No_One"), 14: ("Against all odds, back", "Tattoo_Back"), 23: ("Pistols, lower back", "Tattoo_Pistols"),
    1: ("One life, right arm", "Tattoo_One_life"), 13: ("Love and death, left arm", "Tattoo_Love_and_death"),
    12: ("Scorpion, right forearm", "Tattoo_Scorpion"), 4: ("Crime, left forearm", "Tattoo_Crime"), 2: ("Fearless, forearms", "Tattoo_Fearless_1"),
    7: ("Flames, left wrist", "Tattoo_Fire"), 21: ("Life's a game, right hand", "Tattoo_Luck"), 17: ("Diamond, left hand", "Tattoo_Diamond"),
    15: ("Bank, right leg", "Tattoo_Bank"), 9: ("Burning heart, left leg", "Tattoo_Roses"), 11: ("No risk no glory, shins", "Tattoo_No_risk"),
    16: ("Barbed wire, neck", "Tattoo_Thorn"), 18: ("O.G., face", "Tattoo_OG"), 20: ("Freedom, side of head", "Tattoo_Temple"),
    22: ("Dollar eye, back of head", "Tattoo_S")}
HEAD = {16, 18, 20, 22}  # some heads also reach into body tattoos on the sheet with parts that are not meant to show them
HEAD_ONLY = {18, 20, 22}
ICONS = "953d8d3febfb325b36ed2d72185fc780.bundle"
# Makeup (women) and marks (everyone). FACT: the makeup picture holds masks: green = lips, blue = eyes, alpha = how much shows; the game
# colours them. A mark is a normal picture with alpha, plus bumps. Both lie over the skin in the head's own layout, makeup on top.
MAKEUP = range(1, 18)
MARKS = range(1, 15)
LIPS = [((.4863, .3216, .3020), "B38177"), ((.4235, .2275, .2471), "9E6065"), ((.2902, .1020, .1922), "6D2D49"),
        ((.5059, .2275, .1961), "783B35"), ((.4078, .1137, .1451), "53171E"), ((.0588, .0431, .0549), "302D32")]
EYES = [((.2863, .1725, .1490), "805247"), ((.2039, .1255, .0863), "64412F"), ((.2667, .1020, .1647), "80384F"),
        ((.1843, .0863, .1765), "64355B"), ((.1098, .0471, .1176), "462344"), ((.0392, .0353, .0549), "211E26")]
MAKEUP_BUNDLE = "a68b90d64bbf1e4363c29ac9683a4868.bundle"
MARK_BUNDLE = "character-marks_assets_all.bundle"
FACE_ICONS = {  # kind: (bundle, name of the game's picture, first number)
    "makeup": ("d201da805db1903473cadf6fd607f485.bundle", "f_makeup_{}", MAKEUP),
    "mark": ("aea8a5e548f6b7b8a9e6256bb7daab4a.bundle", "scar_{:02}", MARKS)}


def options(cache):
    """The lists for the app. The tattoos keep their names when a game update moves the pictures."""
    folder = Path(cache) / "tattoo-icons"
    try:
        if not (folder / ".complete").is_file():
            folder.mkdir(parents=True, exist_ok=True)
            _icons(folder)
            (folder / ".complete").touch()
    except Exception as error:
        import sys
        print("tattoo pictures not read:", error, file=sys.stderr, flush=True)
    icon = lambda k: str(folder / f"{k}.png") if (folder / f"{k}.png").is_file() else None
    face = Path(cache) / "face-icons"
    try:
        if not (face / ".complete").is_file():
            face.mkdir(parents=True, exist_ok=True)
            for kind in FACE_ICONS:
                _face_icons(kind, face)
            (face / ".complete").touch()
    except Exception as error:
        import sys
        print("makeup and mark pictures not read:", error, file=sys.stderr, flush=True)
    picture = lambda k: str(face / f"{k}.png") if (face / f"{k}.png").is_file() else None
    paints = lambda rows: [{"key": str(i), "label": f"Color {i + 1}", "color": "#" + c} for i, (_, c) in enumerate(rows)]
    return {"skins": [{"key": k, "label": n, "color": "#" + c} for k, n, c, _ in SKINS],
            "tattoos": [{"key": str(k), "label": n, "icon": icon(k)} for k, (n, _) in TATTOOS.items()],
            "makeup": [{"key": str(k), "label": f"Makeup {k}", "icon": picture(f"makeup_{k}")} for k in MAKEUP],
            "marks": [{"key": str(k), "label": f"Scar {k:02}", "icon": picture(f"mark_{k}")} for k in MARKS],
            "lips": paints(LIPS), "eyes": paints(EYES)}


def _icons(folder):
    import json
    import UnityPy
    env = UnityPy.load(str(paths.BUNDLES / ICONS))
    atlas = next(o for o in env.objects if o.type.name == "SpriteAtlas")
    sheet = next(o for o in env.objects if o.type.name == "Texture2D").read().image.convert("RGBA")
    cabs = json.loads(paths.cabmap_path().read_text(encoding="utf-8"))
    cab = os.path.basename(atlas.assets_file.externals[0].path).lower()
    key = lambda k: (*(k[0][f"data[{i}]"] for i in range(4)), k[1])
    places = {key(k): v["textureRect"] for k, v in atlas.read_typetree()["m_RenderDataMap"]}
    wanted = {}
    for k, (_, name) in TATTOOS.items():
        wanted.setdefault(name, []).append(k)
    for o in UnityPy.load(str(paths.BUNDLES / cabs[cab])).objects:
        if o.type.name == "Sprite" and o.peek_name() in wanted:
            r = places[key(o.read_typetree()["m_RenderDataKey"])]
            h = sheet.height
            image = sheet.crop((round(r["x"]), h - round(r["y"] + r["height"]), round(r["x"] + r["width"]), h - round(r["y"])))
            image.thumbnail((128, 128))
            for k in wanted[o.peek_name()]:
                image.save(folder / f"{k}.png")


def _face_icons(kind, folder):
    """The game's menu pictures of makeup or marks."""
    import json
    import UnityPy
    bundle, name, numbers = FACE_ICONS[kind]
    cabs = json.loads(paths.cabmap_path().read_text(encoding="utf-8"))
    env = UnityPy.load(str(paths.BUNDLES / bundle))
    names = {name.format(k): k for k in numbers}
    sprites = [o for o in env.objects if o.type.name == "Sprite" and o.peek_name() in names]
    for cab in {os.path.basename(e.path).lower() for o in sprites for e in o.assets_file.externals}:
        if cab in cabs:  # the sheets the pictures are on
            env.load_file(str(paths.BUNDLES / cabs[cab]))
    for o in sprites:
        image = o.read().image.convert("RGBA")
        image.thumbnail((128, 128))
        image.save(folder / f"{kind}_{names[o.peek_name()]}.png")


def face_choice(job):
    """What is painted on the face -> dict with 'makeup', 'lips', 'eyes', 'mark', or None."""
    def number(key, allowed, missing=None):
        v = job.get(key)
        if v is None:
            return missing
        if int(v) not in allowed:
            raise ValueError(f"Unknown {key} '{v}'.")
        return int(v)
    out = {"mark": number("mark", MARKS), "makeup": number("makeup", MAKEUP) if job.get("gender") == "f" else None,
           "lips": number("lips", range(len(LIPS)), 0), "eyes": number("eyes", range(len(EYES)), 0)}
    return out if out["mark"] or out["makeup"] else None


def _texture(bundle, name, kept):
    """One of the game's pictures by name; the app's preview keeps a copy."""
    file = kept / (name + ".png") if kept else None
    if file and file.is_file():
        return Image.open(file).convert("RGBA")
    import UnityPy
    if not (paths.BUNDLES / bundle).is_file():
        raise ValueError("The makeup and marks were not found in this version of the game.")
    o = next((o for o in UnityPy.load(str(paths.BUNDLES / bundle)).objects if o.type.name == "Texture2D" and o.peek_name() == name), None)
    if o is None:
        raise ValueError("The makeup and marks were not found in this version of the game.")
    image = o.read().image.convert("RGBA")
    if file:
        temp = file.with_suffix(f".{os.getpid()}.writing")
        image.save(temp, format="PNG", compress_level=1)
        temp.replace(file)
    return image


def save_face(face, folder, kept=None):
    """Marks and makeup as one see-through picture over the head -> scene entry {'paint': file, 'normal': file, 'blind': bool}."""
    size, out = 1024, {}
    rgb, alpha = np.zeros((size, size, 3), np.float32), np.zeros((size, size, 1), np.float32)
    big = lambda im: np.asarray(im.resize((size, size), Image.BICUBIC), np.float32) / 255
    if face["mark"]:
        px = big(_texture(MARK_BUNDLE, f"scar{face['mark']:02}_BaseMap", kept))
        rgb, alpha = linear(px[..., :3]), px[..., 3:]
        out["blind"] = face["mark"] == 6  # this one goes over an eye, and the eye is gone
        if not kept:
            n = big(_texture(MARK_BUNDLE, f"scar{face['mark']:02}_Normal", None))
            x, y = n[..., 0] * n[..., 3], n[..., 1]
            z = np.sqrt(np.clip(1 - (x * 2 - 1) ** 2 - (y * 2 - 1) ** 2, 0, 1)) * .5 + .5
            out["normal"] = "face_normal.png"
            Image.fromarray((np.dstack([x, y, z, alpha[..., 0]]) * 255 + .5).astype(np.uint8)).save(Path(folder) / out["normal"], compress_level=1)
    if face["makeup"]:
        px = big(_texture(MAKEUP_BUNDLE, f"f_makeup_{face['makeup']:02}", kept))
        m = linear(px[..., :3])
        lips, eyes = (linear(np.array(c[i][0], np.float32)) for c, i in ((LIPS, face["lips"]), (EYES, face["eyes"])))
        color = m[..., 1:2] * lips + m[..., 2:3] * eyes
        a = px[..., 3:] * np.where(m[..., :1] > m[..., 1:].max(-1, keepdims=True), 0, 1)  # red: a ring on the eyeballs, which are not part of the skin
        total = a + alpha * (1 - a)
        rgb = (color * a + rgb * alpha * (1 - a)) / np.maximum(total, 1e-6)
        alpha = total
    # give the empty parts the colour next to them, or edges turn dark where the picture is enlarged
    def blur(v, r=6):
        for axis in (0, 1):
            total = np.cumsum(np.pad(v.astype(np.float64), [(r + 1, r) if k == axis else (0, 0) for k in (0, 1)], mode="edge"), axis=axis)
            n = v.shape[axis]
            v = (np.take(total, np.arange(n) + 2 * r + 1, axis) - np.take(total, np.arange(n), axis)) / (2 * r + 1)
        return np.maximum(v, 0)
    weight = blur(alpha[..., 0])
    near = np.dstack([blur(rgb[..., i] * alpha[..., 0]) for i in range(3)]) / np.maximum(weight, 1e-6)[..., None]
    rgb = np.where(alpha > .02, rgb, near)
    srgb = np.where(rgb <= .0031308, rgb * 12.92, 1.055 * np.maximum(rgb, 1e-9) ** (1 / 2.4) - .055)
    out["paint"] = "face_paint.png"
    Image.fromarray((np.clip(np.dstack([srgb, alpha]), 0, 1) * 255 + .5).astype(np.uint8)).save(Path(folder) / out["paint"], compress_level=1)
    return out


def chosen(job):
    """(skin colour or None, set of tattoo numbers) of a character job."""
    skin = next((list(c) for k, _, _, c in SKINS if k == job.get("skin")), None)
    if job.get("skin") and skin is None:
        raise ValueError(f"Unknown skin color '{job['skin']}'.")
    return skin, {int(k) for k in job.get("tattoos") or []} & set(TATTOOS)


def sheet_texture(gender, parts, find_file):
    """The game's ink sheet, found through the material of its tattooed body, so a game update can move it."""
    def follow(file, ptr):
        if ptr["m_FileID"]:
            file = find_file(os.path.basename(file.externals[ptr["m_FileID"] - 1].path).lower())
        return file.objects[ptr["m_PathID"]]
    part = next((p for p in parts.values() if p["name"] == f"{gender}_tattoo_body"), None)
    if part is None:
        raise ValueError("The tattoos were not found in this version of the game.")
    cab, path = part["id"].rsplit(":", 1)
    file = find_file(cab.lower())
    material = follow(file, file.objects[int(path)].read_typetree()["Materials"][0])
    maps = dict(material.read_typetree()["m_SavedProperties"]["m_TexEnvs"])
    return follow(material.assets_file, maps["_TattooBaseMap"]["m_Texture"])


def save_sheets(sheet, pieces, folder, size=None):
    """Ink on white with only the chosen tattoos, for the body and for the head -> {'body': file, 'head': file}."""
    px = np.asarray(sheet.convert("RGBA"))
    number = np.round(px[..., 3] / 8).astype(np.uint8)
    out = {}
    for where, own in (("body", pieces - HEAD_ONLY), ("head", pieces & HEAD)):
        if not own:
            continue
        rgb = np.where(np.isin(number, sorted(own))[..., None], px[..., :3], 255).astype(np.uint8)
        rgb[-16:, :16] = 255  # points without a place on the sheet sit in this corner
        image = Image.fromarray(rgb)
        if size:
            image = image.resize((size, size), Image.LANCZOS)
        out[where] = f"tattoo_{where}.png"
        image.save(Path(folder) / out[where], compress_level=1)
    return out


# ---- the app's preview: one flat picture per surface, no shaders

def linear(a):
    return np.where(a <= .04045, a / 12.92, ((a + .055) / 1.055) ** 2.4)


def skin_mask(base, mask, head):
    """Where the skin colour goes. The game's mask (alpha) also covers cloth at cuffs and collars, teeth and eyes: leave those out.
    Same rule as the add-on (lib.unify_skin)."""
    ramp = lambda x, a, b: np.clip((x - a) / (b - a), 0, 1)
    lin = linear(base)
    q = lin[..., 1] / np.maximum(lin[..., 0], 1e-5)
    w = lin[..., 2] / np.maximum(lin[..., 1], 1e-5)
    out = ramp(mask, .3, .6) * (1 - ramp(q, .92, .98))
    return out if head else out * ramp(q, .17, .22) * ramp(w, .35, .5)


def is_skin(name, mat):
    low = name.lower()
    return bool(mat.get("tex", {}).get("_MaskMap") and mat["tex"].get("_BaseMap")) and any(k in low for k in ("body", "head", "naked")) \
        and not any(k in low for k in ("beard", "brow", "lash", "hair"))


def _pictures(directory, mat):
    base = Image.open(directory / mat["tex"]["_BaseMap"]).convert("RGB")
    mask = Image.open(directory / mat["tex"]["_MaskMap"]).convert("RGBA").getchannel("A").resize(base.size)
    return np.asarray(base, np.float32) / 255, np.asarray(mask, np.float32) / 255


def tinted(directory, name, mat, color, paint=None):
    """The surface's picture with the skin colour, and on the head the marks and makeup, in it -> file name."""
    target = directory / (name.replace("/", "_") + "_skin.png")
    if not target.is_file():
        base, mask = _pictures(directory, mat)
        k = skin_mask(base, mask, "head" in name.lower())[..., None]
        lin = linear(base) * (1 - k + k * linear(np.array(color, np.float32)))
        if paint and "head" in name.lower():
            px = np.asarray(Image.open(directory / paint).resize(base.shape[1::-1], Image.BOX), np.float32) / 255
            lin += (linear(px[..., :3]) - lin) * px[..., 3:]
        out = np.where(lin <= .0031308, lin * 12.92, 1.055 * np.maximum(lin, 1e-9) ** (1 / 2.4) - .055)
        Image.fromarray((np.clip(out, 0, 1) * 255 + .5).astype(np.uint8)).save(target, compress_level=1)
    return str(target)


def ink_layer(directory, key, mesh, faces, name, mat, sheet):
    """Tattoos as a see-through layer in the sheet's own layout, cut to the skin -> (file name, the faces that have ink) or None.
    They cannot go into the surface's picture: both arms often share one place there."""
    target = directory / f"{key}_ink.png"
    kept = directory / f"{key}_ink.npy"
    if not target.is_file():
        ink = 1 - np.asarray(Image.open(directory / sheet).convert("L"), np.float32) / 255
        base, mask = _pictures(directory, mat)
        head = "head" in name.lower()
        skin = np.clip((mask - .3) / .3, 0, 1) if head else skin_mask(base, mask, False)
        size = ink.shape[0]
        out, used = np.zeros_like(ink), []
        place = (mesh["uv2"] * [1, -1] + [0, 1]) * size
        uv = (mesh["uv"] * [1, -1] + [0, 1]) * [skin.shape[1], skin.shape[0]]
        for i, f in enumerate(faces):
            p = place[f]
            x0, y0 = np.maximum(np.floor(p.min(0)).astype(int) - 1, 0)
            x1, y1 = np.minimum(np.ceil(p.max(0)).astype(int) + 1, size)
            if x1 <= x0 or y1 <= y0 or ink[y0:y1, x0:x1].max() < .04:
                continue
            (ax, ay), (bx, by), (cx, cy) = p
            d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(d) < 1e-6 or max(x1 - x0, y1 - y0) > size / 4:  # a face with a corner off the sheet
                continue
            x, y = np.meshgrid(np.arange(x0, x1) + .5, np.arange(y0, y1) + .5)
            a = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / d
            b = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / d
            c = 1 - a - b
            inside = np.minimum(np.minimum(a, b), c) > -1.5 * max(x1 - x0, y1 - y0) / abs(d)
            at = a[..., None] * uv[f[0]] + b[..., None] * uv[f[1]] + c[..., None] * uv[f[2]]
            k = skin[at[..., 1].astype(int) % skin.shape[0], at[..., 0].astype(int) % skin.shape[1]]
            part = out[y0:y1, x0:x1]
            np.maximum(part, np.where(inside, ink[y0:y1, x0:x1] * k, 0), out=part)
            used.append(i)
        np.save(kept, np.array(used, int))
        px = np.zeros((size, size, 4), np.uint8)
        px[..., 3] = out * 255 + .5
        Image.fromarray(px).save(target, compress_level=1)
    faces = faces[np.load(kept)]
    return (str(target), faces) if len(faces) else None
