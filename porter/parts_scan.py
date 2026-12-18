"""Scan character customizer descriptions -> parts.json (slot, name, gender, meshes, materials as pointers)."""
import UnityPy, os, json, time
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths
BUN = str(paths.BUNDLES)
IDX = json.load(open(paths.DATA / 'index.json'))
t0 = time.time()
import re
# Older builds: one bundle per part. Newer builds (from 2026-12-18): parts sit in hash-named bundles and the
# Customizer list assets in scriptableobjects_assets_all name them. Each bundle is read on its own.
names = sorted({d for b, ds in IDX['deps'].items() if b.startswith('character') for d in ds} |
               {b for b in IDX['deps'] if re.fullmatch(r'[0-9a-f]{32}\.bundle', b) or b.startswith('scriptableobjects')})
listed, where = {}, {}
for b in names:
    if not b.startswith('scriptableobjects'): continue
    env = UnityPy.load(os.path.join(BUN, b))
    for path, ptr in env.container.items():
        if '/customizer/' not in path.lower(): continue
        try: t = ptr.read_typetree()
        except Exception: continue
        for entry in t.get('<List>k__BackingField') or []:
            ident = (entry.get('<Identified>k__BackingField') or {}).get('_id') if isinstance(entry, dict) else None
            if ident: listed[ident] = path.lower()
print('listed', len(listed), f'{time.time()-t0:.0f}s', flush=True)

def scan_objects():
    for b in names:
        try: env = UnityPy.load(os.path.join(BUN, b))
        except Exception: continue
        for path, ptr in env.container.items():
            try: where[(ptr.assets_file.name.lower(), ptr.path_id)] = path.lower()
            except AttributeError: pass
        for o in env.objects:
            if o.type.name == 'MonoBehaviour':
                yield b, o

SLOT_FIELDS = ('Lods', 'Materials', 'Material', 'Meshes', 'Mesh')
parts = []
for b, o in scan_objects():
    try: t = o.read_typetree()
    except Exception: continue
    nm = t.get('m_Name', '')
    if not any(k in t for k in ('Lods', 'Materials', 'Material')): continue
    bun = b
    low = (bun + ' ' + where.get((o.assets_file.name.lower(), o.path_id), '') + ' ' + listed.get(nm, listed.get(nm.rsplit('_', 1)[0], '')) + ' ' + nm).lower()
    def has(*w): return any(x in low for x in w)
    if 'characterbagsviewdescription' in low or nm.startswith('bag') or nm == 'copBag': slot = 'bag'
    elif has('copbodies', 'policebody', 'policemask'): slot = 'mask' if 'mask' in low else 'body'
    elif nm.lower() in ('m_naked', 'f_naked'): slot = 'naked'
    elif has('fbodiesviewdescription', 'bodiesviewdescription', 'prisonbody', 'prisoner'): slot = 'body'
    elif has('fheadsviewdescription', 'headsviewdescription'): slot = 'head'
    elif has('nakedviewdescription'): slot = 'naked'
    elif has('fhair', 'character-hair'): slot = 'hair'
    elif has('beard'): slot = 'beard'
    elif has('character-mask', 'facemask', 'masksviewdescription'): slot = 'mask'
    elif has('keychain'): slot = 'keychain'
    else: slot = 'other'
    female = nm.lower().startswith('f_') or has('woman', 'fbodies', 'fheads', 'fhair', 'f_naked', 'f_prison')
    parts.append({'id': f'{o.assets_file.name}:{o.path_id}', 'name': nm, 'slot': slot,
                  'gender': 'f' if female else ('any' if nm.startswith('prisonbody') else 'm' if (nm.lower().startswith('m_') or slot in ('beard',) or has('man', 'bodiesview', 'headsview', 'character-hair')) else 'any'),
                  'bundle': bun, 'fields': sorted(k for k in t if k not in ('m_GameObject', 'm_Script', 'm_Enabled', 'm_Name'))})
# hair / beard / mask: *_meshes + *_materials pairs -> merge
merged, pairs = [], {}
for p in parts:
    for suf in ('_meshes', '_materials'):
        if p['name'].endswith(suf):
            pairs.setdefault((p['bundle'], p['name'][:-len(suf)]), {})[suf] = p; break
    else:
        merged.append(p)
for (bun, base), d in pairs.items():
    m, mt = d.get('_meshes'), d.get('_materials')
    p = dict(m or mt); p['name'] = base; p['id'] = (m or {}).get('id'); p['mat_id'] = (mt or {}).get('id')
    if p['id']: merged.append(p)
json.dump(merged, open(paths.DATA / 'parts.json', 'w'), indent=0)
from collections import Counter
print('parts', len(merged), Counter((p['slot'], p['gender']) for p in merged), f'{time.time()-t0:.0f}s', flush=True)

