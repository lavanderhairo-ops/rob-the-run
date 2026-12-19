"""Completeness check for the map exporter. Run it after every game update or exporter change.

  python check_maps.py [cache_dir] [map keys...]

For each map it indexes the whole scene and lists what the game draws but the export cannot build
("problems"), what the add-on has no support for yet, and what is left out on purpose.
Exit code 1 when any map has a problem. Also warns when the bundle folder is older than the
installed game (the usual cause of 'mesh missing from the game files').
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import map_tool
import paths

INSTALL = Path(os.environ.get("ROBRUN_INSTALL") or r"C:\Program Files (x86)\Steam\steamapps\common\Rob Run\ROB RUN_Data\StreamingAssets\aa\StandaloneWindows64")


def stale_bundles():
    if not INSTALL.is_dir() or INSTALL.resolve() == paths.BUNDLES.resolve():
        return []
    return [f.name for f in INSTALL.glob("*.bundle")
            if not (paths.BUNDLES / f.name).is_file() or (paths.BUNDLES / f.name).stat().st_size != f.stat().st_size]


def main():
    args = sys.argv[1:]
    cache = Path(args.pop(0)).resolve() if args and Path(args[0]).is_dir() else HERE / "desktop-cache"
    bad = 0
    stale = stale_bundles()
    if stale:
        print(f"WARNING: {len(stale)} bundle(s) differ from the installed game (copy is stale): {stale[:5]}")
        bad += 1
    for key in args or map_tool.MAPS:
        if not map_tool.map_bundles(key):
            print(f"{key}: not in this game version, skipped")
            continue
        index, _ = map_tool.load_index(HERE, cache, key)
        report = map_tool.area_report(index, [-1e9, -1e9, 1e9, 1e9])  # the whole map
        print(f"== {key}: {len(index['renderers'])} renderers")
        print(map_tool.report_text(report, len(index["renderers"])))
        bad += bool(report["problems"])
    print("RESULT:", "PROBLEMS FOUND" if bad else "complete")
    return 1 if bad else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
