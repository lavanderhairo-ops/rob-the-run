"""Dump a Unity prefab (from copied Rob Run bundles) to json + npz + png for a Blender rebuild.
usage: py -I dump.py <out_name> <container path or GO name> <name filter regex or ''> bundle globs..."""
import UnityPy, glob, json, sys, re, os
import numpy as np
from UnityPy.helpers.MeshHelper import MeshHandler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from charbuild import gun_skin, picture_info, shader_info, texture_st

out, target, filt = sys.argv[1], sys.argv[2], sys.argv[3]
files = sorted({f for g in sys.argv[4:] for f in glob.glob(g)})
lazy_map = os.environ.get('ROBRUN_CABMAP')
if lazy_map and files and (target.startswith('MESH:') or target.lower().endswith(('.prefab', '.fbx'))):
    # Open only the item's own bundle; dependencies load on demand through the cab map.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from pathlib import Path
    import charbuild
    if not hasattr(charbuild, 'CAB_MAP'):
        charbuild.CAB_MAP = json.load(open(lazy_map))
    env = charbuild.preview_env(sys.argv[4], charbuild.CAB_MAP)
else:
    env = UnityPy.load(*files)
od = f'out/{out}'; os.makedirs(od, exist_ok=True)

root = None
mesh_only = None
scene_roots = None
if target.startswith('SCENE:'):
    key = target[6:]; scene_roots = []
    for o in env.objects:
        if o.type.name == 'Transform' and key in str(o.assets_file.parent.name if o.assets_file.parent else ''):
            t = o.read()
            if not (t.m_Father and t.m_Father.m_PathID): scene_roots.append(t)
    print('scene roots', len(scene_roots))
elif target.startswith('MESH:'):
    for o in env.objects:
        if o.type.name == 'Mesh' and o.peek_name() == target[5:]: mesh_only = o; break
elif target.lower().endswith(('.prefab', '.fbx')):
    if lazy_map:
        # Lazy dependency loading can add files while UnityPy builds its container index.
        hits = [v for f in list(env.cabs.values()) if (c := getattr(f, 'container', None))
                for k, v in c.items() if k == target]
    else:
        hits = [env.container[target]]
    # A model path can list its meshes too; build from the GameObject when there is one.
    ptr = next((h for h in hits if h.type.name == 'GameObject'), hits[0])
    if ptr.type.name == 'Mesh':
        mesh_only = ptr.deref()
    else:
        root = ptr.read()
else:
    for o in env.objects:
        if o.type.name == 'GameObject' and o.peek_name() == target:
            root = o.read(); break
def comp(go, tname):
    for c in go.m_Component:
        p = c.component
        try:
            if p.type.name == tname: return p.read()
        except Exception: pass
    return None
rt = (comp(root, 'Transform') or comp(root, 'RectTransform')) if scene_roots is None and mesh_only is None else None
# climb to top (for skinned meshes the bone root is above)
while rt is not None and rt.m_Father and rt.m_Father.m_PathID:
    rt = rt.m_Father.read()
rx = re.compile(filt) if filt else None
nodes, meshes, mats, texdone, matdone, how = [], {}, {}, {}, {}, {}
def file_key(p):
    """Names are not unique (LonghornTitan_BaseMap exists per car body): tell objects apart by file and id."""
    try: return (p.deref().assets_file.name, p.m_PathID)
    except Exception: return ('', p.m_PathID)
def tex(t):
    if not t or not t.m_PathID: return None
    try: T = t.read()
    except Exception: return None
    key = file_key(t)
    if key not in texdone:
        fn = T.m_Name + '.png'
        if fn.lower() in {f.lower() for f in texdone.values()}: fn = f'{T.m_Name}_{t.m_PathID & 0xffffffff:x}.png'  # another texture has this name
        try: T.image.save(f'{od}/{fn}'); texdone[key] = fn; how[fn] = picture_info(T)
        except Exception as e: print('tex fail', T.m_Name, e); return None
    return texdone[key]
