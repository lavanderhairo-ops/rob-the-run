# Rob Run Porter

Bring Rob Run models, characters and map areas into Blender.

Fan-made tool. Not made by, endorsed by or affiliated with the makers of Rob Run.
**This repository contains no game content.** The app reads models from your own Rob Run install
(read-only) and builds its catalogs on your PC the first time it starts.

## Download
Get the zip from [Releases](../../releases), unzip it and open `Rob Run Porter.exe`.
How to install the Blender add-on and use the app: [tools/README.txt](tools/README.txt).

## What's here
| Folder | What |
|---|---|
| `app/` | Windows app (WPF, .NET 8) |
| `porter/` | Python backend: reads game files with UnityPy, previews, map export, first-run setup |
| `blender-addon/` | Blender add-on that receives exports on 127.0.0.1:38630 |
| `tools/make_release.py` | Builds the release folder + zip (bundles Python and the needed packages) |

## Build
```
dotnet publish app -c Release -o app/bin/publish
python tools/make_release.py 1.0.0
```
Needs Python 3.14 with `UnityPy`, `TypeTreeGeneratorAPI`, `numpy`, `Pillow`.

## License
MIT for this code. Bundled third-party packages keep their own licences (see THIRD-PARTY-NOTICES.txt in a release).
