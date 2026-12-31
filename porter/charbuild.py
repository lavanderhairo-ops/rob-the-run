"""Build a Rob Run character (skeleton + chosen parts + optional gun) -> scene.json/npz/png for the Blender add-on.
usage: py -I charbuild.py <job.json>   job = {gender, parts:[ids], gun: item path or null, out: dir}"""
import UnityPy, os, json, re, struct, sys, time
import hashlib
import gc
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anim
import numpy as np
from UnityPy.helpers.MeshHelper import MeshHandler
from desktop_backend import trs
from equipment_fit import fit_facewear, nearest_surface
import look_tool
import paths

HERE = Path(__file__).resolve().parent
PLAYER_BUNDLE = 'character_assets_.bundle'


class PreviewEnvironment(UnityPy.Environment):
    def __init__(self, directory, cab_map):
        super().__init__(path=str(directory))
        self.directory = directory
        self.cab_map = cab_map

    def find_file(self, name, is_dependency=True):
        cab = self.get_cab(name)
        if cab is not None:
            return cab
        bundle = self.cab_map.get(name.rsplit('/', 1)[-1].lower())
        if bundle:
            path = str(self.directory / bundle)
            if path not in self.files and Path(path).is_file():
                self.load_file(path, is_dependency=is_dependency)
            cab = self.get_cab(name)
            if cab is not None:
                return cab
        return super().find_file(name, is_dependency)


# Model previews in a warm worker keep the last few opened bundles (one environment each, so name
# searches never cross into another bundle). Bounded by the bundles' size on disk.
from collections import OrderedDict
PREVIEW_ENVS = OrderedDict()
PREVIEW_ENV_BYTES = 700 * 1024**2


def preview_env(bundle_path, cab_map):
    env = PREVIEW_ENVS.pop(bundle_path, None)
    if env is None:
        env = PreviewEnvironment(Path(bundle_path).parent, cab_map)
        env.load_file(bundle_path)
        env.disk_bytes = Path(bundle_path).stat().st_size
    PREVIEW_ENVS[bundle_path] = env
    while len(PREVIEW_ENVS) > 1 and sum(e.disk_bytes for e in PREVIEW_ENVS.values()) > PREVIEW_ENV_BYTES:
        PREVIEW_ENVS.popitem(last=False)
    return env


def texture_st(M):
    """Texture scale and offset of a material, for the maps that are not simply laid on once."""
    out = {}
    for k, v in M.m_SavedProperties.m_TexEnvs:
        st = [v.m_Scale.x, v.m_Scale.y, v.m_Offset.x, v.m_Offset.y]
        if v.m_Texture.m_PathID and st != [1, 1, 0, 0]: out[k] = st
    return out


def picture_info(T):
    """How the game reads a picture: S = colour, L = plain numbers; C = the edge goes on instead of repeating, M = mirrored."""
    wrap = getattr(getattr(T, 'm_TextureSettings', None), 'm_WrapU', 0)
    return ('L' if getattr(T, 'm_ColorSpace', 1) == 0 else 'S') + {1: 'C', 2: 'M', 3: 'M'}.get(wrap, '')


def shader_info(M):
    """What the game draws a material with: shader name, its number settings, and whether its alpha cuts holes."""
    out = {}
    try:
        sh = M.m_Shader.deref().read()
        out['shader'] = getattr(getattr(sh, 'm_ParsedForm', None), 'm_Name', None) or getattr(sh, 'm_Name', '')
    except Exception: pass
    num = dict(M.m_SavedProperties.m_Floats)
    out['num'] = {k: round(float(v), 6) for k, v in num.items()}
    words = list(getattr(M, 'm_ValidKeywords', None) or []) + str(getattr(M, 'm_ShaderKeywords', '') or '').split()
    if '_ALPHATEST_ON' in words or num.get('_AlphaClip') == 1 or num.get('_StableAlphaClipping') == 1:
        out['cutout'] = num.get('_Cutoff', 0.5)
    return out


