MCACHE = {}
import bpy, json, os, traceback
import numpy as np
from mathutils import Matrix, Quaternion, Vector

C3 = np.array([[-1, 0, 0], [0, 0, -1], [0, 1, 0]], np.float64)
C4 = Matrix(((-1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
C4i = C4.inverted()

def u2b(m):  # unity 4x4 (mathutils) -> blender
    return C4 @ m @ C4i

def trs(n):
    x, y, z, w = n['r']
    return Matrix.LocRotScale(Vector(n['p']), Quaternion((w, x, y, z)), Vector(n['s']))

def load_img(d, f):
    p = os.path.join(d, f)
    return bpy.data.images.load(p, check_existing=True) if os.path.exists(p) else None

def srgb_lin(c):
    return [(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for x in c[:3]] + [1.0]

def car_paint(d, md, m):
    # Vertex-colour zones, same rule as the app preview (desktop_backend.paint_zones):
    # paint = R in [0.7, 0.9) and B >= 0.5 -> _MainColor; chrome = B in [0.7, 0.9) -> _AntichromeColor;
    # everything else (tyres, rims, plastics, engine, lights) keeps the base texture.
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'); L = nt.links.new
    col, t = md['col'], md['tex']
    vc = nt.nodes.new('ShaderNodeAttribute'); vc.attribute_name = 'VC'; vc.location = (-1400, 0)
    sp = nt.nodes.new('ShaderNodeSeparateColor'); sp.location = (-1200, 0); L(vc.outputs['Color'], sp.inputs['Color'])
    y = [0]
    def math(op, a, b):
        n = nt.nodes.new('ShaderNodeMath'); n.operation = op; n.location = (-1000, 300 - 120 * y[0]); y[0] += 1
        for k, v in ((0, a), (1, b)):
            if isinstance(v, (int, float)): n.inputs[k].default_value = v
            else: L(v, n.inputs[k])
        return n.outputs[0]
    R, B = sp.outputs[0], sp.outputs[2]
    paint = math('MULTIPLY', math('MULTIPLY', math('GREATER_THAN', R, 0.7), math('LESS_THAN', R, 0.9)), math('GREATER_THAN', B, 0.5))
    chrome = math('MULTIPLY', math('MULTIPLY', math('GREATER_THAN', B, 0.7), math('LESS_THAN', B, 0.9)), math('SUBTRACT', 1.0, paint))
    def mix(a, b, fac, x):
        n = nt.nodes.new('ShaderNodeMix'); n.data_type = 'RGBA'; n.location = (x, 200)
        L(fac, n.inputs['Factor'])
        for k, v in ((6, a), (7, b)):
            if isinstance(v, list): n.inputs[k].default_value = v
            else: L(v, n.inputs[k])
        return n.outputs[2]
    base = t.get('_BaseMap'); im = load_img(d, base) if base else None
    rest = [0.2, 0.2, 0.2, 1.0]
    if im:
        tx = nt.nodes.new('ShaderNodeTexImage'); tx.image = im; tx.location = (-1000, 600); rest = tx.outputs['Color']
    disk = math('MULTIPLY', math('GREATER_THAN', R, 0.9), math('LESS_THAN', B, 0.1))  # rims: (1, 1, 0) zone
    if not isinstance(rest, list):
        dk = nt.nodes.new('ShaderNodeMix'); dk.data_type = 'RGBA'; dk.blend_type = 'MULTIPLY'; dk.location = (-800, 600)
        L(disk, dk.inputs['Factor']); L(rest, dk.inputs[6]); dk.inputs[7].default_value = srgb_lin(col['_DiskColor'])
        rest = dk.outputs[2]
    body = srgb_lin(col['_MainColor'])
    c = mix(rest, body, paint, -600)
    pim = load_img(d, t['_PrintMap']) if t.get('_PrintMap') else None  # FACT: _UsingPrint material, print laid out on UV3
    if pim:  # police livery; colours taken as-is from the print (INFERENCE: game's print mask not known)
        uvn = nt.nodes.new('ShaderNodeUVMap'); uvn.uv_map = 'UV3'; uvn.location = (-1600, 900)
        pt = nt.nodes.new('ShaderNodeTexImage'); pt.image = pim; pt.location = (-1400, 900); L(uvn.outputs[0], pt.inputs[0])
        G = sp.outputs[1]
        panel = math('MULTIPLY', math('MULTIPLY', math('GREATER_THAN', R, 0.7), math('GREATER_THAN', G, 0.7)), math('GREATER_THAN', B, 0.7))
        c = mix(c, pt.outputs['Color'], panel, -500)
    c = mix(c, srgb_lin(col.get('_AntichromeColor', [0.1] * 3)), chrome, -400)
    L(c, bsdf.inputs['Base Color'])
    rough = math('SUBTRACT', 0.6, math('MULTIPLY', paint, 0.35))  # glossy paint, duller rest
    L(rough, bsdf.inputs['Roughness'])
    L(chrome, bsdf.inputs['Metallic'])
    if 'Coat Weight' in bsdf.inputs: L(paint, bsdf.inputs['Coat Weight'])
    return m

def make_terrain(d, md, m, nt, bsdf):
    """Kefir terrain: 5 ground layers tiled over the world, mixed by a splat map (R,G,B,A = layers 1-4)."""
    T = md['terrain']; L = nt.links.new; W = T['world']
    pos = nt.nodes.new('ShaderNodeNewGeometry'); pos.location = (-1700, 0)
    sep = nt.nodes.new('ShaderNodeSeparateXYZ'); sep.location = (-1500, 0); L(pos.outputs['Position'], sep.inputs[0])
    uv = nt.nodes.new('ShaderNodeCombineXYZ'); uv.location = (-1300, 0)  # Unity x = -Blender x, Unity z = -Blender y
    for ax, o, out in ((0, T['origin'][0], 'X'), (1, T['origin'][1], 'Y')):
        mul = nt.nodes.new('ShaderNodeMath'); mul.operation = 'MULTIPLY_ADD'; mul.location = (-1400, 200 - 200 * ax)
        L(sep.outputs[out], mul.inputs[0]); mul.inputs[1].default_value = -1.0 / W; mul.inputs[2].default_value = -o / W
        L(mul.outputs[0], uv.inputs[ax])
    def tex(path, x, y, scale=None, srgb=True):
        im = load_img(d, path)
        if im is None: return None
        if not srgb: im.colorspace_settings.name = 'Non-Color'
        im.alpha_mode = 'CHANNEL_PACKED'
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (x, y)
        if scale:
            mp = nt.nodes.new('ShaderNodeMapping'); mp.location = (x - 250, y); mp.inputs['Scale'].default_value = (scale, scale, 1)
            L(uv.outputs[0], mp.inputs[0]); L(mp.outputs[0], n.inputs[0])
        else:
            L(uv.outputs[0], n.inputs[0])
        return n
    splat = tex(T['splat'], -900, -500, srgb=False)
    sp = nt.nodes.new('ShaderNodeSeparateColor'); sp.location = (-600, -500)
    if splat: L(splat.outputs['Color'], sp.inputs['Color'])
    color = None
    for i, path in enumerate(T['layers']):
        n = tex(path, -900, 600 - 300 * i, scale=T['tiling'][i]) if path else None
        if n is None: continue
        if color is None:
            color = n.outputs['Color']; continue
        mix = nt.nodes.new('ShaderNodeMix'); mix.data_type = 'RGBA'; mix.location = (-300 + 150 * i, 300)
        L(sp.outputs[i - 1] if i < 4 else splat.outputs['Alpha'], mix.inputs['Factor'])
        L(color, mix.inputs[6]); L(n.outputs['Color'], mix.inputs[7]); color = mix.outputs[2]
    if color is not None: L(color, bsdf.inputs['Base Color'])
    bsdf.inputs['Roughness'].default_value = 0.9
    return m


def make_mat(d, md, tag):
    name = f'{tag}_{md["name"]}'
    old = bpy.data.materials.get(name)
    if old and old.get('rr_src') == d: return old  # same export: share it; a newer export gets a fresh material
    m = bpy.data.materials.new(name); m.use_nodes = True; m['rr_src'] = d
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    if md.get('terrain'): return make_terrain(d, md, m, nt, bsdf)
    t = md['tex']
    base = t.get('_BaseMap') or t.get('_MainTex') or t.get('_BaseColorMap')
    col = md.get('col', {})
    if '_MainColor' in col and '_DiskColor' in col:  # Rob Run car paint (skin = these colours)
        return car_paint(d, md, m)
    shader = md.get('shader') or ''
    if 'Kefir_Decor_Transparent' in shader:  # window glass: tint + opacity in _Color (FACT: game material)
        c = col.get('_Color') or col.get('_OpacityColor') or [0.7, 0.75, 0.8, 0.35]
        bsdf.inputs['Base Color'].default_value = srgb_lin(c)
        bsdf.inputs['Alpha'].default_value = max(0.15, min(1.0, c[3]))
        bsdf.inputs['Roughness'].default_value = 0.04; bsdf.inputs['Metallic'].default_value = 0.0
        return m
    if 'SkyscraperSurface' in shader:  # fake office facade: solid tinted reflective glass
        c = col.get('_GlassBaseColor') or [0.38, 0.58, 0.65, 1]
        bsdf.inputs['Base Color'].default_value = srgb_lin(c)
        bsdf.inputs['Roughness'].default_value = 0.06; bsdf.inputs['Metallic'].default_value = 0.0
        return m
    if base and '_HairColorR' in col and (im := load_img(d, base)):  # hair cards: grey strands tinted by hair colour
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-800, 300)
        bw_ = nt.nodes.new('ShaderNodeRGBToBW'); bw_.location = (-550, 350)
        mix = nt.nodes.new('ShaderNodeMix'); mix.data_type = 'RGBA'; mix.blend_type = 'MULTIPLY'; mix.location = (-300, 350)
        mix.inputs['Factor'].default_value = 1.0
        hk = [k for k in ('_HairColorR', '_HairColorG', '_HairColorB', '_HairColorA') if k in col]
        brow = any(w in md['name'].lower() for w in ('brow', 'lash'))
        tint = [sum(col[k][c] for k in hk) / len(hk) * (0.4 if brow else 1.6) for c in range(3)] + [1]
        mix.inputs[7].default_value = tint
        nt.links.new(n.outputs['Color'], bw_.inputs[0]); nt.links.new(bw_.outputs[0], mix.inputs[6])
        nt.links.new(mix.outputs[2], bsdf.inputs['Base Color']); nt.links.new(n.outputs['Alpha'], bsdf.inputs['Alpha'])
        bsdf.inputs['Roughness'].default_value = 0.55; bsdf.inputs['Metallic'].default_value = 0
        if brow:  # brow cards shone white in Blender: matte, little specular
            bsdf.inputs['Roughness'].default_value = 0.85
            if 'Specular IOR Level' in bsdf.inputs: bsdf.inputs['Specular IOR Level'].default_value = 0.1
        return m
    TINTED = ('Kefir_Solid', 'Kefir_City_Solid_Mask_Blend', 'Kefir_Decor_WindAnimated', 'Kefir_Decor_Seafront',
              'Kefir_Decor_Decal', 'Kefir_Decor_TrafficLights', 'Kefir_Character_Misc')
    SEE_THROUGH = ('Kefir_Decor_Bush', 'Kefir_Decor_WindAnimated', 'Tile_GradientPaint', 'Kefir_Decor_Decal', 'Kefir_VFX')
    if any(k in shader for k in ('Building_Decal_MaskSwitch', 'TransitionBillboard', 'StencilCleaner')):
        bsdf.inputs['Alpha'].default_value = 0.0  # drawn from data we don't export (masks / screen effects): hide, don't show grey cards
        return m
    if 'Kefir_Pools' in shader or 'FallWater' in shader:  # water
        c = col.get('_WaterTintColor') or col.get('_BaseColor') or [0.3, 0.6, 0.7, 1]
        bsdf.inputs['Base Color'].default_value = srgb_lin(c); bsdf.inputs['Roughness'].default_value = 0.02
        bsdf.inputs['Transmission Weight'].default_value = 0.85
        return m
    if base and (im := load_img(d, base)):
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-500, 300)
        tint = col.get('_BaseColor') or (col.get('_Color') if 'Decal' in shader else None)
        if tint and any(k in shader for k in TINTED) and min(tint[:3]) < 0.99:
            # FACT: one texture is shared by several colour variants (Plaster_01_WhiteWarm / _Blue / _Mustard): tint = _BaseColor
            mul = nt.nodes.new('ShaderNodeMix'); mul.data_type = 'RGBA'; mul.blend_type = 'MULTIPLY'; mul.location = (-250, 350)
            mul.inputs['Factor'].default_value = 1.0; mul.inputs[7].default_value = srgb_lin(tint)
            nt.links.new(n.outputs['Color'], mul.inputs[6]); nt.links.new(mul.outputs[2], bsdf.inputs['Base Color'])
        else:
            nt.links.new(n.outputs['Color'], bsdf.inputs['Base Color'])
        low = md['name'].lower()
        if (md.get('cutout') is not None or any(k in shader for k in SEE_THROUGH)
                or any(w in low for w in ('brow', 'lash', 'hair', 'beard', 'bristle', 'transparent', 'cutout', 'fur'))
                or (not shader and 'glass' in low)):
            nt.links.new(n.outputs['Alpha'], bsdf.inputs['Alpha'])
    elif col.get('_BaseColor') or col.get('_Color'):
        bsdf.inputs['Base Color'].default_value = srgb_lin(col.get('_BaseColor') or col.get('_Color'))
    nrm = t.get('_BumpMap') or t.get('_NormalMap')
    if nrm and (im := load_img(d, nrm)):
        im.colorspace_settings.name = 'Non-Color'
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-1000, -300)
        n.image.alpha_mode = 'CHANNEL_PACKED'
        # Rob Run normals are DXT5nm: X in alpha, Y in green, Z rebuilt
        sp = nt.nodes.new('ShaderNodeSeparateColor'); sp.location = (-800, -400)
        cb = nt.nodes.new('ShaderNodeCombineColor'); cb.location = (-550, -350)
        nt.links.new(n.outputs['Color'], sp.inputs['Color'])
        nt.links.new(n.outputs['Alpha'], cb.inputs[0]); nt.links.new(sp.outputs[1], cb.inputs[1]); cb.inputs[2].default_value = 1.0
        nm = nt.nodes.new('ShaderNodeNormalMap'); nm.location = (-300, -300)
        nt.links.new(cb.outputs['Color'], nm.inputs['Color']); nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
    msk = t.get('_MaskMap')
    if msk and (im := load_img(d, msk)):
        im.colorspace_settings.name = 'Non-Color'
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-800, 0)
        sp = nt.nodes.new('ShaderNodeSeparateColor'); sp.location = (-500, 0)
        inv = nt.nodes.new('ShaderNodeMath'); inv.operation = 'SUBTRACT'; inv.inputs[0].default_value = 1; inv.location = (-300, 0)
        nt.links.new(n.outputs['Color'], sp.inputs['Color'])
        nt.links.new(sp.outputs[0], bsdf.inputs['Metallic'])
        smooth = sp.outputs[2] if '_MAS' in msk else sp.outputs[1]  # _MSA = metal/smooth/AO, _MAS = metal/AO/smooth
        nt.links.new(smooth, inv.inputs[1])
        if '_SSSMap' in t or '_Skin' in msk:  # skin + eyes: game uses a matcap glint, not real mirror reflections
            inv.use_clamp = True; mr = nt.nodes.new('ShaderNodeMapRange'); mr.location = (-150, 0)
            mr.inputs['To Min'].default_value = 0.4; nt.links.new(inv.outputs[0], mr.inputs['Value'])
            nt.links.new(mr.outputs['Result'], bsdf.inputs['Roughness'])
            for k in ('Specular IOR Level',):
                if k in bsdf.inputs: bsdf.inputs[k].default_value = 0.3
        else:
            nt.links.new(inv.outputs[0], bsdf.inputs['Roughness'])
    if 'glass' in md['name'].lower() and not shader:  # no shader info (older exports, vehicles): guess by name
        bsdf.inputs['Transmission Weight'].default_value = 1.0; bsdf.inputs['Roughness'].default_value = 0.05
    return m

