MCACHE = {}
import bpy, json, os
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

def make_mat(d, md, tag):
    name = f'{tag}_{md["name"]}'
    if name in bpy.data.materials: return bpy.data.materials[name]
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    t = md['tex']
    base = t.get('_BaseMap') or t.get('_MainTex') or t.get('_BaseColorMap')
    col = md.get('col', {})
    if base and '_HairColorR' in col and (im := load_img(d, base)):  # hair cards: grey strands tinted by hair colour
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-800, 300)
        bw_ = nt.nodes.new('ShaderNodeRGBToBW'); bw_.location = (-550, 350)
        mix = nt.nodes.new('ShaderNodeMix'); mix.data_type = 'RGBA'; mix.blend_type = 'MULTIPLY'; mix.location = (-300, 350)
        mix.inputs['Factor'].default_value = 1.0
        tint = [sum(col[k][c] for k in ('_HairColorR', '_HairColorG', '_HairColorB', '_HairColorA')) / 4 * 1.6 for c in range(3)] + [1]
        mix.inputs[7].default_value = tint
        nt.links.new(n.outputs['Color'], bw_.inputs[0]); nt.links.new(bw_.outputs[0], mix.inputs[6])
        nt.links.new(mix.outputs[2], bsdf.inputs['Base Color']); nt.links.new(n.outputs['Alpha'], bsdf.inputs['Alpha'])
        bsdf.inputs['Roughness'].default_value = 0.55; bsdf.inputs['Metallic'].default_value = 0
        return m
    if base and (im := load_img(d, base)):
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-500, 300)
        nt.links.new(n.outputs['Color'], bsdf.inputs['Base Color'])
        low = md['name'].lower()
        if any(w in low for w in ('glass', 'brow', 'lash', 'hair', 'beard', 'bristle', 'transparent', 'cutout', 'fur')):
            nt.links.new(n.outputs['Alpha'], bsdf.inputs['Alpha'])
    elif 'col' in md and ('_BaseColor' in md['col'] or '_Color' in md['col']):
        c = md['col'].get('_BaseColor') or md['col'].get('_Color')
        bsdf.inputs['Base Color'].default_value = c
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
        nt.links.new(smooth, inv.inputs[1]); nt.links.new(inv.outputs[0], bsdf.inputs['Roughness'])
    if 'glass' in md['name'].lower():
        bsdf.inputs['Transmission Weight'].default_value = 1.0; bsdf.inputs['Roughness'].default_value = 0.05
    return m

def build(d, tag):
    J = json.load(open(os.path.join(d, 'scene.json')))
    nodes = J['nodes']; byid = {n['id']: i for i, n in enumerate(nodes)}
    W = []
    for n in nodes:
        m = trs(n); W.append(m if n['parent'] < 0 else W[n['parent']] @ m)
    col = bpy.data.collections.new(tag); bpy.context.scene.collection.children.link(col)
    root = None  # no wrapper empty (Ilm's rule): objects sit loose in their collection
    out = {'col': col, 'W': W, 'nodes': nodes}
    import re
    for i, n in enumerate(nodes):
        if 'mesh' not in n: continue
        if re.search(r'_lod[1-9]$', n['name'], re.I): continue  # keep the best LOD only
        mn = [m or '' for m in n.get('mats', [])]
        if mn and all(('FPV' in m or 'Stencil' in m) for m in mn): continue  # first-person / stencil copies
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
        me.polygons.foreach_set('material_index', fmat)
        if 'n' in A.files:
            nn = A['n'].astype(np.float64) @ C3.T
            me.normals_split_custom_set_from_vertices(nn.tolist())
        for mn in n.get('mats', []):
            me.materials.append(make_mat(d, J['mats'][mn], tag) if mn and mn in J['mats'] else None)
        MCACHE[ck] = me
        ob = bpy.data.objects.new(n['name'], me); col.objects.link(ob)
        ob.matrix_basis = u2b(W[i])
        if n.get('skinned'): out.setdefault('skinned', []).append((ob, n, A, i))
        if n.get('attach'): out.setdefault('attach', []).append((ob, i))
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
    # rigid parts (hair, masks, gun): follow the nearest bone above them
    for ob, k in info.get('attach', []):
        p = nodes[k]['parent']
        while p >= 0 and p not in eb: p = nodes[p]['parent']
        if p < 0: continue
        mw = u2b(bindw(k))  # place by the bind pose, not the prefab pose
        ob.parent = ao; ob.parent_type = 'BONE'; ob.parent_bone = nodes[p]['name']
        bpy.context.view_layer.update()
        ob.matrix_world = mw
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