def gun_skin(path, objects):
    """Some skin versions of a gun (SkinCenter_X_M1_T2) carry no material: the game puts it on at run time.
    Its textures are in the gun's own bundle: X_type02_paint01_BaseMap / _MSA / _Normal."""
    m = re.search(r'/SkinCenter_(\w+?)_M\d+_T(\d+)\.prefab$', path)
    if not m: return None, {}
    name = f'{m[1]}_type{int(m[2]):02d}_paint01'
    want = {(name + '_' + suffix).lower(): key for suffix, key in (('BaseMap', '_BaseMap'), ('MSA', '_MaskMap'), ('Normal', '_BumpMap'))}
    found = {want[n]: o for o in objects if o.type.name == 'Texture2D' and (n := o.peek_name().lower()) in want}
    return (name, found) if '_BaseMap' in found else (None, {})


class TexturePtr:
    def __init__(self, o): self.o = o; self.m_PathID = o.path_id
    def deref(self): return self.o
    def read(self): return self.o.read()


def mask_types(assets):
    """{mask name: which cut of the hair fits under it}. 0 = as without a mask, 1 = the mask hides all hair, 2-4 = hair Type02-04.
    Read from the game's customizer list, whose layout is not known: name, id, id, sprite, then the numbers after the clip name."""
    if getattr(assets, 'mask_types', None) is not None: return assets.mask_types
    out = {}
    try:
        env = UnityPy.load(str(assets.directory / 'scriptableobjects_assets_all.bundle'))
        for o in env.objects:
            if o.type.name != 'MonoBehaviour': continue
            raw = o.get_raw_data()
            if b'MasksViewDescription' not in raw: continue
            words, i = [], 0
            while i + 4 <= len(raw):
                n = struct.unpack_from('<i', raw, i)[0]; i += 4
                if 3 < n < 200 and i + n <= len(raw) and all(32 <= c < 127 for c in raw[i:i + n]):
                    words.append(raw[i:i + n].decode()); i += n + (-n % 4)
                else: words.append(n)
            starts = [i for i in range(len(words) - 1) if isinstance(words[i], str) and re.fullmatch('[0-9a-f]{32}', str(words[i + 1]))
                      and not re.fullmatch('[0-9a-f]{32}', words[i])]
            for a, b in zip(starts, starts[1:] + [len(words)]):
                at = next((i for i in range(a, b) if str(words[i]).startswith('GUID:')), None)
                if at is not None and at + 7 < b and words[at + 7] in (0, 1, 2, 3, 4): out[words[a]] = words[at + 7]
    except Exception as e: print('mask list not read:', e, flush=True)
    assets.mask_types = out
    return out


def fit_hair(assets, chosen):
    """The game keeps four cuts of every hairstyle and shows the one that goes with the mask. Do the same."""
    hair = next((p for p in chosen if p['slot'] == 'hair'), None)
    m = hair and re.fullmatch(r'(.+)_Type0\d(?:NoMask)?', hair['name'])
    if not m: return chosen
    mask = next((p for p in chosen if p['slot'] == 'mask'), None)
    kind = mask_types(assets).get(mask['name'], 3) if mask else 0  # 3 = the tight cut, right for the police hats that are not in the list
    if kind == 1: return [p for p in chosen if p is not hair]
    name = f'{m[1]}_Type0{kind}' if kind else m[1] + '_Type01NoMask'
    cut = next((p for p in assets.parts.values() if p['slot'] == 'hair' and p['name'] == name and p['gender'] == hair['gender']), hair)
    return [cut if p is hair else p for p in chosen]