def _brow_colours(mats):
    """Brows/lashes are grey cards tinted at run time; the export keeps the white default (= white brows).
    Give them the equipped hair's colour, or a dark brown when the character has no tinted hair."""
    keys = ('_HairColorR', '_HairColorG', '_HairColorB', '_HairColorA')
    def white(c): return all(min(c.get(k, [1, 1, 1])[:3]) > 0.98 for k in keys if k in c)
    hair = next((m['col'] for m in mats.values() if '_HairColorR' in m.get('col', {}) and not white(m['col'])
                 and not any(w in m['name'].lower() for w in ('brow', 'lash'))), None)
    for m in mats.values():
        c = m.get('col', {})
        if '_HairColorR' in c and white(c) and any(w in m['name'].lower() for w in ('brow', 'lash')):
            for k in keys:
                if k in c: c[k] = list(hair[k]) if hair and k in hair else [0.09, 0.06, 0.045, 1.0]


def build(d, tag):
    J = json.load(open(os.path.join(d, 'scene.json')))
    _brow_colours(J.get('mats', {}))
    nodes = J['nodes']; byid = {n['id']: i for i, n in enumerate(nodes)}
    W = []
    for n in nodes:
        m = trs(n); W.append(m if n['parent'] < 0 else W[n['parent']] @ m)
    col = bpy.data.collections.new(tag); bpy.context.scene.collection.children.link(col)
    root = None  # no wrapper empty (Ilm's rule): objects sit loose in their collection
    out = {'col': col, 'W': W, 'nodes': nodes}
    import re
    dropped = {'lower LOD name': 0, 'first-person / stencil copy': 0, 'mirrored reflection copy': 0}
    for i, n in enumerate(nodes):
        if 'mesh' not in n: continue
        if re.search(r'_lod[1-9]$', n['name'], re.I): dropped['lower LOD name'] += 1; continue  # keep the best LOD only
        if 'DoubleRenderer' in n['name']: dropped['mirrored reflection copy'] += 1; continue  # Rob Run SSR helper, drawn flipped under the car
        mn = [m or '' for m in n.get('mats', [])]
        if mn and all(('FPV' in m or 'Stencil' in m) for m in mn): dropped['first-person / stencil copy'] += 1; continue
        ck = (n['mesh'], tuple(n.get('mats', [])))
        try: cached = MCACHE.get(ck) if not (n.get('skinned') or n.get('attach')) else None; cached and cached.name
        except ReferenceError: cached = None
        if cached:
            ob = bpy.data.objects.new(n['name'], MCACHE[ck]); col.objects.link(ob)
            ob.matrix_basis = u2b(W[i]); continue
        A = np.load(os.path.join(d, n['mesh'] + '.npz'))
        v = A['v'].astype(np.float64) @ C3.T
        tris = [A[k] for k in sorted((k for k in A.files if k.startswith('t') and k[1:].isdigit()), key=lambda k: int(k[1:]))]
        faces, fmat = [], []
        for si, t in enumerate(tris):
            faces.append(t[:, ::-1]); fmat += [si] * len(t)
        F = np.concatenate(faces) if faces else np.zeros((0, 3), int)
        me = bpy.data.meshes.new(n['name'])
        me.from_pydata(v.tolist(), [], F.tolist())
        if 'uv' in A.files:
            uv = A['uv']; lay = me.uv_layers.new(name='UV0')
            li = np.zeros(len(me.loops), int); me.loops.foreach_get('vertex_index', li)
            u = uv[li].copy(); u[:, 1] = u[:, 1]  # unity uv origin bottom-left like blender
            lay.data.foreach_set('uv', u.ravel())
        if 'uv3' in A.files:  # car print (livery) UVs: Kefir_Vehicle_Paint reads the print on UV3
            lay3 = me.uv_layers.new(name='UV3')
            li3 = np.zeros(len(me.loops), int); me.loops.foreach_get('vertex_index', li3)
            lay3.data.foreach_set('uv', A['uv3'][li3].ravel())
        if 'vc' in A.files:  # vehicle paint zones (raw values, no colour management)
            ca = me.color_attributes.new('VC', 'FLOAT_COLOR', 'POINT')
            ca.data.foreach_set('color', (A['vc'].astype(np.float32) / 255).ravel())
        me.polygons.foreach_set('material_index', fmat)
        if 'n' in A.files:
            nn = A['n'].astype(np.float64) @ C3.T
            me.normals_split_custom_set_from_vertices(nn.tolist())
        for mn in n.get('mats', []):
            try: mat = make_mat(d, J['mats'][mn], tag) if mn and mn in J['mats'] else None
            except Exception: traceback.print_exc(); mat = None  # one bad material must not stop the whole import
            me.materials.append(mat)
        MCACHE[ck] = me
        ob = bpy.data.objects.new(n['name'], me); col.objects.link(ob)
        ob.matrix_basis = u2b(W[i])
        if n.get('skinned'): out.setdefault('skinned', []).append((ob, n, A, i))
        if n.get('attach'): out.setdefault('attach', []).append((ob, i))
    wanted = sum(1 for n in nodes if 'mesh' in n)
    made = len([o for o in col.objects])
    out['report'] = ((J.get('report') or {}).get('text', '') +
                     f"\nBlender built {made} of {wanted} meshes" +
                     ''.join(f"; skipped {v} {k}" for k, v in dropped.items() if v) + '.')
    out['missing'] = (J.get('report') or {}).get('missing', 0) + max(0, wanted - made - sum(dropped.values()))
    return out