def mat(p):
    if not p or not p.m_PathID: return None
    try: M = p.read()
    except Exception as e: print('missing mat', e); return None
    key = file_key(p)
    if key not in matdone:
        n = M.m_Name if M.m_Name not in mats else f'{M.m_Name}_{p.m_PathID & 0xffffffff:x}'
        matdone[key] = n
        d = {'name': n, 'tex': {}, 'col': {}, **shader_info(M)}
        for k, v in M.m_SavedProperties.m_TexEnvs:
            f = tex(v.m_Texture)
            if f: d['tex'][k] = f
        d['how'] = {k: how[f] for k, f in d['tex'].items()}
        for k, v in M.m_SavedProperties.m_Colors:
            d['col'][k] = [v.r, v.g, v.b, v.a]
        if st := texture_st(M): d['st'] = st
        mats[n] = d
    return matdone[key]
def mesh(p, tf_paths=None):
    M = p.read(); pid = getattr(p, 'm_PathID', None) or p.path_id; key = f'{M.m_Name}_{pid & 0xffffffff:x}'
    if key in meshes: return key
    h = MeshHandler(M); h.process()
    tris = h.get_triangles()  # list per submesh of (a,b,c)
    nv = h.m_VertexCount
    arr = {'v': np.array(h.m_Vertices, np.float32).reshape(nv, -1)[:, :3]}
    if h.m_Normals is not None and len(h.m_Normals): arr['n'] = np.array(h.m_Normals, np.float32).reshape(nv, -1)[:, :3]
    if h.m_UV0 is not None and len(h.m_UV0): arr['uv'] = np.array(h.m_UV0, np.float32).reshape(nv, -1)[:, :2]
    if getattr(h, 'm_UV1', None) is not None and len(h.m_UV1): arr['uv1'] = np.array(h.m_UV1, np.float32).reshape(nv, -1)[:, :2]  # car cabin and scratches
    if getattr(h, 'm_UV2', None) is not None and len(h.m_UV2): arr['uv2'] = np.array(h.m_UV2, np.float32).reshape(nv, -1)[:, :2]  # glow and dirt pictures
    if getattr(h, 'm_UV3', None) is not None and len(h.m_UV3): arr['uv3'] = np.array(h.m_UV3, np.float32).reshape(nv, -1)[:, :2]  # car print (livery) UVs
    for q in (4, 5):  # more road layers
        if getattr(h, f'm_UV{q}', None) is not None and len(getattr(h, f'm_UV{q}')): arr[f'uv{q}'] = np.array(getattr(h, f'm_UV{q}'), np.float32).reshape(nv, -1)[:, :2]
    if h.m_Colors is not None and len(h.m_Colors):  # vehicle paint zones live in vertex colours
        c = np.array(h.m_Colors, np.float32).reshape(nv, -1)[:, :4]
        arr['vc'] = (c if c.max() > 1.5 else c * 255).clip(0, 255).astype(np.uint8)
    for i, t in enumerate(tris): arr[f't{i}'] = np.array(t, np.int32).reshape(-1, 3)
    if h.m_BoneIndices is not None and len(h.m_BoneIndices):
        arr['bi'] = np.array(h.m_BoneIndices, np.int32).reshape(arr['v'].shape[0], -1)
        arr['bw'] = np.array(h.m_BoneWeights, np.float32).reshape(arr['v'].shape[0], -1)
    if M.m_BindPose:
        arr['bp'] = np.array([[[getattr(b, f'e{r}{c}') for c in range(4)] for r in range(4)] for b in M.m_BindPose], np.float32)
    np.savez(f'{od}/{key}.npz', **arr); meshes[key] = len(tris)
    return key
