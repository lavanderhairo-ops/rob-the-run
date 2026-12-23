"""Builds a posing rig on top of an imported Rob Run character. The game bones stay as they are and follow the new controls."""
import bpy, bmesh, math
from mathutils import Matrix, Vector
from . import pose_rig_ui as ui

LEFT, RIGHT, MID, FACE = (.16, .50, 1), (1, .20, .20), (1, .72, .08), (.25, .95, .45)
GREEN, PALE, JOINT = FACE, (.80, .80, .84), (.95, .55, 1)
FINGER = {'L': (.35, .95, 1), 'R': (1, .58, .25)}
UP, FWD = Vector((0, 0, 1)), Vector((0, -1, 0))

# ---------------------------------------------------------------- shapes
def shape(name, verts, edges=(), faces=()):
    old = bpy.data.objects.get('shape ' + name)  # characters share the control shapes
    if old and old.type == 'MESH' and len(old.data.vertices) == len(verts) and all((v.co - Vector(p)).length < 1e-5 for v, p in zip(old.data.vertices, verts)): return old
    me = bpy.data.meshes.new('shape ' + name); me.from_pydata([tuple(v) for v in verts], list(edges), list(faces)); me.update()
    return bpy.data.objects.new('shape ' + name, me)

def loop(pts): return pts, [(i, (i + 1) % len(pts)) for i in range(len(pts))]

def join(*parts):
    V, E = [], []
    for v, e in parts:
        o = len(V); V += [Vector(p) for p in v]; E += [(a + o, b + o) for a, b in e]
    return V, E

def circle(r=1, n=32, plane='xz', c=(0, 0, 0), a0=0, a1=360):
    full = a1 - a0 >= 360; pts = []
    for i in range(n + (0 if full else 1)):
        a = math.radians(a0 + (a1 - a0) * i / n); u, v = r * math.cos(a), r * math.sin(a)
        pts.append(Vector(c) + {'xz': Vector((u, 0, v)), 'xy': Vector((u, v, 0)), 'yz': Vector((0, u, v))}[plane])
    return (pts, [(i, (i + 1) % n) for i in range(n)]) if full else (pts, [(i, i + 1) for i in range(n)])

def box():
    v = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    return v, [(a, b) for a in range(8) for b in range(a + 1, 8) if sum(v[a][i] != v[b][i] for i in range(3)) == 1]

def disc(r=1, n=20):
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), 0) for i in range(n)], (), [tuple(range(n))]

def ball(r=1): return join(circle(r, 20, 'xz'), circle(r, 20, 'xy'), circle(r, 20, 'yz'))

# ---------------------------------------------------------------- the tablet: a live copy of the character's own face
SIZE, FLAT = 2.2, .30  # how much bigger than the real head, and how flat
PANEL, DEPTH, SCREEN = {}, {}, {}
def both(n, x, y, reach, par, r): return {n + '.L': (x, y, reach, par, r), n + '.R': (-x, y, reach, par, r)}

def plan_tablet(P, pts):
    """Where the handles go: on top of each feature of this character's face, so every head fits.
    handle -> x, y on the screen, reach (out, in, up, down), what it hangs on, size"""
    S = SIZE; eye = P['L_head01_eye_jnt']
    skin = [p for b, q in pts.items() if b.startswith(('M_head_1', 'M_jaw', 'L_cheek', 'R_cheek')) for p in q]
    chin = min(p.z for p in pts.get('M_jaw_jnt', skin)); top = max(p.z for p in skin); low = chin - .030
    mid = (top + .008 + low) / 2; back = eye.y + .075
    SCREEN.update(w=(max(abs(p.x) for p in skin) + .008) * S, h=(top + .008 - low) / 2 * S, mid=mid, back=back)
    at = lambda g, dx=0, dz=0: ((P[g].x + dx) * S, (P[g].z + dz - mid) * S)
    PANEL.clear(); DEPTH.clear()
    def add(n, g, reach, par, r, dx=0, dz=0, out=.010):
        x, y = at(g, dx, dz); d = both(n[:-2], x, y, reach, par, r) if n.endswith('.S') else {n: (0, y, reach, par, r)}
        PANEL.update(d); DEPTH.update({k: (back - P[g].y + out) * S * FLAT for k in d})
    add('inner brow.S', 'L_eyebrow_1_jnt', (.012, .015, .033, .017), 'face panel', .0085, -.001, .001)
    add('outer brow.S', 'L_eyebrow_3_jnt', (0, 0, .022, .017), 'face panel', .0085, .004, .002)
    add('look', 'L_head01_eye_jnt', (.016, .016, .011, .011), 'face panel', .0085, out=.03)
    add('pupil.S', 'L_head01_eye_jnt', (.016, .016, .011, .011), 'look', .0095, out=.02)
    add('upper lid.S', 'L_head01_eye_jnt', (0, 0, .010, .024), 'face panel', .0065, 0, .0115, .022)
    add('lower lid.S', 'L_head01_eye_jnt', (0, 0, .013, .008), 'face panel', .0065, 0, -.0110, .020)
    add('nostril.S', 'L_noseWing_jnt', (0, 0, .015, 0), 'face panel', .0075, .003, -.001)
    add('cheek.S', 'L_cheekDn_jnt', (.022, .022, 0, 0), 'face panel', .0100, 0, .007)
    add('mouth', 'M_lipsUp_jnt', (.024, .024, .017, .017), 'face panel', 1, 0, -.0045)
    add('mouth corner.S', 'L_lips_jnt', (.018, .024, .024, .024), 'm corners', .0095, .001)
    add('upper lip', 'M_lipsUp_jnt', (0, 0, .015, .010), 'mouth', .0070, 0, .003)
    add('lower lip', 'M_lipsDn_jnt', (0, 0, .010, .015), 'm lower', .0070, 0, -.005)
    add('tongue', 'M_lipsUp_jnt', (0, 0, 0, .040), 'm lower', .0045, 0, -.0055)
    x, y = 0, (chin + .014 - mid) * S
    PANEL['chin'] = (0, y, (.028, .028, 0, .066), 'face panel', .0115); DEPTH['chin'] = DEPTH['lower lip']


def rounded(w, h, r, n=8):
    out = []
    for cx, cz, a0 in ((w - r, h - r, 0), (-w + r, h - r, 90), (-w + r, -h + r, 180), (w - r, -h + r, 270)):
        for i in range(n + 1):
            a = math.radians(a0 + 90 * i / n); out.append((cx + r * math.cos(a), cz + r * math.sin(a)))
    return out