def rig(info, tag):
    """armature from the first skinned mesh's bind poses"""
    sk = info['skinned']; nodes = info['nodes']; W = info['W']
    byid = {n['id']: i for i, n in enumerate(nodes)}
    ob0, n0, A0, i0 = sk[0]
    bw = {}  # bone node index -> world matrix at bind
    for ob, n, A, i in sk:
        if 'bp' not in A.files: continue
        used = set(np.unique(A['bi'][A['bw'] > 0]).tolist()) if 'bi' in A.files else set()
        for bi, pid in enumerate(n['bones']):  # only meshes that really use a bone know its bind pose
            if pid in byid and bi in used and byid[pid] not in bw:
                bw[byid[pid]] = W[i] @ Matrix(A['bp'][bi].tolist()).inverted()
    # bones no mesh uses: hang them off their parent with the prefab offset
    for ob, n, A, i in sk:
        for pid in n['bones']:
            k = byid.get(pid)
            if k is not None and k not in bw:
                chain = []; p = k
                while p >= 0 and p not in bw: chain.append(p); p = nodes[p]['parent']
                M = bw[p] if p >= 0 else Matrix.Identity(4)
                for c in reversed(chain):
                    M = M @ trs(nodes[c]) if p >= 0 or c != chain[-1] else W[c]
                    bw[c] = M
    # bind-pose world for any node: nearest skinned ancestor's bind world @ prefab-local chain below it
    def bindw(k):
        if k in bw: return bw[k]
        p = nodes[k]['parent']
        if p < 0: return W[k]
        return bindw(p) @ trs(nodes[k])
    for k, n in enumerate(nodes):  # extra bones the add-on needs (weapon socket)
        if n.get('bone'):  # its skin bind pose is a dummy at the origin: rebuild from the hand
            bw.pop(k, None); bw[k] = bindw(k)
    # include ancestors so hierarchy stays connected
    for k in list(bw):
        p = nodes[k]['parent']
        while p >= 0 and p not in bw:
            bw[p] = W[p]; p = nodes[p]['parent']
    info['bw'] = bw
    arm = bpy.data.armatures.new(tag + '_rig'); ao = bpy.data.objects.new(tag + '_rig', arm)
    info['col'].objects.link(ao)
    bpy.context.view_layer.objects.active = ao
    for o in bpy.context.selected_objects: o.select_set(False)
    ao.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    eb = {}
    for k in sorted(bw):
        b = arm.edit_bones.new(nodes[k]['name'])
        M = u2b(bw[k]); M.normalize() if False else None
        loc, rot, _ = M.decompose()
        b.head = loc; b.tail = loc + rot @ Vector((0, 0.04, 0)); b.align_roll(rot @ Vector((0, 0, 1)))
        eb[k] = b
    for k, b in eb.items():
        p = nodes[k]['parent']
        while p >= 0 and p not in eb: p = nodes[p]['parent']
        if p >= 0: b.parent = eb[p]
    bpy.ops.object.mode_set(mode='OBJECT')
    for ob, n, A, i in sk:
        if 'bi' not in A.files: continue
        names = [nodes[byid[p]]['name'] if p in byid else f'bone{j}' for j, p in enumerate(n['bones'])]
        groups = [ob.vertex_groups.new(name=nm) for nm in names]
        bi, w = A['bi'], A['bw']
        for vi in range(len(bi)):
            for j in range(bi.shape[1]):
                if w[vi, j] > 0: groups[bi[vi, j]].add([vi], float(w[vi, j]), 'ADD')
        mw = ob.matrix_world.copy(); ob.parent = ao; ob.matrix_world = mw
        md = ob.modifiers.new('Armature', 'ARMATURE'); md.object = ao
        md.use_deform_preserve_volume = True  # no pinched joints
        ob.data.shade_smooth()  # flat faces showed as triangles when a joint bends
        # game meshes come in pieces split at texture seams: weld them so joints bend as one surface
        if 'head' not in ob.name.lower():  # heads keep lip and eyelid splits
            import bmesh
            bm = bmesh.new(); bm.from_mesh(ob.data)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
            bm.to_mesh(ob.data); bm.free()
            # stored normals differ per piece: they made lighting steps at seams
            if 'custom_normal' in ob.data.attributes:
                ob.data.attributes.remove(ob.data.attributes['custom_normal'])
            elif ob.data.has_custom_normals:
                with bpy.context.temp_override(object=ob): bpy.ops.mesh.customdata_custom_splitnormals_clear()
        if 'head' not in ob.name.lower():  # faces keep their shape; bodies get rounder joints
            cs = ob.modifiers.new('RR smooth', 'CORRECTIVE_SMOOTH')  # rounds elbows and knees
            cs.rest_source = 'ORCO'; cs.smooth_type = 'LENGTH_WEIGHTED'; cs.iterations = 6
            cs.factor = 0.5; cs.use_only_smooth = True
            # leave open edges (neck, cuffs) where they are, or a gap opens to the next mesh
            import bmesh
            bm = bmesh.new(); bm.from_mesh(ob.data); edge = {v.index for v in bm.verts if v.is_boundary}
            near = {e.other_vert(v).index for v in bm.verts if v.index in edge for e in v.link_edges} - edge
            bm.free()
            vg = ob.vertex_groups.new(name='RR smooth')
            vg.add([i for i in range(len(ob.data.vertices)) if i not in edge and i not in near], 1.0, 'REPLACE')
            if near: vg.add(list(near), 0.4, 'REPLACE')
            cs.vertex_group = 'RR smooth'
        # game meshes are low-poly: bent joints and the neck show flat triangles
        if not any(k in ob.name.lower() for k in ('brow', 'beard', 'lash', 'hair')):  # cards stay as they are
            sd = ob.modifiers.new('RR subdiv', 'SUBSURF'); sd.levels = 0; sd.render_levels = 2  # viewport 1 cost ~40 ms per move
            sd.uv_smooth = 'PRESERVE_BOUNDARIES'
    # rigid parts (hair, masks, gun): follow the nearest bone above them
    for ob, k in info.get('attach', []):
        p = nodes[k]['parent']
        while p >= 0 and p not in eb: p = nodes[p]['parent']
        if p < 0: continue
        mw = u2b(bindw(k))  # place by the bind pose, not the prefab pose
        ob.parent = ao; ob.parent_type = 'BONE'; ob.parent_bone = nodes[p]['name']
        bpy.context.view_layer.update()
        ob.matrix_world = mw
    unify_skin([ob for ob, *_ in sk])
    polish_skin([ob for ob, *_ in sk], [ob for ob, _ in info.get('attach', [])])
    tidy_bones(ao)
    # the game turns the forearm twist bones with the hand; do the same here
    for side in 'RL':
        tw, hand = f'{side}_armTwist_jnt', f'{side}_arm_3_jnt'
        if tw in ao.pose.bones and hand in ao.pose.bones:
            c = ao.pose.bones[tw].constraints.new('COPY_ROTATION'); c.name = 'RR twist'
            c.target, c.subtarget = ao, hand
            c.use_x, c.use_y, c.use_z = True, False, False
            c.owner_space = c.target_space = 'LOCAL'; c.mix_mode = 'ADD'; c.influence = 0.6
    return ao



