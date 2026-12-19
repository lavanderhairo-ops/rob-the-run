"""Rob Run skies: find the game's sky pictures and export one for the Blender add-on.

Each sky is a 2:1 picture of the upper half of the sky (horizon on the bottom edge), as used by Kefir/Skybox.
"""
import json
from pathlib import Path

import paths

# name -> (label, bundle it lives in on the Dec 2026 build). If a game update moves one, every bundle is searched.
SKIES = {
    "CitySky": ("City (clear)", "shared-global_assets_all.bundle"),
    "CitySky_Bleak": ("City (overcast)", "shared-global_assets_all.bundle"),
    "Desert_Sky_Warm": ("Desert (warm)", "shared-environment-desert_assets_all.bundle"),
    "Desert_Sky_Warm_Clear": ("Desert (warm, clear)", "shared-environment-desert_assets_all.bundle"),
    "Desert_Sky_Sunset_01": ("Desert sunset", "location-hub_standalone_scenes_all.bundle"),
}


def _find(name, bundle):
    import UnityPy
    tried = []
    for path in [paths.BUNDLES / bundle] + sorted(paths.BUNDLES.glob("*.bundle")):
        if path in tried or not path.is_file():
            continue
        tried.append(path)
        try:
            env = UnityPy.load(str(path))
        except Exception:
            continue
        for obj in env.objects:
            if obj.type.name == "Texture2D":
                try:
                    if obj.peek_name() == name:
                        return obj.read()
                except Exception:
                    pass
    raise RuntimeError(f"The sky {name} is not in this game version's files.")


def sky_list():
    return {"skies": [{"key": k, "label": v[0]} for k, v in SKIES.items()]}


def export(cache, key, signature):
    if key not in SKIES:
        raise ValueError(f"Unknown sky: {key}")
    folder = Path(cache) / "out" / f"sky_{key}_{signature[-12:]}"
    scene = folder / "scene.json"
    if scene.is_file():
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    texture = _find(key, SKIES[key][1])
    picture = folder / f"{key}.png"
    texture.image.convert("RGB").save(picture)
    tmp = folder / "scene.json.writing"
    tmp.write_text(json.dumps({"nodes": [], "mats": {}, "sky": {"key": key, "label": SKIES[key][0],
                                                                "image": str(picture)}}), encoding="utf-8")
    tmp.replace(scene)
    return folder
