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


def game_root():
    """<game>/ROB RUN_Data/StreamingAssets/aa/StandaloneWindows64 -> <game>."""
    return BUNDLES.parents[3] if len(BUNDLES.parents) > 3 else None


class _LazyTypeTrees:
    """Game updates ship bundles without type trees. Rebuild the layout of the game's own script data
    from its GameAssembly.dll + global-metadata.dat (read-only), the first time one is needed."""

    def __init__(self, root):
        self.root = root
        self.generator = None

    def get_nodes_up(self, assembly, fullname):
        if self.generator is None:
            import UnityPy
            from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
            probe = UnityPy.load(str(BUNDLES / "character_assets_.bundle"))
            version = next(sf.unity_version for f in probe.files.values()
                           for sf in getattr(f, "files", {}).values() if hasattr(sf, "unity_version"))
            generator = TypeTreeGenerator(version)
            generator.load_local_game(str(self.root))
            self.generator = generator
        return self.generator.get_nodes_up(assembly, fullname)


def install_type_trees():
    root = game_root()
    if root is None or not (root / "GameAssembly.dll").is_file():
        return False
    try:
        import TypeTreeGeneratorAPI  # noqa: F401
    except ImportError:
        return False
    import UnityPy
    UnityPy.Environment.typetree_generator = _LazyTypeTrees(root)
    return True


TYPE_TREES = install_type_trees()