def animate(info, ao, A):
    """key the game clip onto the rig (pose bone basis per frame)"""
    nodes, bw = info['nodes'], info['bw']
    tracks = {int(k): v for k, v in A['tracks'].items()}
    idx = {nodes[k]['name']: k for k in bw}
    bones = [b for b in ao.data.bones]  # parents come before children
    sc = bpy.context.scene
    if A['frames'] > 1:  # a single chosen frame leaves the scene's range alone
        sc.render.fps = A['fps']; sc.frame_start = 1; sc.frame_end = A['frames']
    ao.animation_data_create()
    act = bpy.data.actions.new(A['name']); ao.animation_data.action = act
    rest_local = {}
    for k in bw:
        p = nodes[k]['parent']
        while p >= 0 and p not in bw: p = nodes[p]['parent']
        rest_local[k] = (bw[p].inverted() @ bw[k]) if p >= 0 else bw[k]
    for f in range(A['frames']):
        world = {}
        for b in bones:
            k = idx.get(b.name)
            if k is None: continue
            p = nodes[k]['parent']
            while p >= 0 and p not in bw: p = nodes[p]['parent']
            L = rest_local[k]
            if k in tracks:
                pp, rr, ss = tracks[k][f]
                lo, ro, so = L.decompose()
                loc = Vector(pp) if pp else lo
                rot = Quaternion((rr[3], rr[0], rr[1], rr[2])) if rr else ro
                scl = Vector(ss) if ss else so
                L = Matrix.LocRotScale(loc, rot, scl)
            world[k] = (world[p] @ L) if p >= 0 and p in world else (bw[p] @ L if p >= 0 else L)
        for b in bones:
            k = idx.get(b.name)
            if k is None or k not in world: continue
            pb = ao.pose.bones[b.name]
            M = u2b(world[k]); M = Matrix.LocRotScale(M.to_translation(), M.to_quaternion(), Vector((1, 1, 1)))
            if b.parent:
                kp = idx[b.parent.name]
                Mp = u2b(world[kp]) if kp in world else b.parent.matrix_local
                Mp = Matrix.LocRotScale(Mp.to_translation(), Mp.to_quaternion(), Vector((1, 1, 1)))
                basis = (b.parent.matrix_local.inverted() @ b.matrix_local).inverted() @ Mp.inverted() @ M
            else:
                basis = b.matrix_local.inverted() @ M
            pb.rotation_mode = 'QUATERNION'
            pb.matrix_basis = basis
            if A['frames'] > 1:
                pb.keyframe_insert('location', frame=f + 1); pb.keyframe_insert('rotation_quaternion', frame=f + 1)
    return act