def walk(t, parent, active):
    go = t.m_GameObject.read(); me = len(nodes)
    act = active and go.m_IsActive
    n = {'name': go.m_Name, 'id': t.object_reader.path_id, 'parent': parent, 'active': act,
         'p': [t.m_LocalPosition.x, t.m_LocalPosition.y, t.m_LocalPosition.z],
         'r': [t.m_LocalRotation.x, t.m_LocalRotation.y, t.m_LocalRotation.z, t.m_LocalRotation.w],
         's': [t.m_LocalScale.x, t.m_LocalScale.y, t.m_LocalScale.z]}
    nodes.append(n)
    want = act and (rx is None or rx.search(go.m_Name))
    if want:
        smr = comp(go, 'SkinnedMeshRenderer')
        if smr and smr.m_Mesh.m_PathID:
            n['mesh'] = mesh(smr.m_Mesh); n['mats'] = [mat(m) for m in smr.m_Materials]
            n['bones'] = [b.m_PathID for b in smr.m_Bones]; n['skinned'] = True
        else:
            mf = comp(go, 'MeshFilter'); mr = comp(go, 'MeshRenderer')
            if mf and mr and mf.m_Mesh.m_PathID and mr.m_Enabled:
                n['mesh'] = mesh(mf.m_Mesh); n['mats'] = [mat(m) for m in mr.m_Materials]
    for c in t.m_Children:
        try: walk(c.read(), me, act)
        except FileNotFoundError as e: print('missing child', e)
if mesh_only is not None:
    nodes.append({'name': mesh_only.peek_name(), 'id': 0, 'parent': -1, 'active': True, 'p': [0,0,0], 'r': [0,0,0,1], 's': [1,1,1],
                  'mesh': mesh(mesh_only), 'mats': []})
elif scene_roots is None: walk(rt, -1, True)
else:
    nodes.append({'name': 'SCENE', 'id': 0, 'parent': -1, 'active': True, 'p': [0,0,0], 'r': [0,0,0,1], 's': [1,1,1]})
    for t in scene_roots:
        try: walk(t, 0, True)
        except Exception as e: print('root fail', e)
# Meshes the game textures at run time: their model file only holds the placeholder "Lit" material.
# (INFERENCE from names: the cash piles use these materials; the game files do not link them.)
RUNTIME_MATS = [(r'^TaxCash_', 'MoneyPiles', 'shared-environment-plot_assets_all.bundle'),
                (r'^Cash_0\d', 'Cash', 'shared-environment-city_assets_all.bundle')]
class _Ptr:
    def __init__(self, o): self.o = o; self.m_PathID = o.path_id
    def read(self): return self.o.read()
_found = {}
if any(None in n['mats'] for n in nodes if 'mesh' in n):
    skin, maps = gun_skin(target, env.objects)
    if skin:
        mats[skin] = {'name': skin, 'col': {}, 'tex': {k: f for k, o in maps.items() if (f := tex(_Ptr(o)))}}
        for n in nodes:
            if 'mesh' in n: n['mats'] = [x or skin for x in n['mats']]
for n in nodes:
    if 'mesh' not in n or any(m and mats.get(m, {}).get('tex') for m in n.get('mats') or []): continue
    for rxs, mname, bname in RUNTIME_MATS:
        if not re.search(rxs, n['name']): continue
        if mname not in _found:
            _found[mname] = None
            try:
                benv = UnityPy.load(os.path.join(os.path.dirname(os.path.abspath(sys.argv[4])), bname))
                o = next((o for o in benv.objects if o.type.name == 'Material' and o.peek_name() == mname), None)
                _found[mname] = mat(_Ptr(o)) if o else None
            except Exception as e: print('runtime mat', mname, e)
        if _found[mname]: n['mats'] = [_found[mname]] * max(1, len(n.get('mats') or []))
        break
json.dump({'nodes': nodes, 'mats': mats}, open(f'{od}/scene.json', 'w'))
print(out, 'nodes', len(nodes), 'meshes', len(meshes), 'mats', len(mats), 'tex', len(texdone))
print('with mesh:', len([n for n in nodes if 'mesh' in n]))