class CharacterAssets:
    """Keep the bundles used for recent previews open in one worker."""

    def __init__(self, source):
        source = Path(source)
        self.directory = paths.BUNDLES
        index = json.loads((paths.DATA / 'index.json').read_text(encoding='utf-8'))
        self.deps = index['deps']
        self.items = {item['path']: item for item in reversed(index['items'])}
        self.parts = {p['id']: p for p in json.loads((paths.DATA / 'parts.json').read_text(encoding='utf-8'))}
        mapping = paths.cabmap_path()
        self.cab_map = json.loads(mapping.read_text(encoding='utf-8')) if mapping.is_file() else {}
        self.reset()

    def reset(self):
        self.environment = PreviewEnvironment(self.directory, self.cab_map)
        self.bundles = {}
        self.sizes = {}

    def load(self, needed):
        for path, bundle in self.environment.files.items():
            path = Path(path)
            if path.parent == self.directory and path.name not in self.bundles and path.is_file():
                self.bundles[path.name] = bundle
                self.sizes[path.name] = path.stat().st_size
        pending = {name: (self.directory / name).stat().st_size for name in needed - self.bundles.keys()}
        # Bound the cache while keeping the full current selection available.
        if self.bundles and pending and sum(self.sizes.values()) + sum(pending.values()) > 490 * 1024**2:
            self.reset()
            gc.collect()
            pending = {name: (self.directory / name).stat().st_size for name in needed}
        for name in sorted(pending):
            path = str(self.directory / name)
            bundle = self.environment.files.get(path) or self.environment.load_file(path)
            if bundle is None:
                raise ValueError(f"Couldn’t open the copied bundle {name}.")
            self.bundles[name] = bundle
            self.sizes[name] = pending[name]
        return {name: self.bundles[name] for name in sorted(needed)}


def prefab(bundle, name):
    for file in bundle.files.values():
        if hasattr(file, 'container') and name in file.container:
            return file.container[name].read()
    raise ValueError(f"Couldn’t find {name} in the copied bundle.")


