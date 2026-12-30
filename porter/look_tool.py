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
    return {"skins": [{"key": k, "label": n, "color": "#" + c} for k, n, c, _ in SKINS],
            "tattoos": [{"key": str(k), "label": n, "icon": icon(k)} for k, (n, _) in TATTOOS.items()]}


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


def tinted(directory, name, mat, color):
    """The surface's picture with the skin colour in it -> file name."""
    target = directory / (name.replace("/", "_") + "_skin.png")
    if not target.is_file():
        base, mask = _pictures(directory, mat)
        k = skin_mask(base, mask, "head" in name.lower())[..., None]
        lin = linear(base) * (1 - k + k * linear(np.array(color, np.float32)))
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