def make_tablet(ao, meshes, centre):
    """The tablet and, on its screen, a live copy of the head that shows every change of the face. Neither one renders."""
    w, h = SCREEN['w'], SCREEN['h']; col = ao.users_collection[0]
    def material(n, c, rough, metal):
        m = bpy.data.materials.get(n) or bpy.data.materials.new(n); m.use_nodes = True; m.diffuse_color = (*c, 1); m.roughness = rough
        b = next(x for x in m.node_tree.nodes if x.type == 'BSDF_PRINCIPLED')
        b.inputs['Base Color'].default_value = (*c, 1); b.inputs['Roughness'].default_value = rough; b.inputs['Metallic'].default_value = metal
        return m
    rings = [(w + .020, h + .020, .050, .022), (w + .026, h + .026, .056, .016), (w + .026, h + .026, .056, -.006), (w + .021, h + .021, .051, -.012), (w + .002, h + .002, .030, -.012), (w, h, .028, -.008), (w, h, .028, 0)]
    V, F = [], []
    for rw, rh, r, y in rings: V += [(x, y, z) for x, z in rounded(rw, rh, r)]
    n = len(V) // len(rings)
    for k in range(len(rings) - 1): F += [(k * n + i, k * n + (i + 1) % n, (k + 1) * n + (i + 1) % n, (k + 1) * n + i) for i in range(n)]
    F.append(tuple(range(n))[::-1]); F.append(tuple(range((len(rings) - 1) * n, len(rings) * n)))
    # side button and camera
    me = bpy.data.meshes.new('tablet'); me.from_pydata(V, [], F); me.materials.append(material('tablet', (.055, .06, .072), .35, .0)); me.materials.append(material('tablet screen', (.006, .007, .010), .6, 0))
    me.polygons[len(F) - 1].material_index = 1
    bm = bmesh.new(); bm.from_mesh(me); bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bm.to_mesh(me); bm.free()
    def place(ob, bone, M):
        col.objects.link(ob); ob.parent = ao; ob.parent_type = 'BONE'; ob.parent_bone = bone
        bpy.context.view_layer.update(); ob.matrix_world = ao.matrix_world @ M
        ob.hide_render = True; ob.hide_select = True; ob['rr tablet'] = 1
        for k in ('visible_shadow', 'visible_diffuse', 'visible_glossy'): setattr(ob, k, False)
    T = Matrix.Translation(centre)
    tab = bpy.data.objects.new('tablet', me); place(tab, 'face panel', T)
    link = bpy.data.objects.new('face link', bpy.data.meshes.new('face link')); place(link, 'M_head_1_jnt', Matrix.Identity(4)); link.hide_viewport = True
    face = bpy.data.objects.new('tablet face', bpy.data.meshes.new('tablet face')); place(face, 'face panel', T)
    # head as the scene shows it -> undo the head's own movement -> enlarge, flatten, cut at the screen edge
    g = bpy.data.node_groups.new('tablet face', 'GeometryNodeTree'); g.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    N, K = g.nodes, g.links
    out = N.new('NodeGroupOutput'); jn = N.new('GeometryNodeJoinGeometry')
    def info(o):
        i = N.new('GeometryNodeObjectInfo'); i.transform_space = 'RELATIVE'; i.inputs['Object'].default_value = o; return i
    # the last one linked comes first and decides the texture map: the head, never lashes without one
    for o in sorted(meshes, key=lambda o: (bool(o.data.uv_layers), len(o.data.polygons))): K.new(info(o).outputs['Geometry'], jn.inputs[0])
    inv = N.new('FunctionNodeInvertMatrix'); K.new(info(link).outputs['Transform'], inv.inputs[0])
    S = SIZE; fit = Matrix.Diagonal((S, S * FLAT, S, 1)) @ Matrix.Translation((0, -SCREEN['back'], -SCREEN['mid']))
    def xform(src, M=None, sock=None):
        t = N.new('GeometryNodeTransform')
        if hasattr(t, 'mode'): t.mode = 'MATRIX'
        else: t.inputs['Mode'].default_value = 'Matrix'
        K.new(src, t.inputs['Geometry']); s = next(x for x in t.inputs if x.type == 'MATRIX'); K.new(sock, s); return t.outputs[0]
    cm = N.new('FunctionNodeCombineMatrix')
    for c in range(4):
        for r in range(4): cm.inputs[c * 4 + r].default_value = fit[r][c]
    geo = xform(xform(jn.outputs[0], sock=inv.outputs[0]), sock=cm.outputs[0])
    pos = N.new('GeometryNodeInputPosition'); lim = []
    for op, v in (('MAXIMUM', (-w + .001, -9, -h + .001)), ('MINIMUM', (w - .001, 9, h - .001))):
        m = N.new('ShaderNodeVectorMath'); m.operation = op; m.inputs[1].default_value = v; lim.append(m)
    K.new(pos.outputs[0], lim[0].inputs[0]); K.new(lim[0].outputs[0], lim[1].inputs[0])
    sp = N.new('GeometryNodeSetPosition'); K.new(geo, sp.inputs['Geometry']); K.new(lim[1].outputs[0], sp.inputs['Position']); K.new(sp.outputs[0], out.inputs[0])
    for i, nd in enumerate(N): nd.location = (i % 5 * 220, -(i // 5) * 260)
    face.modifiers.new('live face', 'NODES').node_group = g
    return tab, face


# game face bone -> {channel: expression}. Metres and degrees, armature axes: +x character's left, -y forward, +z up.
# @name = that control's own side (.x + = away from the nose, .y + = up), values -1..1. Written for the left side.
OPEN = 'max(-{chin.y},0)'; CLOSE = 'max(-{@upper lid.y},0)'; FROWN = 'max(-{@inner brow.x},0)'; PUCK = 'max(-{@mouth corner.x},0)'
SM, SX = 'max({@mouth corner.y},0)', 'max({@mouth corner.x},0)'
MOVE = {'x': '{mouth.x}*.011', 'z': '{mouth.y}*.007'}
FACE_MAP = {
    'S_eyebrow_1_jnt': {'z': f'max({{@inner brow.y}},0)*.015+min({{@inner brow.y}},0)*.007-{FROWN}*.0015', 'x': f'-{FROWN}*.0045+max({{@inner brow.x}},0)*.002', 'y': f'-{FROWN}*.0015'},
    'S_eyebrow_2_jnt': {'z': 'max({@inner brow.y},0)*.005+min({@inner brow.y},0)*.0035+{@outer brow.y}*.005', 'x': f'-{FROWN}*.0025'},
    'S_eyebrow_3_jnt': {'z': '{@outer brow.y}*.009-max({@inner brow.y},0)*.001'},
    'M_foreheadDn_jnt': {'z': '({inner brow.L.y}+{inner brow.R.y})*.0035'},
    'S_head01_eye_jnt': {'y': f'{CLOSE}*{CLOSE}*.004', 'rx': '-(max({look.y}+{@pupil.y},0)*16+min({look.y}+{@pupil.y},0)*20)', 'rz': '({look.x}+{@pupil.x})*28'},
    'S_eyelidUp_jnt': {'y': f'-{CLOSE}*.0016', 'rx': f'{CLOSE}*37-max({{@upper lid.y}},0)*13+max({{@lower lid.y}},0)*4+{{eye_rx}}*.55*(1-{CLOSE})'},
    'S_eyelidDn_jnt': {'y': f'-{CLOSE}*.0008', 'rx': f'-{CLOSE}*7-max({{@lower lid.y}},0)*12-min({{@lower lid.y}},0)*7+{{eye_rx}}*.35*(1-{CLOSE})'},
    'S_cheekUp_jnt': {'z': f'max({{@lower lid.y}},0)*.003+{SM}*.0045+{{@nostril.y}}*.002', 'y': f'-{SM}*.0025', 'x': f'{SM}*.001'},
    'S_cheekDn_jnt': {'x': f'{{@cheek.x}}*.010+{SX}*.005', 'y': '-{@cheek.x}*.005', 'z': f'-{OPEN}*.010+{SM}*.008'},
    'S_noseUp_jnt': {'z': '{@nostril.y}*.003', 'x': '{@nostril.y}*.001'},
    'S_noseWing_jnt': {'z': f'{{@nostril.y}}*.0045+{SM}*.001', 'x': f'{{@nostril.y}}*.0015+{SX}*.001'},
    'S_lips_jnt': {'x': MOVE['x'] + f'+{{chin.x}}*.004+{SX}*.0075-{PUCK}*.011-{OPEN}*.003', 'y': f'{SX}*.005+{SM}*.002-{PUCK}*.007+{OPEN}*.004',
                   'z': MOVE['z'] + f'+{SM}*.0105+min({{@mouth corner.y}},0)*.010+{{@nostril.y}}*.001-{OPEN}*.015'},
    'S_lipsUp_jnt': {'x': MOVE['x'] + f'+{SX}*.003-{PUCK}*.004', 'y': f'-{PUCK}*.008+{SX}*.001',
                     'z': MOVE['z'] + f'+{{upper lip.y}}*.006+{{@nostril.y}}*.0045+{{@mouth corner.y}}*.0025-{OPEN}*.001'},
    'M_lipsUp_jnt': {'x': MOVE['x'], 'y': '-(max(-{mouth corner.L.x},0)+max(-{mouth corner.R.x},0))*.0045', 'z': MOVE['z'] + '+{upper lip.y}*.006+({nostril.L.y}+{nostril.R.y})*.0015'},
    'S_lipsDn_jnt': {'x': MOVE['x'] + f'+{SX}*.003-{PUCK}*.004', 'y': f'-{PUCK}*.008+{SX}*.001',
                     'z': MOVE['z'] + f'+{{lower lip.y}}*.006+{{@mouth corner.y}}*.002+{OPEN}*.002'},
    'M_lipsDn_jnt': {'x': MOVE['x'], 'y': '-(max(-{mouth corner.L.x},0)+max(-{mouth corner.R.x},0))*.0045', 'z': MOVE['z'] + '+{lower lip.y}*.006'},
    'M_jaw_jnt': {'rx': f'{OPEN}*21', 'rz': '{chin.x}*7', 'x': '{chin.x}*.002'},
    'M_tongue_1_jnt': {'y': '{tongue.y}*.014', 'rx': '{tongue.y}*3'},
    'M_tongue_2_jnt': {'y': '{tongue.y}*.012', 'rx': '-{tongue.y}*10'},
    'M_tongue_3_jnt': {'y': '{tongue.y}*.010', 'rx': '-{tongue.y}*22'},
}
CH = {'x': ('location', 0), 'y': ('location', 1), 'z': ('location', 2), 'rx': ('rotation_euler', 0), 'ry': ('rotation_euler', 1), 'rz': ('rotation_euler', 2)}


def face_map():
    """Both sides written out: {game bone: {channel: expression}} (mirrored channels negated on the right)."""
    out = {}
    for b, chans in FACE_MAP.items():
        if not b.startswith('S_'): out[b] = chans; continue
        for s in 'LR':
            d = {}
            for ch, ex in chans.items():
                e = ex.replace('{eye_rx}', '{eye_rx.%s}' % s)
                shared = [t for t in ('{mouth.x}', '{look.x}', '{pupil.R.x}', '{chin.x}')]  # sideways moves that go the same way on both sides
                import re
                e = re.sub(r'\{@([^}.]+)(\.[xy])?\}', lambda m: '{%s.%s%s}' % (m[1], s, m[2] or ''), e)
                if s == 'R':
                    if ch in ('x', 'ry', 'rz'):
                        for t in shared: e = e.replace(t, '(-%s)' % t)
                        e = '-(%s)' % e
                d[ch] = e
            out[b.replace('S_', s + '_', 1)] = d
    return out

# ---------------------------------------------------------------- build
def fix_eyeballs(ob):
    """The middle vertex of each eyeball is weighted to the head in the game files, so it poked through closed lids."""
    me = ob.data; near = {}
    for e in me.edges:
        a, b = e.vertices; near.setdefault(a, []).append(b); near.setdefault(b, []).append(a)
    fixed = 0
    for s in 'LR':
        vg = ob.vertex_groups.get(f'{s}_head01_eye_jnt')
        if vg is None: continue
        eye = {v.index for v in me.vertices if any(g.group == vg.index and g.weight > .5 for g in v.groups)}
        for i in {n for v in eye for n in near.get(v, []) if n not in eye}:
            if all(n in eye for n in near[i]):  # closed in by eyeball on every side
                for g in list(me.vertices[i].groups): ob.vertex_groups[g.group].remove([i])
                vg.add([i], 1.0, 'REPLACE'); fixed += 1
    return fixed


def build(ao):
    G0 = ui.pose_of(ao); B0 = {p.name: p.matrix_basis.copy() for p in ao.pose.bones}
    for p in ao.pose.bones: p.matrix_basis = Matrix()
    bpy.context.view_layer.update()
    arm = ao.data
    R = {b.name: b.matrix_local.copy() for b in arm.bones}
    P = {n: m.to_translation() for n, m in R.items()}
    meshes = [o for o in ao.children if o.type == 'MESH']
    inv = ao.matrix_world.inverted()
    for o in meshes: fix_eyeballs(o)
    pts = {}  # dominant game bone -> skin points, to size the shapes
    for o in meshes:
        if o.parent_type == 'BONE': continue
        M = inv @ o.matrix_world; gn = {g.index: g.name for g in o.vertex_groups if g.name in R}
        for v in o.data.vertices:
            w = [(g.weight, gn[g.group]) for g in v.groups if g.group in gn]
            if w: pts.setdefault(max(w)[1], []).append(M @ v.co)
    gun_parts = [o for o in meshes if o.parent_type == 'BONE' and o.parent_bone in ('WeaponSubJoint', 'Weapone1_jnt', 'Magazine1_jnt')]
    face_top = max((p.z for p in pts['M_head_1_jnt']), default=1.8)

    bones = {}  # name -> dict(M, len, parent, coll)
    order = []
    def frame(y, x):
        y = y.normalized(); x = (x - y * x.dot(y)).normalized(); return Matrix((x, y, x.cross(y))).transposed()
    def bone(n, M3, head, ln, parent, coll, deform=False):
        M = M3.to_4x4() if len(M3) == 3 else M3.copy(); M.translation = head
        bones[n] = dict(M=M, len=ln, parent=parent, coll=coll); order.append(n); return M
    helpers = []  # game bone, helper, driver key (None, or limb key and whether it is the IK one)
    def helper(g, parent, key=None, ik=None):
        n = 'm ' + g + ('' if ik is None else (' ik' if ik else ' fk'))
        bone(n, R[g].to_3x3(), P[g], .02, parent, 'mechanism'); helpers.append((g, n, key, ik))

    X = Vector((1, 0, 0)); I3 = Matrix.Identity(3)
    bone('root', I3, Vector(), .3, None, 'body')
    helper('Player_Man', 'root') if 'Player_Man' in R else None
    s1, s2, s3, nk, hd = (P[n] for n in ('M_spine_1_jnt', 'M_spine_2_jnt', 'M_spine_3_jnt', 'M_neck_jnt', 'M_head_1_jnt'))
    bone('body', frame(UP, X), s1, .15, 'root', 'body')
    bone('hips', frame(UP, X), s1, .12, 'body', 'body')
    bone('waist', frame(s3 - s2, X), s2, (s3 - s2).length, 'body', 'body')
    bone('chest', frame(nk - s3, X), s3, (nk - s3).length, 'waist', 'body')
    bone('neck', frame(hd - nk, X), nk, (hd - nk).length, 'chest', 'body')
    HF = frame(UP, X)
    bone('m head level', HF, hd, .1, 'root', 'mechanism')
    bone('m head', HF, hd, .1, 'neck', 'mechanism')
    bone('head', HF, hd, .18, 'm head', 'body')
    for g, c in (('M_spine_1_jnt', 'hips'), ('M_spine_2_jnt', 'waist'), ('M_spine_3_jnt', 'chest'), ('M_neck_jnt', 'neck'), ('M_head_1_jnt', 'head')): helper(g, c)

    poles = {}; flat = {}; fan = {}; roots = {}
    if 'Weapone1_jnt' in R: bone('gun', R['Weapone1_jnt'].to_3x3(), P['Weapone1_jnt'], .05, 'R_arm_3_jnt', 'gun')
    for s in 'RL':
        g = lambda n: f'{s}_{n}_jnt'
        m = 1 if s == 'L' else -1
        def hinge(n, axis, sign):  # game hinge axis, mirrored so + bends the same way on both sides
            a = Vector(R[f'L_{n}_jnt'].col[axis][:3]) * sign
            return a if s == 'L' else Vector((a.x, -a.y, -a.z))
        a0, a1, a2, a3 = (P[g(f'arm_{i}')] for i in range(4))
        mid = P[g('middle_1')]
        bone(f'shoulder.{s}', frame(a1 - a0, FWD if s == 'L' else -FWD), a0, (a1 - a0).length, 'chest', 'arms'); helper(g('arm_0'), f'shoulder.{s}')
        ex = hinge('arm_1', 2, -1)
        U, L = frame(a2 - a1, ex), frame(a3 - a2, ex)
        H = frame(mid - a3, hinge('middle_1', 1, 1))
        for k, par, coll in (('fk', f'shoulder.{s}', 'arms'), ('ik', f'shoulder.{s}', 'mechanism')):
            pre = '' if k == 'fk' else 'm '
            bone(f'{pre}upper arm {k}.{s}', U, a1, (a2 - a1).length, par, coll)
            bone(f'{pre}forearm {k}.{s}', L, a2, (a3 - a2).length, f'{pre}upper arm {k}.{s}', coll)
            bone(f'{pre}hand {k}.{s}', H, a3, (mid - a3).length, f'{pre}forearm {k}.{s}', coll)
            for j, part in enumerate(('upper arm', 'forearm', 'hand')): helper(g(f'arm_{j + 1}'), f'{pre}{part} {k}.{s}', 'arm ik ' + s, k == 'ik')
        bone(f'm hand space.{s}', I3, Vector(), .1, None, 'mechanism')
        bone(f'm elbow turn.{s}', frame(a3 - a1, ex), a1, .1, 'chest', 'mechanism')
        bone(f'hand.{s}', H, a3, (mid - a3).length, f'm hand space.{s}', 'arms')
        def pole(a, b, c, n, dist, par, coll, sub):
            ln = (c - a).normalized(); d = (b - a) - ln * (b - a).dot(ln)
            bone(n, I3, b + d.normalized() * dist, .05, par, coll)
            poles[n] = b; q = d.normalized()
            bone('line ' + n, frame(q, UP if abs(q.z) < .9 else X), b, dist, sub, coll)
        pole(a1, a2, a3, f'elbow.{s}', .32, f'm elbow turn.{s}', 'arms', f'm forearm ik.{s}')

        l1, l2, l3, f1, f2 = (P[g(n)] for n in ('leg_1', 'leg_2', 'leg_3', 'foot_1', 'foot_2'))
        kx = hinge('leg_1', 2, -1)
        d = f1 - l3; d.z = 0; FT = frame(d, d.normalized().cross(UP))  # flat foot: y to the toes, z up
        lo, along = 9.0, []
        for o in 'LR':  # one sole for both feet: left and right shoes differ by a few mm, and a mirrored foot roll would too
            o1, o3 = P[f'{o}_foot_1_jnt'], P[f'{o}_leg_3_jnt']; od = o1 - o3; od.z = 0; od.normalize()
            sole = pts[f'{o}_leg_3_jnt'] + pts[f'{o}_foot_1_jnt']
            lo = min(lo, min(p.z for p in sole)); along += [(p - o3).dot(od) for p in sole]
        heel = l3 + d.normalized() * (min(along) + .012); heel.z = lo
        tip = l3 + d.normalized() * (max(along) - .015); tip.z = lo
        roots[s] = (min(along), max(along), lo)
        TH, SH = frame(l2 - l1, kx), frame(l3 - l2, kx)
        FK = frame(f1 - l3, kx); TO = frame(d, d.normalized().cross(UP))
        for k, coll in (('fk', 'legs'), ('ik', 'mechanism')):
            pre = '' if k == 'fk' else 'm '
            bone(f'{pre}thigh {k}.{s}', TH, l1, (l2 - l1).length, 'hips', coll)
            bone(f'{pre}shin {k}.{s}', SH, l2, (l3 - l2).length, f'{pre}thigh {k}.{s}', coll)
            bone(f'{pre}foot {k}.{s}', FK if k == 'fk' else FT, l3, (f1 - l3).length, f'{pre}shin {k}.{s}', coll)
            for j, part in enumerate(('thigh', 'shin', 'foot')): helper(g(f'leg_{j + 1}'), f'{pre}{part} {k}.{s}', 'leg ik ' + s, k == 'ik')
        bone(f'foot.{s}', FT, l3, .15, 'root', 'legs')
        bone(f'foot roll.{s}', FT, heel - d.normalized() * .06 + UP * .03, .04, f'foot.{s}', 'legs')
        bone(f'm heel.{s}', FT, heel, .04, f'foot.{s}', 'mechanism')
        bone(f'm tip.{s}', FT, tip, .04, f'm heel.{s}', 'mechanism')
        bone(f'm ball.{s}', FT, f1, .04, f'm tip.{s}', 'mechanism')
        bone(f'm ankle.{s}', FT, l3, .04, f'm ball.{s}', 'mechanism')
        bone(f'toes.{s}', TO, f1, .07, f'm tip.{s}', 'legs')
        bone(f'm toes ik.{s}', TO, f1, .07, f'm foot ik.{s}', 'mechanism'); helper(g('foot_1'), f'm toes ik.{s}', 'leg ik ' + s, True)  # turns with the control, stays on the foot
        bone(f'toes fk.{s}', TO, f1, .07, f'foot fk.{s}', 'legs'); helper(g('foot_1'), f'toes fk.{s}', 'leg ik ' + s, False)
        bone(f'm knee turn.{s}', frame(l3 - l1, kx), l1, .1, 'body', 'mechanism')
        pole(l1, l2, l3, f'knee.{s}', .42, f'm knee turn.{s}', 'legs', f'm shin ik.{s}')

        # fingers: one control per finger, extra joint controls tucked away
        hand = g('arm_3'); bx = hinge('middle_1', 1, 1)
        kn = [P[g(f'{f}_1')] for f in ('index', 'middle', 'ring', 'pinky')]
        bone(f'fingers.{s}', H, (kn[0] + kn[3]) / 2, .05, hand, 'fingers')
        for f in ui.FINGERS:
            p1, p2, p3 = (P[g(f'{f}_{j}')] for j in (1, 2, 3)); hx = hinge(f'{f}_1', 1, 1)
            tipv = Vector(R[f'L_{f}_3_jnt'].col[0][:3]).normalized()
            if s == 'R': tipv.x = -tipv.x
            t = p3 + tipv * (p3 - p2).length * 1.1
            A, B, C = frame(p2 - p1, hx), frame(p3 - p2, hx), frame(t - p3, hx)
            bone(f'm {f} base.{s}', A, p1, .02, hand, 'mechanism')
            bone(f'{f}.{s}', A, p1, (p2 - p1).length, f'm {f} base.{s}', 'fingers')
            bone(f'm {f} 2.{s}', B, p2, .02, f'{f}.{s}', 'mechanism')
            bone(f'{f} 2.{s}', B, p2, (p3 - p2).length, f'm {f} 2.{s}', 'finger joints')
            bone(f'm {f} 3.{s}', C, p3, .02, f'{f} 2.{s}', 'mechanism')
            bone(f'{f} 3.{s}', C, p3, (t - p3).length, f'm {f} 3.{s}', 'finger joints')
            for j, c in enumerate((f, f + ' 2', f + ' 3')): helper(g(f'{f}_{j + 1}'), f'{c}.{s}')
            palm = H.col[2]  # bend of the knuckle at rest, against the flat hand
            flat[f'{f}.{s}'] = math.degrees(math.asin(max(-1, min(1, A.col[1].dot(H.col[1].cross(H.col[0])) * -1))))

    # face
    FM = {b: c for b, c in face_map().items() if b in R}
    for b in FM:
        par = 'tweak M_jaw_jnt' if b in ('M_lipsDn_jnt', 'L_lipsDn_jnt', 'R_lipsDn_jnt', 'M_tongue_1_jnt') else {
            'M_tongue_2_jnt': 'tweak M_tongue_1_jnt', 'M_tongue_3_jnt': 'tweak M_tongue_2_jnt'}.get(b, 'M_head_1_jnt')
        FM[b] = (FM[b], par)
    todo = sorted(FM, key=lambda b: (b != 'M_jaw_jnt', b))
    for b in todo:
        bone('m ' + b, I3, P[b], .02, FM[b][1], 'mechanism')
        bone('tweak ' + b, R[b].to_3x3(), P[b], .02, 'm ' + b, 'face tweaks')
    eye = (P['L_head01_eye_jnt'] + P['R_head01_eye_jnt']) / 2
    bone('eye target', I3, eye + FWD * .6, .05, 'root', 'face')
    PF = Matrix((X, UP, FWD)).transposed()  # faces the viewer: local x right, y up
    plan_tablet(P, pts); centre = Vector((.36 + SCREEN['w'], -.05, SCREEN['mid'] + .03))
    on = lambda x, y, z=0: centre + X * x + UP * y + FWD * z
    bone('face panel', PF, centre, .05, 'root', 'face')
    spot = {}
    def handle(n):
        x, y, reach, par, _ = PANEL[n]; spot[n] = Vector((x, y)); bone(n, PF, on(x, y, DEPTH[n]), .02, par, 'face')
    for n in ('look', 'mouth', 'chin'): handle(n)
    bone('m corners', PF, on(0, PANEL['mouth'][1]), .02, 'mouth', 'mechanism')
    bone('m lower', PF, on(0, PANEL['mouth'][1]), .02, 'chin', 'mechanism')
    for n in PANEL:
        if n not in bones: handle(n)

    # ------------------------------------------------ make the bones
    vl = bpy.context.view_layer
    for o in list(bpy.context.selected_objects): o.select_set(False)
    ao.hide_set(False); ao.select_set(True); vl.objects.active = ao
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm.edit_bones
    for n in order:
        d = bones[n]; b = eb.new(n); M = d['M']; h = M.to_translation()
        b.head = h; b.tail = h + M.to_3x3().col[1] * d['len']; b.align_roll(M.to_3x3().col[2]); b.use_deform = False
    for n in order:
        if bones[n]['parent']: eb[n].parent = eb[bones[n]['parent']]
    bpy.ops.object.mode_set(mode='POSE')

    # ------------------------------------------------ collections
    for c in list(arm.collections_all): arm.collections.remove(c)
    colls = {n: arm.collections.new(n) for n in ('body', 'arms', 'legs', 'fingers', 'finger joints', 'face', 'face tweaks', 'gun', 'game bones', 'mechanism')}
    for b in arm.bones: colls[bones[b.name]['coll'] if b.name in bones else 'game bones'].assign(b)
    for n in ('finger joints', 'face tweaks', 'game bones', 'mechanism'): colls[n].is_visible = False
    colls['gun'].is_visible = bool(gun_parts); ao['has gun'] = bool(gun_parts)

    # ------------------------------------------------ settings
    ao['rr pose rig'] = 1
    def prop(n, v, hi, desc):
        ao[n] = v; ao.id_properties_ui(n).update(min=0, max=hi, soft_min=0, soft_max=hi, description=desc, default=v)
    for s in 'LR':
        prop(f'arm ik {s}', 1.0, 1.0, '1 = drag the hand, 0 = rotate each joint'); prop(f'leg ik {s}', 1.0, 1.0, '1 = drag the foot, 0 = rotate each joint')
        prop(f'hand follows {s}', 1, 2, '0 = world, 1 = chest, 2 = gun')
    prop('head follows chest', 1.0, 1.0, '0 = the head keeps looking the same way when the body turns')
    prop('eyes follow target', 0.0, 1.0, '1 = the eyes look at the eye target in front of the face')

    pb = ao.pose.bones
    def drive(owner, path, expr, vars, index=-1):
        d = owner.driver_add(path, index) if index >= 0 else owner.driver_add(path)
        d.driver.type = 'SCRIPTED'
        for k, (tp, val) in vars.items():
            v = d.driver.variables.new(); v.name = k
            if tp == 'path': v.targets[0].id = ao; v.targets[0].data_path = val
            else:
                v.type = 'TRANSFORMS'; t = v.targets[0]; t.id = ao; t.bone_target = val; t.transform_type = tp; t.transform_space = 'LOCAL_SPACE'
        d.driver.expression = expr
    def con(n, tp, sub=None, **kw):
        c = pb[n].constraints.new(tp)
        if sub: c.target = ao; c.subtarget = sub
        for k, v in kw.items(): setattr(c, k, v)
        return c
    # game bones follow
    seen = {}
    for g, h, key, ik in sorted(helpers, key=lambda t: bool(t[3])):  # FK first, IK on top of it
        c = con(g, 'COPY_TRANSFORMS', h); c.name = 'follow' + ('' if ik is None else (' ik' if ik else ' fk'))
        if ik: drive(c, 'influence', 'v', {'v': ('path', f'["{key}"]')})
    for g in FM: con(g, 'COPY_TRANSFORMS', 'tweak ' + g).name = 'follow'
    for n, m in B0.items():  # bag, magazine: nobody drives them, keep what the game pose gave them (twist follows the hand)
        if not pb[n].constraints and 'twist' not in n.lower(): pb[n].matrix_basis = m
    if 'gun' in pb: con('Weapone1_jnt', 'COPY_TRANSFORMS', 'gun').name = 'follow'
    c = con('m head', 'COPY_ROTATION', 'm head level'); drive(c, 'influence', '1-v', {'v': ('path', '["head follows chest"]')})
    # twist constraint from the importer has to come after 'follow' only on the twist bones, which have none: nothing to do

    def pole_angle(base, end, pole):
        bh, bt, ih, pl = arm.bones[base].head_local, arm.bones[base].tail_local, arm.bones[end].tail_local, arm.bones[pole].head_local
        pn = (ih - bh).cross(pl - bh); pr = pn.cross(bt - bh); x = arm.bones[base].matrix_local.to_3x3().col[0]
        a = x.angle(pr); return -a if x.cross(pr).angle(bt - bh) < 1 else a
    for s in 'LR':
        for k, up, low, target, pole, end in (('arm', 'upper arm', 'forearm', f'hand.{s}', f'elbow.{s}', f'm hand ik.{s}'), ('leg', 'thigh', 'shin', f'm ankle.{s}', f'knee.{s}', f'm foot ik.{s}')):
            low, up = f'm {low} ik.{s}', f'm {up} ik.{s}'
            c = con(low, 'IK', target); c.pole_target = ao; c.pole_subtarget = pole; c.chain_count = 2; c.use_stretch = False
            c.pole_angle = pole_angle(up, low, pole)
            con(end, 'COPY_ROTATION', target); con(end, 'COPY_SCALE', target)
            con('line ' + pole, 'STRETCH_TO', pole, rest_length=arm.bones['line ' + pole].length, volume='NO_VOLUME')
        con(f'm elbow turn.{s}', 'DAMPED_TRACK', f'hand.{s}', track_axis='TRACK_Y')  # the elbow control swings along with the hand
        con(f'm knee turn.{s}', 'DAMPED_TRACK', f'm ankle.{s}', track_axis='TRACK_Y')
        for sp in ('hand',):
            c = con(f'm {sp} space.{s}', 'ARMATURE')
            for i, t in enumerate(['root', 'chest'] + (['gun'] if s == 'L' and 'gun' in pb else [])):
                tg = c.targets.new(); tg.target = ao; tg.subtarget = t
                j = len(c.targets) - 1
                cond = {0: 'v<0.5', 1: 'v>0.5 and v<1.5', 2: 'v>1.5'}[i]
                drive(ao, f'pose.bones["m {sp} space.{s}"].constraints["{c.name}"].targets[{j}].weight', f'1.0 if {cond} else 0.0', {'v': ('path', f'["hand follows {s}"]')})
        con(f'm toes ik.{s}', 'COPY_ROTATION', f'toes.{s}'); con(f'm toes ik.{s}', 'COPY_SCALE', f'toes.{s}')
        # foot roll
        r = {'r': ('path', f'pose.bones["foot roll.{s}"].rotation_euler[0]')}
        for n in (f'm heel.{s}', f'm ball.{s}', f'm tip.{s}', f'foot roll.{s}'): pb[n].rotation_mode = 'XYZ'
        drive(pb[f'm heel.{s}'], 'rotation_euler', 'max(r,0)', r, 0)
        drive(pb[f'm ball.{s}'], 'rotation_euler', 'max(-0.87,min(r,0))', r, 0)
        drive(pb[f'm tip.{s}'], 'rotation_euler', 'min(r+0.87,0)', r, 0)
        # fingers
        pb[f'fingers.{s}'].rotation_mode = 'XYZ'
        for i, f in enumerate(ui.FINGERS):
            for n in (f'm {f} base.{s}', f'{f}.{s}', f'm {f} 2.{s}', f'{f} 2.{s}', f'm {f} 3.{s}', f'{f} 3.{s}'): pb[n].rotation_mode = 'XYZ'
            thumb = f == 'thumb'; c2, c3 = (.8, .9) if thumb else (1.1, .7)
            me = pb[f'{f}.{s}']; me['rr c2'], me['rr c3'], me['rr flat'] = c2, c3, flat[f'{f}.{s}']
            v = {'a': ('path', f'pose.bones["{f}.{s}"].rotation_euler[0]')}
            if not thumb: v['b'] = ('path', f'pose.bones["fingers.{s}"].rotation_euler[0]')
            q = 'a' if thumb else '(a+b)'
            for j, k in ((2, c2), (3, c3)): drive(pb[f'm {f} {j}.{s}'], 'rotation_euler', f'max({q},{q}*0.5)*{k}', v, 0)
            # +z turns the finger towards the thumb on the left hand
            A = arm.bones[f'{f}.{s}'].matrix_local.to_3x3(); thumbward = P[f'{s}_index_1_jnt'] - P[f'{s}_pinky_1_jnt']
            me['rr fan'] = (1 if (A.col[2].cross(A.col[1])).dot(thumbward) > 0 else -1) * (1 if s == 'L' else -1)
            if not thumb:
                b = {'b': ('path', f'pose.bones["fingers.{s}"].rotation_euler[0]'), 'z': ('path', f'pose.bones["fingers.{s}"].scale[0]')}
                drive(pb[f'm {f} base.{s}'], 'rotation_euler', 'b', {'b': b['b']}, 0)
                sg = me['rr fan'] * (1 if s == 'L' else -1) * {'index': 1, 'middle': .15, 'ring': -.7, 'pinky': -1.5}[f]
                drive(pb[f'm {f} base.{s}'], 'rotation_euler', f'(z-1)*{sg * .6:.4f}', {'z': b['z']}, 2)

    # face drivers
    import re
    def reach(n, ax):
        """lowest / highest local position of a handle on one axis"""
        out, inn, up, down = PANEL[n][2]
        if ax == 1: return -down, up
        return (-out, inn) if n.endswith('.R') else (-inn, out)
    for i in (0, 1):
        drive(pb['m lower'], 'location', 'v', {'v': ('path', f'pose.bones["mouth"].location[{i}]')}, i)
    drive(pb['m corners'], 'location', 'v*0.4', {'v': ('path', 'pose.bones["chin"].location[0]')}, 0)
    drive(pb['m corners'], 'location', 'v*0.4', {'v': ('path', 'pose.bones["chin"].location[1]')}, 1)
    for g, (chans, _) in FM.items():
        n = 'm ' + g; pb[n].rotation_mode = 'XYZ'
        for ch, ex in chans.items():
            vars = {}
            def var(kind, val):
                for k, v in vars.items():
                    if v == (kind, val): return k
                k = 'abcdefghijk'[len(vars)]; vars[k] = (kind, val); return k
            def value(tok, way):  # way: +1 / -1 = only that half counts, 0 = both halves
                if tok.startswith('eye_rx.'): return var('ROT_X', f'm {tok[-1]}_head01_eye_jnt') + '*57.3'
                name, ax = tok[:-2], 'xy'.index(tok[-1]); lo, hi = reach(name, ax)
                k = var('path', f'pose.bones["{name}"].location[{ax}]')
                sg = ''
                if ax == 0 and name.endswith('.R') and not name.startswith('pupil'): lo, hi, sg = -hi, -lo, '-'  # out = away from the nose
                up, dn = 1 / (hi or -lo), 1 / (-lo or hi)
                if way or abs(up - dn) < 1e-6: return f'{sg}{k}*{up if way >= 0 else dn:.4g}'
                return f'(max({sg}{k},0)*{up:.4g}+min({sg}{k},0)*{dn:.4g})'
            e = re.sub(r'max\(\{([^}]+)\},0\)', lambda m: f'max({value(m[1], 1)},0)', ex)
            e = re.sub(r'min\(\{([^}]+)\},0\)', lambda m: f'min({value(m[1], -1)},0)', e)
            e = re.sub(r'max\(-\{([^}]+)\},0\)', lambda m: f'max(-({value(m[1], -1)}),0)', e)
            e = re.sub(r'\{([^}]+)\}', lambda m: f'({value(m[1], 0)})', e)
            assert len(e) < 235, (g, ch, len(e), e)
            path, i = CH[ch]
            drive(pb[n], path, f'({e})*0.0174533' if ch[0] == 'r' else e, vars, i)
    for s in 'LR':
        c = con(f'm {s}_head01_eye_jnt', 'DAMPED_TRACK', 'eye target', track_axis='TRACK_NEGATIVE_Y')
        drive(c, 'influence', 'v', {'v': ('path', '["eyes follow target"]')})

    # ------------------------------------------------ looks
    S = {}
    S['ring'] = shape('ring', *join(circle(1, 40)))
    S['box'] = shape('box', *box())
    S['ball'] = shape('ball', *ball())
    S['line'] = shape('line', [(0, 0, 0), (0, 1, 0)], [(0, 1)])
    S['root'] = shape('root', *join(circle(1, 48, 'xy'), circle(.9, 48, 'xy'), loop([Vector(p) for p in ((-.14, -1.04, 0), (.14, -1.04, 0), (0, -1.24, 0))])))
    S['body'] = shape('body', *join(loop([Vector(p) for p in ((-1, 0, -.7), (-.7, 0, -1), (.7, 0, -1), (1, 0, -.7), (1, 0, .7), (.7, 0, 1), (-.7, 0, 1), (-1, 0, .7))]),
                                       loop([Vector(p) for p in ((1.04, 0, .16), (1.04, 0, -.16), (1.24, 0, 0))]), loop([Vector(p) for p in ((-1.04, 0, .16), (-1.04, 0, -.16), (-1.24, 0, 0))])))
    S['arc'] = shape('arc', *join(circle(1, 20, 'yz', a0=100, a1=260), ([(0, -.17, .98), (0, -.42, 1.12), (0, -.42, .72)], [(0, 1), (0, 2)]), ([(0, -.17, -.98), (0, -.42, -1.12), (0, -.42, -.72)], [(0, 1), (0, 2)])))
    S['shoulder'] = shape('shoulder', *join(circle(1, 16, 'yz', a0=30, a1=150), circle(.86, 16, 'yz', a0=30, a1=150)))
    S['bar'] = shape('bar', *join(loop([Vector(p) for p in ((-1, -.12, 0), (1, -.12, 0), (1.1, 0, 0), (1, .12, 0), (-1, .12, 0), (-1.1, 0, 0))])))
    S['disc'] = shape('disc', *disc())
    S['foot'] = shape('foot', *box())
    ol = [Vector((x, z, 0)) for x, z in rounded(SCREEN['w'] + .030, SCREEN['h'] + .030, .060)]; S['tablet'] = shape('tablet edge', *loop(ol))
    S['mouth ring'] = shape('mouth ring', [Vector((.078 * math.cos(t * math.pi / 24), .034 * math.sin(t * math.pi / 24), 0)) for t in range(48)], [(i, (i + 1) % 48) for i in range(48) if i % 4 < 2])
    S['diamond'] = shape('diamond', [(0, -1.25, 0), (1, 0, 0), (0, 1.25, 0), (-1, 0, 0)], (), [(0, 1, 2, 3)])

    def look(n, shp, colour, scale=1, off=(0, 0, 0), rot=(0, 0, 0), wire=2.0):
        p = pb[n]; p.custom_shape = S[shp]; p.use_custom_shape_bone_size = False
        p.custom_shape_scale_xyz = (scale,) * 3 if not isinstance(scale, (tuple, list, Vector)) else scale
        p.custom_shape_translation = off; p.custom_shape_rotation_euler = rot
        if hasattr(p, 'custom_shape_wire_width'): p.custom_shape_wire_width = wire
        
        for c in (p.color, arm.bones[n].color):
            c.palette = 'CUSTOM'; c.custom.normal = colour; c.custom.select = (1, 1, 1); c.custom.active = (1, 1, .55)
    def around(n, games, lo=None, hi=None, pad=1.12):
        """Half sizes and centre of the skin of these game bones in the control's own axes (y limited to lo..hi of bone length)."""
        Mi = arm.bones[n].matrix_local.inverted(); L = arm.bones[n].length
        q = [Mi @ p for g in games for p in pts.get(g, [])]
        if lo is not None: q = [p for p in q if lo * L <= p.y <= hi * L] or q
        mn = [min(p[i] for p in q) for i in range(3)]; mx = [max(p[i] for p in q) for i in range(3)]
        return [(b - a) / 2 * pad for a, b in zip(mn, mx)], [(a + b) / 2 for a, b in zip(mn, mx)]
    look('root', 'root', MID, .42, wire=2.5)
    sp = ['M_spine_1_jnt', 'M_spine_2_jnt', 'M_spine_3_jnt', 'L_arm_0_jnt', 'R_arm_0_jnt']
    h, c = around('body', sp[:2], -.5, 1); look('body', 'body', MID, (h[0] * 1.22, 1, h[2] * 1.25), (c[0], .0, c[2]), wire=2.8)
    h, c = around('hips', sp[:1], -1.2, 0); look('hips', 'ring', MID, (h[0], 1, h[2]), (c[0], -.07, c[2]))
    h, c = around('waist', sp[:3], 0, .6); look('waist', 'ring', MID, (h[0], 1, h[2]), (c[0], .03, c[2]))
    h, c = around('chest', sp[1:3], -.1, .5); look('chest', 'ring', MID, (h[0], 1, h[2]), (c[0], .05, c[2]))
    h, c = around('neck', ['M_neck_jnt', 'M_head_1_jnt', 'M_spine_3_jnt'], .2, .8, 1.25); r = min(max(h[0], h[2]), .085); look('neck', 'ring', MID, (r, 1, r), (0, .045, 0))
    h, c = around('head', ['M_head_1_jnt'], .2, 1.2); look('head', 'ring', MID, (h[0] * 1.15, 1, h[2] * 1.15), (0, face_top - hd.z + .03, c[2]), wire=2.5)
    if 'gun' in pb: 
        gp = [inv @ o.matrix_world @ Vector(c) for o in gun_parts for c in o.bound_box] or [P['Weapone1_jnt']]
        mid = sum(gp, Vector()) / len(gp); look('gun', 'ball', GREEN, .05, tuple(arm.bones['gun'].matrix_local.inverted() @ mid), wire=2.5)
    for s, col in (('L', LEFT), ('R', RIGHT)):
        g = lambda n: f'{s}_{n}_jnt'; m = 1 if s == 'L' else -1
        Z = arm.bones[f'shoulder.{s}'].matrix_local.to_3x3().transposed() @ UP
        look(f'shoulder.{s}', 'shoulder', col, .15, (0, arm.bones[f'shoulder.{s}'].length * .62, 0), (0, 0, 0) if Z.z > 0 else (0, math.pi, 0), wire=2.5)
        for n, gs, at, a, b in ((f'upper arm fk.{s}', ['arm_1'], .5, .3, .7), (f'forearm fk.{s}', ['arm_2', 'armTwist'], .45, .3, .7), (f'thigh fk.{s}', ['leg_1'], .5, .3, .7), (f'shin fk.{s}', ['leg_2'], .5, .3, .7)):
            h, c = around(n, [g(x) for x in gs], a, b, 1.2); look(n, 'ring', col, (h[0], 1, h[2]), (c[0], arm.bones[n].length * at, c[2]))
        h, c = around(f'hand fk.{s}', [g('arm_3')], pad=1.25); look(f'hand fk.{s}', 'ring', col, (h[0], 1, h[2]), (c[0], .03, c[2]))
        h, c = around(f'hand.{s}', [g('arm_3')], -.2, .45, 1.45); look(f'hand.{s}', 'box', col, (h[0], .017, h[2]), (c[0], .004, c[2]), wire=3)
        look(f'elbow.{s}', 'ball', col, .025); look(f'knee.{s}', 'ball', col, .03)
        for n in (f'line elbow.{s}', f'line knee.{s}'):
            look(n, 'line', col, 1, wire=1); pb[n].use_custom_shape_bone_size = True; arm.bones[n].hide_select = True
        h, c = around(f'foot.{s}', [g('leg_3'), g('foot_1')], pad=1.12)
        look(f'foot.{s}', 'foot', col, (h[0], h[1], h[2]), c, wire=2.8)
        look(f'foot roll.{s}', 'arc', col, .045, wire=2.5)
        for n in (f'toes.{s}', f'toes fk.{s}'):
            h, c = around(n, [g('foot_1')], pad=1.3); look(n, 'ring', col, (h[0], 1, h[2] * 1.1), (c[0], .035, c[2]))
        h, c = around(f'foot fk.{s}', [g('leg_3')], .2, .8, 1.25); look(f'foot fk.{s}', 'ring', col, (h[0], 1, h[2]), (c[0], .06, c[2]))
        # finger bar floats over the knuckles on the back of the hand
        F = arm.bones[f'fingers.{s}']; Fi = F.matrix_local.inverted(); ks = [Fi @ P[g(f'{f}_1')] for f in ('index', 'pinky')]
        back = -1 if (F.matrix_local.to_3x3().col[0].cross(F.matrix_local.to_3x3().col[1])).dot(Vector((m, 0, 0))) < 0 else 1
        look(f'fingers.{s}', 'bar', FINGER[s], abs(ks[0].x - ks[1].x) / 2 + .012, (0, .0, back * .04), wire=2.8)
        for f in ui.FINGERS:
            n = f'{f}.{s}'; h, c = around(n, [g(f'{f}_1')], .3, .9, 1.35); r = min(max(h[0], h[2]), .017 if f == 'thumb' else .015); L = arm.bones[n].length
            look(n, 'ring', FINGER[s], (r, 1, r), (c[0], L * .62, c[2]), wire=2.5)
            for j in (2, 3):
                n = f'{f} {j}.{s}'; h, c = around(n, [g(f'{f}_{j}')], pad=1.3); r = max(h[0], h[2]) * .9
                look(n, 'ring', JOINT, (r, 1, r), (c[0], arm.bones[n].length * .5, c[2]))
    for g in FM: look('tweak ' + g, 'ball', FACE, .0035, wire=1.5)
    look('tweak M_jaw_jnt', 'ball', FACE, .008, tuple(arm.bones['tweak M_jaw_jnt'].matrix_local.inverted() @ Vector((0, P['M_lipsDn_jnt'].y - .02, P['M_lipsDn_jnt'].z - .045))))
    look('eye target', 'ring', FACE, .045, rot=(0, 0, 0)); pb['eye target'].custom_shape_scale_xyz = (.055, 1, .025)
    look('face panel', 'tablet', PALE, 1, wire=1.5)
    for n, v in PANEL.items(): look(n, 'disc', LEFT if n.endswith('.L') else RIGHT if n.endswith('.R') else MID, v[4], wire=1.5)
    look('mouth', 'mouth ring', MID, 1, wire=2); look('look', 'diamond', MID, PANEL['look'][4], wire=1.5); look('tongue', 'disc', (1, .35, .55), PANEL['tongue'][4])

    # ------------------------------------------------ locks and limits
    for n in PANEL:
        p = pb[n]; rng = [reach(n, 0), reach(n, 1), (0, 0)]; p['rr reach'] = [PANEL[n][2][0], PANEL[n][2][1], PANEL[n][2][2], PANEL[n][2][3]]
        p.lock_location = [lo == hi for lo, hi in rng]; p.lock_rotation = p.lock_scale = (True,) * 3; p.lock_rotation_w = True; p.lock_rotations_4d = True
        c = p.constraints.new('LIMIT_LOCATION'); c.owner_space = 'LOCAL'; c.use_transform_limit = True
        for a, (lo, hi) in zip('xyz', rng):
            for w, val in (('min', lo), ('max', hi)): setattr(c, f'use_{w}_{a}', True); setattr(c, f'{w}_{a}', val)
    for s in 'LR':
        for n in ('upper arm fk', 'forearm fk', 'hand fk', 'thigh fk', 'shin fk', 'foot fk', 'toes fk', 'toes', 'fingers', 'foot roll') + tuple(f + e for f in ui.FINGERS for e in ('', ' 2', ' 3')):
            pb[f'{n}.{s}'].lock_location = (True,) * 3
        for n in ('forearm fk', 'shin fk', 'foot roll', 'fingers') + tuple(f + e for f in ui.FINGERS for e in (' 2', ' 3')):
            p = pb[f'{n}.{s}']; p.rotation_mode = 'XYZ'; p.lock_rotation = (False, True, True)
        pb[f'fingers.{s}'].lock_scale = (False, True, True)
        for n in ('elbow', 'knee'): pb[f'{n}.{s}'].lock_rotation = (True,) * 3; pb[f'{n}.{s}'].lock_scale = (True,) * 3
    for n in ('waist', 'chest', 'neck', 'head'): pb[n].lock_location = (True,) * 3
    # show only the controls that work right now
    own = pb['root']; new_hide = hasattr(own, 'hide')
    for s in 'LR':
        for k, iks, fks in (('arm', ('hand', 'elbow', 'line elbow'), ('upper arm fk', 'forearm fk', 'hand fk')), ('leg', ('foot', 'foot roll', 'toes', 'knee', 'line knee'), ('thigh fk', 'shin fk', 'foot fk', 'toes fk'))):
            for names, ex in ((iks, 'v<0.5'), (fks, 'v>=0.5')):
                for n in names:
                    tgt = pb[f'{n}.{s}'] if new_hide else arm.bones[f'{n}.{s}']
                    drive(tgt, 'hide', ex, {'v': ('path', f'["{k} ik {s}"]')})
    tgt = pb['eye target'] if new_hide else arm.bones['eye target']
    drive(tgt, 'hide', 'v<0.01', {'v': ('path', '["eyes follow target"]')})

    arm.display_type = 'STICK'; arm.show_bone_custom_shapes = True; arm.show_bone_colors = True
    ao.show_in_front = True; bpy.ops.object.mode_set(mode='OBJECT')
    ao['mirror body'] = False; ao['mirror face'] = False; ao.id_properties_ui('mirror face').update(description='Move a dot on one side of the face and the other side does the same')
    skin = [o for o in meshes if o.parent_type != 'BONE' and any(k in o.name.lower() for k in ('head', 'brow', 'lash', 'beard'))]
    make_tablet(ao, skin, centre)
    bpy.context.view_layer.update()
    return G0
