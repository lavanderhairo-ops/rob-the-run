"""Where the game's bundles and the porter's generated data live.

ROBRUN_BUNDLES: folder with the game's .bundle files (the user's own install, read-only).
ROBRUN_DATA:    folder for generated catalogs (index.json, parts.json, clips.json, cabmap.json, icons).
Defaults keep the original developer layout: <repo>/bundles and the porter folder itself.
"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUNDLES = Path(os.environ.get("ROBRUN_BUNDLES") or HERE.parent / "bundles")
DATA = Path(os.environ.get("ROBRUN_DATA") or HERE)


def cabmap_path():
    for candidate in (DATA / "cabmap.json", HERE.parent / "cabmap.json"):
        if candidate.is_file():
            return candidate
    return DATA / "cabmap.json"


def install_layouts():
    """Game updates ship bundles without type info, so UnityPy can't read script data (character part
    descriptions). layouts.json maps each script layout's hash to its field list (names and types only),
    taken from an earlier game build that still had type info, found by layout hash or by script id."""
    import json
    from UnityPy.files.ObjectReader import ObjectReader
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode
    file = HERE / "layouts.json"
    if not file.is_file():
        return 0
    saved = json.loads(file.read_text(encoding="utf-8"))
    rows, scripts = saved["layouts"], saved["scripts"]
    built = {}
    original = ObjectReader.generate_monobehaviour_node

    def generate(self, mb_node=None):
        key = (self.serialized_type.old_type_hash or b"").hex() if self.serialized_type else ""
        if key not in rows:
            # Same script, new build: look it up by the script's id. UnityPy checks that the read
            # uses exactly the object's bytes, so a script whose fields changed still fails cleanly.
            try:
                key = scripts.get(str(self.parse_monobehaviour_head(mb_node).m_Script.m_PathID), key)
            except Exception:
                pass
        if key in rows:
            if key not in built:
                built[key] = TypeTreeNode.from_list([
                    TypeTreeNode(r[0], r[1], r[2], r[3], r[4], m_TypeFlags=r[5], m_MetaFlag=r[6]) for r in rows[key]])
            return built[key]
        return original(self, mb_node)

    ObjectReader.generate_monobehaviour_node = generate
    return len(rows)


LAYOUTS = install_layouts()