def build_character(JOB, assets):
    od = JOB['out']; os.makedirs(od, exist_ok=True)
    preview_textures = Path(JOB['preview_textures']) if JOB.get('preview_textures') else None
    if preview_textures:
        preview_textures.mkdir(parents=True, exist_ok=True)
    preview_maps = ('_BaseMap', '_MainTex', '_BaseColorMap')
    skin_color, tattoos = look_tool.chosen(JOB)
    face = look_tool.face_choice(JOB)
    if skin_color or tattoos or face: preview_maps += ('_MaskMap',)  # its alpha says where the skin is
    t0 = time.time()

    BASE = {'m': ('Assets/Content/Character/Man/Player_Man.prefab', PLAYER_BUNDLE),
            'f': ('Assets/Content/Character/Woman/Player_Woman.prefab', PLAYER_BUNDLE)}[JOB['gender']]
    lazy = bool(preview_textures and assets.cab_map)
    need = {BASE[1]} if lazy else set(assets.deps[BASE[1]])
    for pid in JOB['parts']:
        p = assets.parts[pid]
        need.update([p['bundle']] if lazy else assets.deps.get(p['bundle'], [p['bundle']]))
    default_head = None
    if not any(assets.parts[pid]['slot'] == 'head' for pid in JOB['parts']):
        name = {'m': 'head_1', 'f': 'f_head_1'}[JOB['gender']]
        default_head = next((p for p in assets.parts.values() if p['slot'] == 'head' and p['name'] == name), None)
        if default_head: need.update([default_head['bundle']] if lazy else assets.deps.get(default_head['bundle'], [default_head['bundle']]))
    gun = None
    if JOB.get('gun'):
        gun = assets.items[JOB['gun']]
        need.update([gun['bundle']] if lazy else assets.deps.get(gun['bundle'], [gun['bundle']]))
    bundles = assets.load(need)
    SF = {cab.lower(): file for bundle in bundles.values() for cab, file in bundle.files.items()
          if hasattr(file, 'objects')}
    print('loaded', len(need), 'bundles', f'{time.time()-t0:.0f}s', flush=True)


    def resolve(owner, ptr):
        """typetree pointer dict -> ObjectReader"""
        if not ptr or not ptr.get('m_PathID'): return None
        if ptr['m_FileID'] == 0:
            f = owner
        else:
            cab = os.path.basename(owner.externals[ptr['m_FileID'] - 1].path).lower()
            f = SF.get(cab)
            if f is None and lazy:
                f = assets.environment.find_file(cab)
        return f.objects.get(ptr['m_PathID']) if f else None


    def by_id(pid):
        cab, path = pid.rsplit(':', 1)
        f = SF.get(cab.lower()) or assets.environment.find_file(cab.lower())
        return f.objects[int(path)]


    nodes, meshes, mats, texdone, how = [], {}, {}, {}, {}


    def tex(t):
        if not t or not t.m_PathID: return None
        try:
            if preview_textures:
                asset = t.deref()
                key = hashlib.sha256(f'{asset.assets_file.name}:{asset.path_id}'.encode()).hexdigest()[:20]
                path = preview_textures / (key + '.png')
                if not path.is_file():
                    image = asset.read().image.convert('RGBA')
                    image.thumbnail((512, 512))
                    temp = path.with_suffix(f'.{os.getpid()}.writing')
                    image.save(temp, format='PNG', compress_level=1)
                    temp.replace(path)
                return str(path)
            T = t.read()
        except Exception: return None
        o = t.deref(); own = (o.assets_file.name, o.path_id)
        fn = re.sub(r'[^A-Za-z0-9_.-]', '_', T.m_Name) + '.png'
        if texdone.get(fn, own) != own: fn = f'{fn[:-4]}_{o.path_id & 0xffffffff:x}.png'  # another picture with the same name
        if fn not in texdone:
            try: T.image.save(os.path.join(od, fn)); texdone[fn] = own; how[fn] = picture_info(T)
            except Exception as e: print('tex fail', T.m_Name, e); return None
        return fn


    def mat_obj(M):
        n = M.m_Name
        if n not in mats:
            d = {'name': n, 'tex': {}, 'col': {}}
            for k, v in M.m_SavedProperties.m_TexEnvs:
                if preview_textures and k not in preview_maps:
                    continue
                f = tex(v.m_Texture)
                if f: d['tex'][k] = f
            for k, v in M.m_SavedProperties.m_Colors: d['col'][k] = [v.r, v.g, v.b, v.a]
            if st := texture_st(M): d['st'] = st
            if not preview_textures: d.update(shader_info(M)); d['how'] = {k: how[f] for k, f in d['tex'].items() if f in how}
            mats[n] = d
        return n


    def mat(p):
        if not p or not p.m_PathID: return None
        try: return mat_obj(p.read())
        except Exception as e: print('missing mat', e); return None


    def mesh_obj(M, pid):
        key = f'{M.m_Name}_{pid & 0xffffffff:x}'
        if key in meshes: return key, meshes[key]
        h = MeshHandler(M); h.process()
        tris = h.get_triangles(); nv = h.m_VertexCount
        arr = {'v': np.array(h.m_Vertices, np.float32).reshape(nv, -1)[:, :3]}
        if h.m_Normals is not None and len(h.m_Normals): arr['n'] = np.array(h.m_Normals, np.float32).reshape(nv, -1)[:, :3]
        if h.m_UV0 is not None and len(h.m_UV0): arr['uv'] = np.array(h.m_UV0, np.float32).reshape(nv, -1)[:, :2]
        if (tattoos or not preview_textures) and h.m_UV2 is not None and len(h.m_UV2): arr['uv2'] = np.array(h.m_UV2, np.float32).reshape(nv, -1)[:, :2]  # layout of the tattoo sheet
        if not preview_textures and h.m_Colors is not None and len(h.m_Colors):  # second layers of bags and gear
            c = np.array(h.m_Colors, np.float32).reshape(nv, -1)[:, :4]; arr['vc'] = (c if c.max() > 1.5 else c * 255).clip(0, 255).astype(np.uint8)
        for i, t in enumerate(tris): arr[f't{i}'] = np.array(t, np.int32).reshape(-1, 3)
        skinned = bool(M.m_BindPose) and h.m_BoneIndices is not None and len(h.m_BoneIndices)
        if skinned:
            arr['bi'] = np.array(h.m_BoneIndices, np.int32).reshape(nv, -1)
            arr['bw'] = np.array(h.m_BoneWeights, np.float32).reshape(nv, -1)
            arr['bp'] = np.array([[[getattr(b, f'e{r}{c}') for c in range(4)] for r in range(4)] for b in M.m_BindPose], np.float32)
        np.savez(os.path.join(od, key + '.npz'), **arr); meshes[key] = (len(tris), bool(skinned))
        return key, meshes[key]


    def comp(go, tname):
        for c in go.m_Component:
            try:
                if c.component.type.name == tname: return c.component.read()
            except Exception: pass
        return None


    def walk(t, parent, with_meshes, skip=None):
        go = t.m_GameObject.read(); me = len(nodes)
        n = {'name': go.m_Name, 'id': t.object_reader.path_id, 'parent': parent,
             'p': [t.m_LocalPosition.x, t.m_LocalPosition.y, t.m_LocalPosition.z],
             'r': [t.m_LocalRotation.x, t.m_LocalRotation.y, t.m_LocalRotation.z, t.m_LocalRotation.w],
             's': [t.m_LocalScale.x, t.m_LocalScale.y, t.m_LocalScale.z]}
        nodes.append(n)
        if with_meshes and go.m_IsActive and not (skip and skip(go.m_Name)):
            smr = comp(go, 'SkinnedMeshRenderer')
            if smr and smr.m_Mesh.m_PathID:
                k, _ = mesh_obj(smr.m_Mesh.read(), smr.m_Mesh.m_PathID)
                n.update(mesh=k, mats=[mat(m) for m in smr.m_Materials], bones=[b.m_PathID for b in smr.m_Bones], skinned=True)
            else:
                mf, mr = comp(go, 'MeshFilter'), comp(go, 'MeshRenderer')
                if mf and mr and mf.m_Mesh.m_PathID and mr.m_Enabled:
                    k, _ = mesh_obj(mf.m_Mesh.read(), mf.m_Mesh.m_PathID)
                    n.update(mesh=k, mats=[mat(m) for m in mr.m_Materials])
        for c in t.m_Children:
            try: walk(c.read(), me, with_meshes, skip)
            except Exception as e: print('child fail', e)
        return me


    # ---- skeleton from the player prefab (only the default body / head when not replaced)
    chosen = fit_hair(assets, [assets.parts[p] for p in JOB['parts']])
    slots = {p['slot'] for p in chosen}
    DEFAULT_KEEP = []
    if 'body' not in slots and 'naked' not in slots: DEFAULT_KEEP.append(r'_body_lod0$')
    if 'body' not in slots and 'naked' not in slots and 'bag' in slots: DEFAULT_KEEP.append(r'_strap(?:01)?_lod0$')
    if 'head' not in slots: DEFAULT_KEEP += [r'_head_lod0$', r'_head_eyebrows_lod0$', r'_head_eyelashes(?:01)?_lod0$']
    keep = re.compile('|'.join(DEFAULT_KEEP)) if DEFAULT_KEEP else None
    root_go = prefab(bundles[BASE[1]], BASE[0])
    walk(comp(root_go, 'Transform'), -1, True, skip=lambda nm: not (keep and keep.search(nm.lower())))


    def find_bones():
        def rec(t):
            go = t.m_GameObject.read()
            if re.search(r'_body_lod0$', go.m_Name.lower()):
                smr = comp(go, 'SkinnedMeshRenderer')
                if smr: return [b.m_PathID for b in smr.m_Bones]
            for c in t.m_Children:
                r = rec(c.read())
                if r: return r
        return rec(comp(root_go, 'Transform'))


    # FACT: the woman's default head has no brow material in the game's prefab (the game sets it at run time) = white blocks.
    # Head 1 is the same face: take its brow material.
    bare = [n for n in nodes if 'mesh' in n and 'eyebrow' in n['name'].lower() and not any(n['mats'])]
    if bare and default_head:
        o = by_id(default_head['id']); brows = resolve(o.assets_file, o.read_typetree().get('BrowsMaterial'))
        if brows:
            for n in bare: n['mats'] = [mat_obj(brows.read())]
        else: print('no brow material for the default head', flush=True)


    BONES = find_bones()
    print('bones', len(BONES), flush=True)
    byname = {n['name'].lower(): i for i, n in enumerate(nodes)}


    by_transform = {node['id']: i for i, node in enumerate(nodes)}
    root_file = comp(root_go, 'Transform').object_reader.assets_file
    lod0_routes, hand_route = {}, byname.get('weaponsubjoint')
    for member in root_go.m_Component:
        reader = member.component.deref()
        if reader.type.name != 'MonoBehaviour':
            continue
        tree = reader.read_typetree()
        if tree.get('_lods') and '<HairFilter>k__BackingField' in tree['_lods'][0]:
            lod0_routes = tree['_lods'][0]
        if '<UsableItemParent>k__BackingField' in tree:
            socket = resolve(root_file, tree['<UsableItemParent>k__BackingField'])
            if socket is not None:
                hand_route = by_transform.get(socket.path_id, hand_route)

    def renderer_anchor(field):
        renderer = resolve(root_file, lod0_routes.get(field))
        if renderer is None:
            return None
        t = comp(renderer.read().m_GameObject.read(), 'Transform')
        return by_transform.get(t.object_reader.path_id) if t else None

    anchors = {'hair': renderer_anchor('<HairFilter>k__BackingField'),
               'mask': renderer_anchor('<MaskFilter>k__BackingField'),
               'bag': renderer_anchor('<BagFilter>k__BackingField'),
               'head': renderer_anchor('<Head>k__BackingField'),
               'keychain': byname.get('keychain')}
    equipped = {}


    def lod0(v):
        return v[0] if isinstance(v, list) and v else v


    for p in chosen:
        o = by_id(p['id']); t = o.read_typetree(); f = o.assets_file
        if p.get('mat_id'):
            mo = by_id(p['mat_id']); mt = mo.read_typetree(); mats_list = mt.get('Materials', []); mf = mo.assets_file
        else:
            mt, mf = t, f
            mats_list = t.get('Materials') or ([t['Material']] if t.get('Material') else []) or ([t['BagMaterial']] if t.get('BagMaterial') else [])
        if mf is not f:  # material pointers belong to another file: resolve them there
            mats_list = [{'m_FileID': 0, 'm_PathID': resolve(mf, m).path_id, '_file': resolve(mf, m).assets_file} if resolve(mf, m) else None
                         for m in mats_list]
        def mats_for(lst):
            out = []
            for m in lst:
                if m and '_file' in m:
                    out.append(m['_file'].objects[m['m_PathID']])
                else:
                    out.append(resolve(f, m) if m else None)
            return out
        def add(ptr, mlist, label):
            o2 = resolve(f, ptr)
            if o2 is None: return
            M = o2.read(); k, (nsub, skinned) = mesh_obj(M, o2.path_id)
            names = [mat_obj(x.read()) if x else None for x in mlist]
            while len(names) < nsub: names.append(names[-1] if names else None)
            base = {'name': label, 'id': -len(nodes) - 1, 'p': [0, 0, 0], 'r': [0, 0, 0, 1], 's': [1, 1, 1], 'mesh': k, 'mats': names}
            if skinned:
                base.update(parent=0, bones=BONES, skinned=True)
            else:
                parent = anchors.get(p['slot'])
                if parent is None:
                    raise ValueError(f"No authored {p['slot']} attachment was found for this rig.")
                base.update(parent=parent, attach=True)
            index = len(nodes)
            nodes.append(base)
            return index
        mo_list = mats_for(mats_list)
        if not any(mo_list) and p['slot'] == 'beard':  # beards name their material by style
            style = re.sub(r'^beard_|_head_\d+$', '', p['name'])
            mo_list = sorted((o2 for o2 in f.objects.values() if o2.type.name == 'Material' and
                              o2.read().m_Name.startswith('m_beard_' + style + '_')), key=lambda o2: o2.read().m_Name)
        equipped[p['slot']] = add(lod0(t.get('Lods')), mo_list, p['name'])
        if 'bag' in slots and t.get('StrapLods') and lod0(t['StrapLods']).get('m_PathID'):  # strap only with a bag
            sm = resolve(f, t['StrapMaterial']) if t.get('StrapMaterial') else None
            add(lod0(t['StrapLods']), [sm] if sm else mo_list, p['name'] + '_strap')
        if p['slot'] == 'head':
            for fld, mfld in (('BrowsLods', 'BrowsMaterial'), ('EyelashesLods', 'BrowsMaterial')):
                if t.get(fld) and lod0(t[fld]).get('m_PathID'):
                    bm = resolve(f, t.get(mfld)) if t.get(mfld) else None
                    add(lod0(t[fld]), [bm] if bm else mo_list, p['name'] + '_' + fld[:-4].lower())
        print('part', p['slot'], p['name'], flush=True)

    def mesh_data(index):
        file = Path(od) / (nodes[index]['mesh'] + '.npz')
        with np.load(file) as archive:
            return {key: archive[key] for key in archive.files}

    def triangles(mesh):
        return np.concatenate([faces for key, faces in mesh.items() if re.fullmatch(r't\d+', key)])

    if equipped.get('mask') is not None or equipped.get('keychain') is not None:
        world = []
        for node in nodes:
            local = trs(node['p'], node['r'], node['s'])
            world.append(world[node['parent']] @ local if node['parent'] >= 0 else local)

    mask_index = equipped.get('mask')
    head_index = equipped.get('head', anchors['head'])
    if mask_index is not None and head_index is not None and 'mesh' in nodes[head_index]:
        mask, head = mesh_data(mask_index), mesh_data(head_index)
        head_to_mask = np.linalg.solve(world[mask_index], world[head_index])
        head_vertices = head['v'] @ head_to_mask[:3, :3].T + head_to_mask[:3, 3]
        mask['v'], correction = fit_facewear(head_vertices, triangles(head), mask['v'])
        node = nodes[mask_index]
        surfaces = [(name or '').lower() for name in node['mats']]
        has_daylight_glass = any('glass' in name and 'underwater' not in name for name in surfaces)
        if has_daylight_glass:
            for i, name in enumerate(surfaces):
                if 'underwater' in name and 'glass' in name and f't{i}' in mask:
                    mask[f't{i}'] = mask[f't{i}'][:0]
        node['mesh'] += '_fitted'
        np.savez(Path(od) / (node['mesh'] + '.npz'), **mask)
        print('headgear clearance:', int(np.count_nonzero(correction > .00025)),
              'vertices, max', round(float(correction.max(initial=0)) * 1000, 1), 'mm', flush=True)

    bag_index, charm_index = equipped.get('bag'), equipped.get('keychain')
    if bag_index is not None and charm_index is not None:
        bag = mesh_data(bag_index)
        charm = nodes[charm_index]
        bag_to_socket = np.linalg.solve(world[charm['parent']], world[bag_index])
        socket_in_bag = np.linalg.solve(bag_to_socket, [0, 0, 0, 1])[:3]
        surface = nearest_surface(bag['v'], triangles(bag), socket_in_bag)
        charm['p'] = (bag_to_socket @ np.r_[surface, 1])[:3].tolist()
        print('keychain placed on bag surface', flush=True)

    # ---- held equipment in the right hand
    if gun:
        hand = hand_route
        if hand is None: hand = next((i for i, n in enumerate(nodes) if n['name'] == 'Weapone1_jnt'), None)
        if hand is None: hand = next(i for i, n in enumerate(nodes) if n['name'].startswith('R_arm_3'))
        for i, n in enumerate(nodes):
            if n['name'] in ('Weapone1_jnt', 'WeaponSubJoint'): n['bone'] = True
        nodes[hand]['bone'] = True
        gr = prefab(bundles[gun['bundle']], gun['path'])
        gi = walk(comp(gr, 'Transform'), hand, True); GUN_START = gi
        nodes[gi].update(p=[0, 0, 0], r=[0, 0, 0, 1])
        for n in nodes[gi:]:
            if 'mesh' in n and not n.get('skinned'): n['attach'] = True
        if any(None in n['mats'] for n in nodes[gi:] if 'mesh' in n):
            skin, maps = gun_skin(gun['path'], bundles[gun['bundle']].get_objects() if hasattr(bundles[gun['bundle']], 'get_objects') else
                                  [o for f in bundles[gun['bundle']].files.values() if hasattr(f, 'objects') for o in f.objects.values()])
            if skin:
                mats[skin] = {'name': skin, 'col': {}, 'tex': {k: f for k, o in maps.items() if not (preview_textures and k not in preview_maps) and (f := tex(TexturePtr(o)))}}
                for n in nodes[gi:]:
                    if 'mesh' in n: n['mats'] = [x or skin for x in n['mats']]
        print('gun', gun['name'], flush=True)

    # ---- pose / animation from the game's clips
    G = 'Man' if JOB['gender'] == 'm' else 'Woman'
    clips = {}
    if gun or JOB.get('anim'):
        for o in (obj for file in SF.values() for obj in file.objects.values()):
            if o.type.name == 'AnimationClip':
                try: clips[o.peek_name()] = o
                except Exception: pass
    A = None
    GRIP = None
    def gun_length():
        import numpy as _np
        ext = 0
        for n in nodes[GUN_START:]:
            if 'mesh' in n and not re.search(r'_lod[1-9]$', n['name'], re.I):
                v = _np.load(os.path.join(od, n['mesh'] + '.npz'))['v']; ext = max(ext, float((v.max(0) - v.min(0)).max()))
        return ext
    def grip_clips(gun, G):
        folder = gun['path'].split('/')[4] if gun['path'].startswith('Assets/Content/Equipment/Weapons/') else ''
        own = [c for c in sorted(clips) if folder and c.startswith(f'{G}_{folder}_') and 'Idle' in c]
        kind = 'Pistol' if gun_length() < 0.38 else 'Rifle'
        if '/Grenades/' in gun['path']:
            return [f'{G}_Grenade_Walk_F', f'{G}_Grenade_Start_F']
        return own + [f'{G}_{kind}_Idle_Aiming', f'{G}_{kind}_Idle', f'{G}_Rifle_Idle_Aiming']
    def clip_frames(name, whole, frame=None):
        o = clips.get(name)
        if o is None: return None
        return anim.decode(o.read(), nodes, fps=30, whole=whole, frame=frame)
    # weapon grip: the weapon joint's hand-relative offset from the matching hold clip (frame 0)
    if gun:
        r = None
        for c in grip_clips(gun, G):
            r = clip_frames(c, False)
            if r: GRIP = c; break
        if r:
            w = next(i for i, n in enumerate(nodes) if n['name'] == 'Weapone1_jnt')
            p, q, sc = r[1].get(w, [[None, None, None]])[0]
            if p: nodes[w]['p'] = p
            if q: nodes[w]['r'] = q
    requested_clip = JOB.get('anim')
    if requested_clip == '@hold':
        if not GRIP:
            raise ValueError("No automatic hold pose was found. Choose an animation or use the rest position.")
        requested_clip = GRIP
    if requested_clip:
        r = clip_frames(requested_clip, bool(JOB.get('whole')), JOB.get('frame'))
        if not r or not r[1]:
            raise ValueError(f"The clip '{requested_clip}' has no usable tracks for this character.")
        nf, tracks = r[0], r[1]
        if gun:  # keep the grip fixed: the clip may animate the weapon joint differently per weapon
            tracks.pop(next((i for i, n in enumerate(nodes) if n['name'] == 'Weapone1_jnt'), None), None)
        A = {'grip': GRIP, 'fps': 30, 'frames': nf, 'total': r[5], 'frame': JOB.get('frame') or 0, 'name': requested_clip, 'tracks': {str(k): v for k, v in tracks.items()}}
        print('anim', requested_clip, nf, 'frames', len(tracks), 'tracks', flush=True)

    scene = {'nodes': nodes, 'mats': mats, 'character': True, 'anim': A}
    if skin_color: scene['skin'] = skin_color
    if tattoos:
        kept = preview_textures and preview_textures / f"tattoo_sheet_{JOB['gender']}.png"
        if kept and kept.is_file():
            from PIL import Image
            sheet = Image.open(kept)
        else:
            sheet = look_tool.sheet_texture(JOB['gender'], assets.parts, lambda cab: SF.get(cab) or assets.environment.find_file(cab)).read().image
            if kept:
                temp = kept.with_suffix(f'.{os.getpid()}.writing'); sheet.save(temp, format='PNG', compress_level=1); temp.replace(kept)
        scene['tattoo'] = look_tool.save_sheets(sheet, tattoos, od, 2048 if preview_textures else None)
        print('tattoos', sorted(tattoos), flush=True)
    if face:
        scene['face'] = look_tool.save_face(face, od, preview_textures)
        print('face', face, flush=True)

    with open(os.path.join(od, 'scene.json'), 'w', encoding='utf-8') as output:
        json.dump(scene, output)
    print('done nodes', len(nodes), 'meshes', len(meshes), 'mats', len(mats), f'{time.time()-t0:.0f}s', flush=True)


if __name__ == '__main__':
    assets = CharacterAssets(os.environ.get('ROBRUN_SOURCE', HERE))
    try:
        build_character(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')), assets)
    except ValueError as error:
        sys.exit(str(error))
    os._exit(0)