def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def unify_skin(meshes):
    """One skin tone for all skin (MSA alpha = skin mask), like the game: texture pieces differ slightly."""
    mats = {m for ob in meshes for m in ob.data.materials
            if m and m.use_nodes and any(k in m.name.lower() for k in ('body', 'head', 'naked'))}
    tone = None
    for m in sorted(mats, key=lambda m: 'head' not in m.name.lower()):
        imgs = {k: next((n.image for n in m.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image
                         and k in n.image.name), None) for k in ('BaseMap', 'MSA')}
        if not all(imgs.values()): continue
        b, k = imgs['BaseMap'], imgs['MSA']
        px, mk = b.pixels[:], k.pixels[:]
        bw, bh, kw, kh = b.size[0], b.size[1], k.size[0], k.size[1]
        acc, n = [0.0, 0.0, 0.0], 0
        for y in range(0, bh, 8):
            for x in range(0, bw, 8):
                if mk[((y * kh // bh) * kw + x * kw // bw) * 4 + 3] > 0.5:
                    i = (y * bw + x) * 4; acc = [acc[c] + px[i + c] for c in range(3)]; n += 1
        if n: tone = [_lin(v / n) for v in acc]; break
    if not tone: return
    L0 = max(0.2126 * tone[0] + 0.7152 * tone[1] + 0.0722 * tone[2], 1e-3)
    for m in mats:
        nt = m.node_tree; N = nt.nodes
        bsdf = next((n for n in N if n.type == 'BSDF_PRINCIPLED'), None)
        msa = next((n for n in N if n.type == 'TEX_IMAGE' and n.image and 'MSA' in n.image.name), None)
        if not bsdf or not msa or not bsdf.inputs['Base Color'].links or N.get('RR skin'): continue
        src = bsdf.inputs['Base Color'].links[0].from_socket
        bw = N.new('ShaderNodeRGBToBW'); nt.links.new(src, bw.inputs[0])
        ma = N.new('ShaderNodeMath'); ma.operation = 'MULTIPLY_ADD'
        nt.links.new(bw.outputs[0], ma.inputs[0]); ma.inputs[1].default_value = 0.2 / L0; ma.inputs[2].default_value = 0.8
        cc = N.new('ShaderNodeCombineColor')
        for i in range(3): nt.links.new(ma.outputs[0], cc.inputs[i])
        rgb = N.new('ShaderNodeRGB'); rgb.outputs[0].default_value = (*tone, 1)
        mul = N.new('ShaderNodeMix'); mul.data_type = 'RGBA'; mul.blend_type = 'MULTIPLY'; mul.inputs['Factor'].default_value = 1
        nt.links.new(rgb.outputs[0], mul.inputs[6]); nt.links.new(cc.outputs[0], mul.inputs[7])
        mr = N.new('ShaderNodeMapRange'); mr.inputs['From Min'].default_value = 0.3; mr.inputs['From Max'].default_value = 0.6
        nt.links.new(msa.outputs['Alpha'], mr.inputs['Value'])
        # only skin-coloured pixels: the mask also covers fabric fibres at cuffs and collars
        sep = N.new('ShaderNodeSeparateColor'); nt.links.new(src, sep.inputs[0])
        div = N.new('ShaderNodeMath'); div.operation = 'DIVIDE'
        nt.links.new(sep.outputs[1], div.inputs[0]); nt.links.new(sep.outputs[0], div.inputs[1])
        gate = N.new('ShaderNodeMapRange'); gate.name = 'RR skin gate'
        gate.inputs['From Min'].default_value = 0.2; gate.inputs['From Max'].default_value = 0.32
        nt.links.new(div.outputs[0], gate.inputs['Value'])
        both = N.new('ShaderNodeMath'); both.operation = 'MULTIPLY'
        nt.links.new(mr.outputs[0], both.inputs[0]); nt.links.new(gate.outputs[0], both.inputs[1])
        mix = N.new('ShaderNodeMix'); mix.name = 'RR skin'; mix.data_type = 'RGBA'
        nt.links.new(both.outputs[0], mix.inputs['Factor']); nt.links.new(src, mix.inputs[6]); nt.links.new(mul.outputs[2], mix.inputs[7])
        nt.links.new(mix.outputs[2], bsdf.inputs['Base Color'])


def _skin_guard(img, grow=4):
    """Skin mask (MSA alpha) grown a few pixels, so baked normals soften right up to necklines and cuffs."""
    name = img.name + ' skin guard'
    if name in bpy.data.images: return bpy.data.images[name]
    w, h = img.size
    px = np.empty(w * h * 4, np.float32); img.pixels.foreach_get(px)
    a = px.reshape(h, w, 4)[:, :, 3]
    pad = np.pad(a, grow, mode='edge'); g = a.copy()
    for dy in range(-grow, grow + 1):
        for dx in range(-grow, grow + 1):
            if dy * dy + dx * dx <= grow * grow:
                np.maximum(g, pad[grow + dy:grow + dy + h, grow + dx:grow + dx + w], out=g)
    out = bpy.data.images.new(name, w, h, alpha=False, is_data=True)
    out.colorspace_settings.name = 'Non-Color'
    o = np.ones((h, w, 4), np.float32); o[:, :, :3] = g[:, :, None]
    out.pixels.foreach_set(o.ravel()); out.update(); out.pack()
    return out


def polish_skin(meshes, rigid=()):
    """Seam repair (see BLENDER_CHARACTER_SEAM_REPAIR): baked normals drew dark lines at necklines and
    cuffs, so soften them on skin; add skin subsurface, fabric sheen, and smooth coated helmets."""
    def mathn(nt, op, a, b):
        n = nt.nodes.new('ShaderNodeMath'); n.operation = op
        for sock, v in zip(n.inputs, (a, b)):
            if isinstance(v, bpy.types.NodeSocket): nt.links.new(v, sock)
            else: sock.default_value = v
        return n.outputs[0]
    done = set()
    for ob in meshes:
        head = 'head' in ob.name.lower()
        for m in ob.data.materials:
            if not m or m in done or not m.use_nodes: continue
            nt = m.node_tree; N = nt.nodes
            mix = N.get('RR skin'); bsdf = next((n for n in N if n.type == 'BSDF_PRINCIPLED'), None)
            if not mix or not bsdf or N.get('RR polish') or not mix.inputs['Factor'].links: continue
            done.add(m)
            skin = mix.inputs['Factor'].links[0].from_socket
            N.new('NodeFrame').name = 'RR polish'  # marker: polish once
            target = 0.46 if head else 0.09  # normal strength left on skin
            nm = next((n for n in N if n.type == 'NORMAL_MAP'), None)
            msa = next((n for n in N if n.type == 'TEX_IMAGE' and n.image and 'MSA' in n.image.name), None)
            if nm:
                guard = skin
                if not head and msa:
                    try:
                        t = N.new('ShaderNodeTexImage'); t.image = _skin_guard(msa.image); t.label = 'Skin normal guard'
                        if msa.inputs['Vector'].links: nt.links.new(msa.inputs['Vector'].links[0].from_socket, t.inputs['Vector'])
                        guard = t.outputs['Color']
                    except Exception: traceback.print_exc()
                nt.links.new(mathn(nt, 'SUBTRACT', 1.0, mathn(nt, 'MULTIPLY', guard, 1.0 - target)), nm.inputs['Strength'])
            nt.links.new(mathn(nt, 'MULTIPLY', skin, 0.19), bsdf.inputs['Subsurface Weight'])
            bsdf.inputs['Subsurface Radius'].default_value = (1.0, 0.46, 0.27)
            bsdf.inputs['Subsurface Scale'].default_value = 0.010
            if not head:  # tracksuit / clothing sheen, off on skin
                nt.links.new(mathn(nt, 'SUBTRACT', 0.16, mathn(nt, 'MULTIPLY', skin, 0.16)), bsdf.inputs['Sheen Weight'])
                bsdf.inputs['Sheen Roughness'].default_value = 0.66
                bsdf.inputs['Sheen Tint'].default_value = (0.65, 0.55, 0.53, 1.0)
    for ob in rigid:  # helmets and masks: smooth with a light clear coat
        if ob.type != 'MESH' or not any(k in ob.name.lower() for k in ('mask', 'helmet')): continue
        ob.data.shade_smooth()
        for m in ob.data.materials:
            b = m and m.use_nodes and next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
            if b: b.inputs['Coat Weight'].default_value = 0.17; b.inputs['Coat Roughness'].default_value = 0.30


FACE_GROUPS = (  # (name words, bone colour set, group)
    (('eyebrow', 'forehead'), 'THEME09', 'Brows'),
    (('eye',), 'THEME04', 'Eyes'),
    (('lips', 'tongue', 'jaw'), 'THEME01', 'Mouth'),
    (('nose', 'cheek'), 'THEME03', 'Cheeks and nose'),
)


def _dot_shape():
    """Small sphere used as the face bones' shape: game bones all have the same length and overlap."""
    ob = bpy.data.objects.get('RR_bone_dot')
    if ob is None:
        import bmesh
        me = bpy.data.meshes.new('RR_bone_dot'); bm = bmesh.new()
        bmesh.ops.create_icosphere(bm, subdivisions=1, radius=1.0); bm.to_mesh(me); bm.free()
        ob = bpy.data.objects.new('RR_bone_dot', me)
    return ob


def tidy_bones(ao):
    """Readable rig: bone collections (Body, Fingers, Face groups, Gear), colours, and dots for face bones."""
    arm = ao.data
    def coll(name):
        return arm.collections.get(name) or arm.collections.new(name)
    dot = _dot_shape()
    head = next((b for b in arm.bones if b.name.lower().startswith('m_head_1')), None)
    face = set()
    if head:
        face = {b.name for b in head.children_recursive}
    root = next((b for b in arm.bones if b.parent is None), None)  # Player_<rig>: moves the whole character
    for b in arm.bones:  # rerunnable: clear old assignments first
        for c in list(b.collections): c.unassign(b)
    for b in arm.bones:
        low = b.name.lower(); pb = ao.pose.bones[b.name]
        # bones nobody poses by hand: extra roots, auto twist, gear sockets, tongue, end bones
        if b != root and (b.parent is None or b.parent == root or low == 'mainrigbody' or 'twist' in low
                              or 'tongue' in low or low.startswith('m_head_2') or 'placeholder' in low
                              or any(w in low for w in ('weapon', 'magazine', 'bag'))):
            coll('Extras').assign(b); b.color.palette = 'THEME10'
            continue
        if b == root:
            coll('Body').assign(b); pb.custom_shape = _ring_shape(); pb.custom_shape_scale_xyz = (8, 8, 8)
            b.color.palette = 'THEME02'; continue
        if b.name in face:
            group, theme = 'Face', 'THEME01'
            for words, th, g in FACE_GROUPS:
                if any(w in low for w in words): group, theme = 'Face: ' + g, th; break
            coll(group).assign(b)
            b.color.palette = theme; pb.color.palette = theme
            pb.custom_shape = dot; pb.custom_shape_scale_xyz = (0.12, 0.12, 0.12)
            pb.use_custom_shape_bone_size = True
            if 'jaw' in low:  # the jaw opens the mouth with the teeth: make it stand out from the lip dots
                b.color.palette = pb.color.palette = 'THEME02'; pb.custom_shape_scale_xyz = (0.3, 0.3, 0.3)
        elif any(w in low for w in ('index', 'middle', 'ring', 'pinky', 'thumb')):
            coll('Fingers').assign(b); b.color.palette = 'THEME06'
        else:
            coll('Body').assign(b)
    arm.show_bone_colors = True
    if 'Extras' in arm.collections: arm.collections['Extras'].is_visible = False
    for c in list(arm.collections):
        if not c.bones: arm.collections.remove(c)


def _ring_shape():
    ob = bpy.data.objects.get('RR_bone_ring')
    if ob is None:
        import bmesh, math
        me = bpy.data.meshes.new('RR_bone_ring'); bm = bmesh.new()
        vs = [bm.verts.new((math.cos(a * math.tau / 32), math.sin(a * math.tau / 32), 0)) for a in range(32)]
        for i in range(32): bm.edges.new((vs[i], vs[(i + 1) % 32]))
        bm.to_mesh(me); bm.free()
        ob = bpy.data.objects.new('RR_bone_ring', me)
    return ob


def _sky_controls():
    """Node group 'Rob Run Sky': tints, cloud colour/amount, hue, saturation, contrast, brightness."""
    g = bpy.data.node_groups.get('Rob Run Sky')
    if g: return g
    g = bpy.data.node_groups.new('Rob Run Sky', 'ShaderNodeTree'); I = g.interface
    def inp(name, typ, dv, mn=None, mx=None):
        s = I.new_socket(name, in_out='INPUT', socket_type=typ); s.default_value = dv
        if mn is not None: s.min_value = mn; s.max_value = mx
    inp('Sky Image', 'NodeSocketColor', (0.5, 0.5, 0.5, 1))
    inp('Sky Tint', 'NodeSocketColor', (1, 1, 1, 1))
    inp('Cloud Tint', 'NodeSocketColor', (1, 1, 1, 1))
    inp('Cloud Amount', 'NodeSocketFloat', 1.0, 0, 3)
    inp('Saturation', 'NodeSocketFloat', 1.0, 0, 3)
    inp('Hue Shift', 'NodeSocketFloat', 0.5, 0, 1)
    inp('Brightness', 'NodeSocketFloat', 1.0, 0, 5)
    inp('Contrast', 'NodeSocketFloat', 0.0, -1, 1)
    I.new_socket('Color', in_out='OUTPUT', socket_type='NodeSocketColor')
    N = g.nodes; L = g.links.new
    gi = N.new('NodeGroupInput'); gi.location = (-1200, 0); go = N.new('NodeGroupOutput'); go.location = (900, 0)
    sep = N.new('ShaderNodeSeparateColor'); sep.mode = 'HSV'; sep.location = (-950, 250); L(gi.outputs['Sky Image'], sep.inputs[0])
    inv = N.new('ShaderNodeMath'); inv.operation = 'SUBTRACT'; inv.inputs[0].default_value = 1; inv.location = (-750, 250)
    L(sep.outputs[1], inv.inputs[1])  # clouds = low saturation
    mr = N.new('ShaderNodeMapRange'); mr.location = (-550, 250)
    mr.inputs['From Min'].default_value = 0.45; mr.inputs['From Max'].default_value = 0.85; L(inv.outputs[0], mr.inputs['Value'])
    amt = N.new('ShaderNodeMath'); amt.operation = 'MULTIPLY'; amt.use_clamp = True; amt.location = (-350, 250)
    L(mr.outputs[0], amt.inputs[0]); L(gi.outputs['Cloud Amount'], amt.inputs[1])
    def tint(socket, y):
        n = N.new('ShaderNodeMix'); n.data_type = 'RGBA'; n.blend_type = 'MULTIPLY'; n.location = (-550, y)
        n.inputs['Factor'].default_value = 1; L(gi.outputs['Sky Image'], n.inputs[6]); L(gi.outputs[socket], n.inputs[7])
        return n.outputs[2]
    blend = N.new('ShaderNodeMix'); blend.data_type = 'RGBA'; blend.location = (-150, 0)
    L(amt.outputs[0], blend.inputs['Factor']); L(tint('Sky Tint', -50), blend.inputs[6]); L(tint('Cloud Tint', -250), blend.inputs[7])
    hsv = N.new('ShaderNodeHueSaturation'); hsv.location = (100, 0); L(blend.outputs[2], hsv.inputs['Color'])
    L(gi.outputs['Hue Shift'], hsv.inputs['Hue']); L(gi.outputs['Saturation'], hsv.inputs['Saturation'])
    bc = N.new('ShaderNodeBrightContrast'); bc.location = (320, 0); L(hsv.outputs[0], bc.inputs['Color'])
    L(gi.outputs['Contrast'], bc.inputs['Contrast'])
    br = N.new('ShaderNodeMix'); br.data_type = 'RGBA'; br.blend_type = 'MULTIPLY'; br.location = (550, 0)
    br.inputs['Factor'].default_value = 1; L(bc.outputs[0], br.inputs[6])
    cv = N.new('ShaderNodeCombineColor'); cv.location = (350, -200)
    for k in range(3): L(gi.outputs['Brightness'], cv.inputs[k])
    L(cv.outputs[0], br.inputs[7]); L(br.outputs[2], go.inputs['Color'])
    return g


def _sky_position():
    """Node group 'Rob Run Sky Position': Rotation (degrees) and Horizon Height -> image vector for the sky picture."""
    import math
    g = bpy.data.node_groups.get('Rob Run Sky Position')
    if g: return g
    g = bpy.data.node_groups.new('Rob Run Sky Position', 'ShaderNodeTree'); I = g.interface
    s = I.new_socket('Rotation', in_out='INPUT', socket_type='NodeSocketFloat'); s.default_value = 0.0; s.min_value = -360; s.max_value = 360
    s = I.new_socket('Horizon Height', in_out='INPUT', socket_type='NodeSocketFloat'); s.default_value = 0.0; s.min_value = -1; s.max_value = 1
    I.new_socket('Vector', in_out='OUTPUT', socket_type='NodeSocketVector')
    N = g.nodes; L = g.links.new
    gi = N.new('NodeGroupInput'); gi.location = (-1400, -300); go = N.new('NodeGroupOutput'); go.location = (300, 0)
    def m(op, a=None, b=None, loc=(0, 0), clamp=False):
        n = N.new('ShaderNodeMath'); n.operation = op; n.location = loc; n.use_clamp = clamp
        for i, v in enumerate((a, b)):
            if v is None: continue
            if isinstance(v, (int, float)): n.inputs[i].default_value = v
            else: L(v, n.inputs[i])
        return n.outputs[0]
    tc = N.new('ShaderNodeTexCoord'); tc.location = (-1400, 100)
    sep = N.new('ShaderNodeSeparateXYZ'); sep.location = (-1200, 100); L(tc.outputs['Generated'], sep.inputs[0])
    az = m('ARCTAN2', sep.outputs['Y'], sep.outputs['X'], (-1000, 200))
    rot = m('DIVIDE', gi.outputs['Rotation'], 360.0, (-1000, -250))
    u = m('ADD', m('ADD', m('DIVIDE', az, 2 * math.pi, (-800, 200)), 0.5, (-600, 200)), rot, (-400, 200))
    el = m('ARCSINE', sep.outputs['Z'], None, (-1000, 0))
    v = m('SUBTRACT', m('MAXIMUM', m('DIVIDE', el, math.pi / 2, (-800, 0)), 0.002, (-600, 0)), gi.outputs['Horizon Height'], (-400, 0), clamp=True)
    cmb = N.new('ShaderNodeCombineXYZ'); cmb.location = (-150, 100); L(u, cmb.inputs[0]); L(v, cmb.inputs[1])
    L(cmb.outputs[0], go.inputs['Vector'])
    return g


def upgrade_sky_world(world):
    """Swap the old loose SkyRotation / SkyHorizon value boxes for the Sky Position group. Returns True if changed."""
    nt = world.node_tree; N = nt.nodes
    img = next((n for n in N if n.type == 'TEX_IMAGE' and n.label.startswith('Rob Run sky')), None)
    if not img or any(n.type == 'GROUP' and n.node_tree and n.node_tree.name.startswith('Rob Run Sky Position') for n in N):
        return False
    old = {n.name: n for n in N}
    rot = old.get('SkyRotation'); hz = old.get('SkyHorizon')
    r0 = rot.outputs[0].default_value * 360 if rot else 0.0; h0 = hz.outputs[0].default_value if hz else 0.0
    # remove everything upstream of the image vector
    todo = [l.from_node for l in img.inputs[0].links]; dead = set()
    while todo:
        n = todo.pop()
        if n in dead: continue
        dead.add(n); todo += [l.from_node for i in n.inputs for l in i.links]
    for n in dead | {x for x in (rot, hz) if x}: N.remove(n)
    pos = N.new('ShaderNodeGroup'); pos.node_tree = _sky_position(); pos.location = (img.location.x - 300, img.location.y)
    pos.label = 'ROB RUN SKY POSITION'; pos.width = 220
    pos.inputs['Rotation'].default_value = r0; pos.inputs['Horizon Height'].default_value = h0
    nt.links.new(pos.outputs[0], img.inputs[0])
    return True


def build_sky(sky):
    """World with two skies: the game's sky picture for the camera and reflections, a physical sky for lighting.
    Also adds a sun (RR_Sun) if the scene has none. Returns a short report for the panel."""
    import math
    sc = bpy.context.scene
    w = bpy.data.worlds.new('RR_Sky_' + sky['key']); w.use_nodes = True; sc.world = w
    nt = w.node_tree; N = nt.nodes; L = nt.links.new
    for n in list(N): N.remove(n)
    def m(op, a=None, b=None, loc=(0, 0), clamp=False):
        n = N.new('ShaderNodeMath'); n.operation = op; n.location = loc; n.use_clamp = clamp
        for i, v in enumerate((a, b)):
            if v is None: continue
            if isinstance(v, (int, float)): n.inputs[i].default_value = v
            else: L(v, n.inputs[i])
        return n.outputs[0]
    def value(name, label, v, loc):
        n = N.new('ShaderNodeValue'); n.name = name; n.label = label; n.outputs[0].default_value = v; n.location = loc
        return n.outputs[0]
    out = N.new('ShaderNodeOutputWorld'); out.location = (1100, 0)
    # The picture covers the upper half of the sky: map it by direction (rotation + horizon in a control group).
    pos = N.new('ShaderNodeGroup'); pos.node_tree = _sky_position(); pos.location = (-600, 350)
    pos.label = 'ROB RUN SKY POSITION'; pos.width = 220; cmb = pos
    img = N.new('ShaderNodeTexImage'); img.location = (-300, 350); img.extension = 'REPEAT'
    img.image = bpy.data.images.load(sky['image'], check_existing=True); img.label = 'Rob Run sky: ' + sky['label']
    L(cmb.outputs[0], img.inputs[0])
    grp = N.new('ShaderNodeGroup'); grp.node_tree = _sky_controls(); grp.location = (0, 450)
    grp.label = 'ROB RUN SKY CONTROLS'; grp.width = 240
    L(img.outputs[0], grp.inputs['Sky Image'])
    gbg = N.new('ShaderNodeBackground'); gbg.location = (350, 350); gbg.label = 'Visible sky strength'
    L(grp.outputs[0], gbg.inputs[0])
    # Lighting: physical sky (not seen by the camera).
    phys = N.new('ShaderNodeTexSky'); phys.location = (0, -200)
    types = [i.identifier for i in bpy.types.ShaderNodeTexSky.bl_rna.properties['sky_type'].enum_items]
    for t in ('MULTIPLE_SCATTERING', 'NISHITA', 'HOSEK_WILKIE'):
        if t in types: phys.sky_type = t; break
    for attr, val in (('sun_elevation', math.radians(30)), ('sun_rotation', math.radians(140))):
        if hasattr(phys, attr): setattr(phys, attr, val)
    lbg = N.new('ShaderNodeBackground'); lbg.location = (350, -200); lbg.label = 'Lighting strength'
    L(phys.outputs[0], lbg.inputs[0]); lbg.inputs[1].default_value = 0.3
    lp = N.new('ShaderNodeLightPath'); lp.location = (350, 750)
    seen = m('MAXIMUM', lp.outputs['Is Camera Ray'], lp.outputs['Is Glossy Ray'], (600, 650))
    mix = N.new('ShaderNodeMixShader'); mix.location = (850, 0)
    L(seen, mix.inputs[0]); L(lbg.outputs[0], mix.inputs[1]); L(gbg.outputs[0], mix.inputs[2]); L(mix.outputs[0], out.inputs[0])
    made_sun = False
    if not any(o.type == 'LIGHT' and o.data.type == 'SUN' for o in sc.objects):
        sd = bpy.data.lights.new('RR_Sun', 'SUN'); sd.energy = 5.0; sd.color = (1.0, 0.93, 0.82); sd.angle = math.radians(1.5)
        so = bpy.data.objects.new('RR_Sun', sd); sc.collection.objects.link(so)
        so.rotation_euler = (math.radians(60), 0, math.radians(230)); made_sun = True
    return (f"Sky '{sky['label']}' set as the world ({w.name}).\n"
            "Adjust it: Shader Editor > World > ROB RUN SKY CONTROLS (colours, clouds, brightness),\n"
            "ROB RUN SKY POSITION (Rotation in degrees, Horizon Height), Lighting strength for the light." + ("\nAdded a sun: RR_Sun." if made_sun else ""))
