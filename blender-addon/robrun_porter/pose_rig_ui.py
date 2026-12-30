"""Rob Run posing rig: side panel, presets, IK / FK snapping, face mirror, and taking over a pose or clip from the game."""
import bpy, math
from mathutils import Matrix, Vector

FINGERS = ('index', 'middle', 'ring', 'pinky', 'thumb')

# control -> game bone it carries (S = side letter in game names)
CENTER = [('body', 'M_spine_1_jnt'), ('waist', 'M_spine_2_jnt'), ('chest', 'M_spine_3_jnt'),
          ('neck', 'M_neck_jnt'), ('head', 'M_head_1_jnt')]
ARM = [('upper arm fk', 'arm_1_jnt'), ('forearm fk', 'arm_2_jnt'), ('hand fk', 'arm_3_jnt')]
LEG = [('thigh fk', 'leg_1_jnt'), ('shin fk', 'leg_2_jnt'), ('foot fk', 'leg_3_jnt'), ('toes fk', 'foot_1_jnt')]

FACE_REST = ('inner brow.L', 'inner brow.R', 'outer brow.L', 'outer brow.R', 'upper lid.L', 'upper lid.R', 'lower lid.L', 'lower lid.R',
             'look', 'pupil.L', 'pupil.R', 'nostril.L', 'nostril.R', 'cheek.L', 'cheek.R', 'mouth', 'mouth corner.L', 'mouth corner.R',
             'upper lip', 'lower lip', 'tongue', 'chin')

# (sideways, up / down) from -1 to 1 of each handle's reach. Sideways: + = away from the nose. '.LR' sets both sides.
FACES = {
    'Neutral': {},
    'Happy': {'mouth corner.LR': (.8, 1), 'lower lid.LR': (0, .45), 'inner brow.LR': (0, .5), 'outer brow.LR': (0, .3), 'upper lip': (0, .4),
              'lower lip': (0, .2), 'chin': (0, -.16)},
    'Smirk': {'mouth corner.L': (.6, .9), 'mouth corner.R': (0, .05), 'mouth': (.25, 0), 'lower lid.L': (0, .45), 'lower lid.R': (0, .2),
              'outer brow.L': (0, .7), 'inner brow.L': (0, .3), 'inner brow.R': (0, -.35), 'outer brow.R': (0, -.1)},
    'Angry': {'inner brow.LR': (-1, -1), 'outer brow.LR': (0, .25), 'lower lid.LR': (0, .55), 'nostril.LR': (0, .8), 'upper lip': (0, .5),
              'lower lip': (0, -.8), 'mouth corner.LR': (.35, -.3), 'chin': (0, -.12)},
    'Shout': {'inner brow.LR': (-1, -.9), 'outer brow.LR': (0, .3), 'lower lid.LR': (0, .4), 'nostril.LR': (0, .9), 'upper lip': (0, .7),
              'lower lip': (0, -.6), 'mouth corner.LR': (.35, -.1), 'chin': (0, -.9)},
    'Shocked': {'inner brow.LR': (0, 1), 'outer brow.LR': (0, .9), 'upper lid.LR': (0, 1), 'chin': (0, -.85), 'mouth corner.LR': (-.3, -.1)},
    'Scared': {'inner brow.LR': (-.6, 1), 'outer brow.LR': (0, -.1), 'upper lid.LR': (0, .9), 'chin': (0, -.35), 'mouth corner.LR': (.7, -.45),
               'lower lip': (0, -.7), 'upper lip': (0, .15)},
    'Sad': {'inner brow.LR': (-.55, 1), 'outer brow.LR': (0, -.8), 'upper lid.LR': (0, -.3), 'mouth corner.LR': (0, -.8), 'lower lip': (0, .3),
            'look': (0, -.35)},
    'Suspicious': {'inner brow.LR': (-.5, -.6), 'outer brow.L': (0, .5), 'outer brow.R': (0, -.3), 'upper lid.LR': (0, -.3), 'lower lid.LR': (0, .7),
                   'look': (.7, 0), 'mouth corner.LR': (-.1, -.25)},
    'Laugh': {'mouth corner.LR': (.9, 1), 'upper lip': (0, .6), 'lower lip': (0, -.2), 'chin': (0, -.65), 'upper lid.LR': (0, -.45), 'lower lid.LR': (0, .9),
              'inner brow.LR': (0, .45), 'outer brow.LR': (0, .5), 'nostril.LR': (0, .3)},
    'Evil grin': {'mouth corner.LR': (.9, .9), 'upper lip': (0, .45), 'lower lip': (0, -.35), 'chin': (0, -.08), 'inner brow.LR': (-1, -1),
                  'outer brow.LR': (0, .8), 'upper lid.LR': (0, -.15), 'lower lid.LR': (0, .5), 'nostril.LR': (0, .3)},
    'Wink': {'upper lid.L': (0, -1), 'lower lid.L': (0, .8), 'inner brow.L': (-.2, -.4), 'outer brow.L': (0, -.4), 'inner brow.R': (0, .5),
             'outer brow.R': (0, .7), 'mouth corner.L': (.7, .95), 'mouth corner.R': (.3, .4), 'lower lid.R': (0, .2)},
    'Confused': {'inner brow.L': (0, .7), 'outer brow.L': (0, .9), 'inner brow.R': (-.8, -.7), 'outer brow.R': (0, -.3), 'upper lid.L': (0, .3),
                 'lower lid.R': (0, .5), 'mouth': (-.3, 0), 'mouth corner.L': (-.1, -.4), 'mouth corner.R': (.2, .1), 'chin': (0, -.08)},
    'Worried': {'inner brow.LR': (-.7, .9), 'outer brow.LR': (0, -.4), 'upper lid.LR': (0, .35), 'lower lid.LR': (0, .2), 'mouth corner.LR': (.3, -.5),
                'lower lip': (0, .35), 'look': (-.35, .1)},
    'Crying': {'inner brow.LR': (-.9, 1), 'outer brow.LR': (0, -.9), 'upper lid.LR': (0, -.7), 'lower lid.LR': (0, .9), 'nostril.LR': (0, .5),
               'mouth corner.LR': (.7, -.9), 'upper lip': (0, .4), 'lower lip': (0, -.4), 'chin': (0, -.4)},
    'Pain': {'inner brow.LR': (-1, -.5), 'outer brow.LR': (0, -.5), 'upper lid.LR': (0, -1), 'lower lid.LR': (0, 1), 'nostril.LR': (0, .9),
             'mouth corner.LR': (.9, -.1), 'upper lip': (0, .8), 'lower lip': (0, -.9), 'chin': (0, -.12)},
    'Disgusted': {'inner brow.LR': (-.8, -.7), 'outer brow.LR': (0, -.1), 'upper lid.LR': (0, -.25), 'lower lid.LR': (0, .7), 'nostril.LR': (0, 1),
                  'upper lip': (0, .7), 'lower lip': (0, .7), 'mouth corner.LR': (.1, -.7)},
    'Bored': {'upper lid.LR': (0, -.5), 'inner brow.LR': (0, -.1), 'outer brow.LR': (0, -.3), 'look': (.5, -.1), 'mouth corner.LR': (0, -.3)},
    'Eye roll': {'look': (.35, 1), 'upper lid.LR': (0, -.15), 'inner brow.LR': (0, .5), 'outer brow.LR': (0, .5), 'mouth corner.L': (.4, -.1),
                 'mouth corner.R': (0, -.4)},
    'Asleep': {'upper lid.LR': (0, -1), 'inner brow.LR': (0, .1), 'outer brow.LR': (0, -.2), 'lower lip': (0, .15), 'mouth corner.LR': (0, -.1)},
    'Knocked out': {'pupil.L': (.3, .8), 'pupil.R': (.3, .5), 'upper lid.LR': (0, -.35), 'inner brow.LR': (0, .4), 'outer brow.LR': (0, -.2), 'chin': (.2, -.45),
                    'mouth corner.LR': (0, -.3)},
    'Kiss': {'mouth corner.LR': (-.65, .05), 'upper lip': (0, -.35), 'lower lip': (0, .45), 'upper lid.LR': (0, -.6), 'inner brow.LR': (0, .4), 'outer brow.LR': (0, .4)},
    'Puffed cheeks': {'cheek.LR': (.65, 0), 'mouth corner.LR': (-.3, 0), 'upper lip': (0, -.2), 'lower lip': (0, .3), 'inner brow.LR': (0, .6), 'outer brow.LR': (0, .6), 'upper lid.LR': (0, .4)},
    'Crazy': {'upper lid.L': (0, 1), 'upper lid.R': (0, .5), 'lower lid.L': (0, -.6), 'lower lid.R': (0, .5), 'inner brow.L': (0, .8), 'outer brow.L': (0, 1),
              'inner brow.R': (-.8, -.7), 'outer brow.R': (0, .5), 'pupil.LR': (-.35, 0), 'mouth corner.LR': (1, 1), 'upper lip': (0, .6),
              'lower lip': (0, -.5), 'chin': (0, -.25)},
}

# absolute bends in degrees: knuckle, middle joint, tip, sideways fan (+ = away from the middle finger, towards the thumb)
HANDS = {
    'Relaxed': None,
    'Flat': {'index': (0, 4, 3, 0), 'middle': (0, 4, 3, 0), 'ring': (0, 4, 3, 0), 'pinky': (0, 4, 3, 0), 'thumb': (0, 0, 0, 0)},
    'Spread': {'index': (-4, 3, 2, 14), 'middle': (-4, 3, 2, 2), 'ring': (-4, 3, 2, -10), 'pinky': (-4, 3, 2, -22), 'thumb': (-18, -8, -8, 14)},
    'Fist': {'index': (72, 98, 62, 0), 'middle': (76, 100, 62, 0), 'ring': (78, 100, 62, 0), 'pinky': (80, 98, 62, 0), 'thumb': (24, 38, 48, -14)},
    'Point': {'index': (0, 5, 3, 0), 'middle': (74, 100, 62, 0), 'ring': (78, 100, 62, 0), 'pinky': (80, 98, 62, 0), 'thumb': (24, 38, 44, -14)},
    'Thumbs up': {'index': (72, 98, 62, 0), 'middle': (76, 100, 62, 0), 'ring': (78, 100, 62, 0), 'pinky': (80, 98, 62, 0), 'thumb': (-24, -10, -14, 18)},
    'Peace': {'index': (0, 4, 3, 12), 'middle': (0, 4, 3, -8), 'ring': (78, 98, 60, 0), 'pinky': (80, 96, 60, 0), 'thumb': (26, 40, 44, -14)},
    'Grip': {'index': (40, 55, 30, 0), 'middle': (48, 62, 34, 0), 'ring': (50, 62, 34, 0), 'pinky': (52, 60, 34, 0), 'thumb': (14, 18, 20, 0)},
    'Claw': {'index': (-6, 58, 42, 10), 'middle': (-6, 58, 42, 1), 'ring': (-6, 58, 42, -9), 'pinky': (-6, 58, 42, -20), 'thumb': (-8, 22, 38, 8)},
}


def upd():
    bpy.context.view_layer.update()


def rest(ao, n):
    return ao.data.bones[n].matrix_local


def carry(ao, ctrl, game, G):
    """Pose matrix the control needs so that the game bone ends at G."""
    return G @ rest(ao, game).inverted() @ rest(ao, ctrl)


def put(ao, ctrl, M):
    pb = ao.pose.bones.get(ctrl)
    if pb is None: return
    pb.matrix = M
    upd()


def pole_point(ao, a, b, c, ctrl, G):
    """Where the elbow / knee control has to sit for the limb a-b-c in pose G."""
    A, B, C = (G[n].to_translation() for n in (a, b, c))
    line = (C - A).normalized()
    off = (B - A) - line * (B - A).dot(line)
    Rb = rest(ao, a)
    want = (G[a] @ Rb.inverted()).to_3x3() @ (rest(ao, ctrl).to_translation() - rest(ao, b).to_translation())
    want = want - line * want.dot(line)
    if off.length < 0.012: off = want  # nearly straight: trust the bone's own twist
    dist = (rest(ao, ctrl).to_translation() - rest(ao, b).to_translation()).length
    return B + off.normalized() * dist


def bend_error(ao, a, b, c, ctrl, G):
    """A dragged hand or foot bends the limb in one plane; the game does not always. True when that would show."""
    A, B, C = (G[n].to_translation() for n in (a, b, c)); line = (C - A).normalized(); off = (B - A) - line * (B - A).dot(line)
    r = [rest(ao, n).to_translation() for n in (a, b, c)]
    if max(abs((B - A).length - (r[1] - r[0]).length), abs((C - B).length - (r[2] - r[1]).length)) > 0.004: return True  # some clips stretch the limb
    if off.length < 0.001: return False
    want = (G[a] @ rest(ao, a).inverted()).to_3x3() @ (rest(ao, ctrl).to_translation() - rest(ao, b).to_translation()); want -= line * want.dot(line)
    turn = off.angle(want, 0)
    return 2 * off.length * math.sin(turn / 2) > 0.004 if off.length < 0.012 else turn > 0.3


def pose_of(ao):
    return {p.name: p.matrix.copy() for p in ao.pose.bones if p.name.endswith('_jnt') or p.name in ('Player_Man', 'WeaponSubJoint')}


def match_limb(ao, G, side, arm, ik=True, fk=True):
    s = side + '_'
    names = ARM if arm else LEG
    if fk:
        for c, g in names: put(ao, f'{c}.{side}', carry(ao, f'{c}.{side}', s + g, G[s + g]))
    if ik:
        a, b, c = (s + g for _, g in names[:3])
        if arm:
            put(ao, f'hand.{side}', carry(ao, f'hand.{side}', c, G[c]))
        else:
            ao.pose.bones[f'foot roll.{side}'].matrix_basis = Matrix()
            put(ao, f'foot.{side}', carry(ao, f'foot.{side}', c, G[c]))
            put(ao, f'toes.{side}', carry(ao, f'toes.{side}', s + 'foot_1_jnt', G[s + 'foot_1_jnt']))
        pole = ('elbow.' if arm else 'knee.') + side
        M = ao.pose.bones[pole].matrix.copy(); M.translation = pole_point(ao, a, b, c, pole, G)
        put(ao, pole, M)


def table():
    """control -> game bone whose pose it takes over"""
    out = {c: g for c, g in CENTER}
    for s in 'LR':
        out['shoulder.' + s] = s + '_arm_0_jnt'
        for c, g in ARM + LEG: out[f'{c}.{s}'] = f'{s}_{g}'
        out['hand.' + s] = s + '_arm_3_jnt'; out['foot.' + s] = s + '_leg_3_jnt'; out['toes.' + s] = s + '_foot_1_jnt'
        for f in FINGERS:
            for j, e in enumerate(('', ' 2', ' 3')): out[f'{f}{e}.{s}'] = f'{s}_{f}_{j + 1}_jnt'
    out['gun'] = 'Weapone1_jnt'
    return out


class Fit:
    """Works out where every control has to be so that the character takes a game pose, without asking Blender in between."""
    def __init__(self, ao):
        self.ao = ao; B = ao.data.bones; self.R = {b.name: b.matrix_local.copy() for b in B}; self.up = {b.name: b.parent.name if b.parent else None for b in B}
        self.L = {n: (self.R[p].inverted() @ self.R[n] if p else self.R[n]) for n, p in self.up.items()}
        self.T = {c: g for c, g in table().items() if c in B and g in B}
        self.T.update({b.name: b.name[6:] for b in B if b.name.startswith('tweak ')})
        self.poles = {f'{n}.{s}': tuple(f'{s}_{j}' for j in js) for s in 'LR' for n, js in (('elbow', ('arm_1_jnt', 'arm_2_jnt', 'arm_3_jnt')), ('knee', ('leg_1_jnt', 'leg_2_jnt', 'leg_3_jnt')))}
        led = {p.name for p in ao.pose.bones if any(c.name.startswith('follow') for c in p.constraints)}
        self.led = led; self.bad = set()  # limbs that are only right with each joint rotated
        self.bend = {f'm {f} {j}.{s}': (f'{f}.{s}', ao.pose.bones[f'{f}.{s}'][f'rr c{j}']) for s in 'LR' for f in FINGERS for j in (2, 3)}
        self.aim = {}
        for s in 'LR': self.aim['m elbow turn.' + s] = 'hand.' + s; self.aim['m knee turn.' + s] = 'm ankle.' + s

    def pose(self, n):
        m = self.memo.get(n)
        if m is None: m = self.memo[n] = self._pose(n)
        return m

    def _pose(self, n):
        g = self.T.get(n)
        if g in self.G: return self.G[g] @ self.R[g].inverted() @ self.R[n]
        if n in self.G: return self.G[n]
        if n.startswith('m hand space'): return self.pose('chest') @ self.R['chest'].inverted() @ self.R[n]
        p = self.up[n]; M = self.pose(p) @ self.L[n] if p else self.R[n].copy()
        if n in self.bend:
            c, k = self.bend[n]; q = self.basis(c).to_euler('XYZ').x; M = M @ Matrix.Rotation(max(q, q * .5) * k, 4, 'X')
        elif n in self.aim:
            at = M.to_translation(); q = M.col[1].to_3d().rotation_difference(self.pose(self.aim[n]).to_translation() - at)
            M = Matrix.Translation(at) @ q.to_matrix().to_4x4() @ Matrix.Translation(-at) @ M
        elif n in self.poles:
            t = pole_point(self.ao, *self.poles[n], n, self.G); M = M @ Matrix.Translation(M.inverted() @ t)
        return M

    def basis(self, n):
        p = self.up[n]; return ((self.pose(p) @ self.L[n]) if p else self.L[n]).inverted() @ self.pose(n)

    def __call__(self, G):
        from . import lib
        self.G, self.memo = G, {}
        for n, (a, b, c) in self.poles.items():
            if bend_error(self.ao, a, b, c, n, G): self.bad.add(('arm ik ' if n[0] == 'e' else 'leg ik ') + n[-1])
        out = {n: self.basis(n) for n in (*self.T, *self.poles) if n in self.poles or self.T[n] in G}
        out.update({n: self.basis(n) for n in G if n in self.R and n not in self.led})  # game bones without a control: bag, magazine
        for s in 'LR':
            tw, hand = s + '_armTwist_jnt', s + '_arm_3_jnt'
            if tw in out and hand in G: out[tw] = lib.untwist(out[tw], self.L[hand].inverted() @ G[self.up[hand]].inverted() @ G[hand])
        return out


def neutral(ao):
    """Settings a game pose is worked out for, and nothing left on the other controls."""
    for s in 'LR':
        ao['arm ik ' + s] = ao['leg ik ' + s] = 1.0; ao['hand follows ' + s] = 1
    ao['head follows chest'] = 1.0; ao['eyes follow target'] = 0.0
    for p in ao.pose.bones: p.matrix_basis = Matrix()


def match(ao, G):
    """Move the controls so the character takes the pose G (game bone name -> pose matrix)."""
    neutral(ao)
    fit = Fit(ao)
    for n, M in fit(G).items(): ao.pose.bones[n].matrix_basis = M
    for k in fit.bad: ao[k] = 0.0
    ao.update_tag(); upd()


def take_clip(ao, name, poses, first=1):
    """Key a game clip onto the controls, so it can be edited with them. Controls that never move get no keys."""
    neutral(ao); fit = Fit(ao); F = [fit(G) for G in poses]
    for k in fit.bad: ao[k] = 0.0
    if ao.animation_data and ao.animation_data.action: ao.animation_data.action = None
    ao.animation_data_create(); act = bpy.data.actions.new(name); ao.animation_data.action = act
    for n in F[0]:
        pb = ao.pose.bones[n]; still = all(max(abs(a - b) for r, q in zip(m[n], F[0][n]) for a, b in zip(r, q)) < 1e-5 for m in F)
        pb.matrix_basis = F[0][n]
        if still: continue
        rot = 'rotation_quaternion' if pb.rotation_mode == 'QUATERNION' else 'rotation_euler'
        move = any((m[n].translation - F[0][n].translation).length > 1e-5 for m in F) or F[0][n].translation.length > 1e-5
        last = None
        for i, m in enumerate(F):
            if rot == 'rotation_quaternion':
                q = m[n].to_quaternion()
                if last is not None and q.dot(last) < 0: q.negate()
            else: q = m[n].to_euler(pb.rotation_mode, last) if last is not None else m[n].to_euler(pb.rotation_mode)
            last = q; setattr(pb, rot, q); pb.keyframe_insert(rot, frame=first + i)
            if move: pb.location = m[n].translation; pb.keyframe_insert('location', frame=first + i)
    ao.update_tag(); upd(); return act


def set_face(ao, values):
    for n in FACE_REST: ao.pose.bones[n].location = (0, 0, 0)
    for n, (x, y) in values.items():
        for name in ((n[:-2] + 'L', n[:-2] + 'R') if n.endswith('.LR') else (n,)):
            pb = ao.pose.bones[name]; x0, x1, y0, y1 = pb['rr reach']  # out, in, up, down reach in metres
            u = x * (x0 if x > 0 else x1)
            pb.location = (-u if name.endswith('.R') else u, y * (y0 if y > 0 else y1), 0)
    if mirrors(ao): seen(ao)  # an expression may be one-sided on purpose
    upd()


def set_hand(ao, side, preset):
    B = ao.data.bones; P = ao.pose.bones
    for c in ('fingers',) + tuple(f + e for f in FINGERS for e in ('', ' 2', ' 3')):
        P[f'{c}.{side}'].matrix_basis = Matrix()
    if preset:
        for f, (a, b, c, fan) in preset.items():
            n1, n2, n3 = (B[f'{f}{e}.{side}'] for e in ('', ' 2', ' 3'))
            r2 = math.degrees((n1.matrix_local.inverted() @ n2.matrix_local).to_euler().x)
            r3 = math.degrees((n2.matrix_local.inverted() @ n3.matrix_local).to_euler().x)
            p1 = P[n1.name]
            flat = p1['rr flat'] if f != 'thumb' else 0
            sgn = 1 if side == 'L' else -1
            k = a - flat; curl = k if k > 0 else k * .5
            if f == 'thumb': r2 = r3 = 0
            p1.rotation_euler = (math.radians(k), 0, math.radians(fan) * sgn * p1['rr fan'])
            P[n2.name].rotation_euler = (math.radians(b - r2 - curl * p1['rr c2']), 0, 0)
            P[n3.name].rotation_euler = (math.radians(c - r3 - curl * p1['rr c3']), 0, 0)
    upd()


# ---------------------------------------------------------------- mirror: move one side of the face or body, the other side follows
QUIET = set()
SEEN = {}  # rig -> (frame, {control: pose}) as it was after the last update


def face_pairs(ao):
    P = ao.pose.bones
    for n in FACE_REST:
        if n.endswith('.L'): yield P[n], P[n[:-1] + 'R']
    for p in P:
        if p.name.startswith('tweak L_') and 'tweak R_' + p.name[8:] in P: yield p, P['tweak R_' + p.name[8:]]


LIMBS = (('shoulder', 'elbow', 'hand', 'upper arm fk', 'forearm fk', 'hand fk'),
         ('foot', 'foot roll', 'knee', 'toes', 'thigh fk', 'shin fk', 'foot fk', 'toes fk'),
         *(('fingers',) if f is None else (f, f + ' 2', f + ' 3') for f in (None, *FINGERS)))


def body_groups(ao):
    """Controls that go over to the other side together: a whole arm, a whole leg, each finger."""
    P = ao.pose.bones
    return [[(P[n + '.L'], P[n + '.R']) for n in g if n + '.L' in P and n + '.R' in P] for g in LIMBS]


def snap(ao):
    return {p.name: p.matrix_basis.copy() for g in (face_pairs(ao), *body_groups(ao)) for pair in g for p in pair}


def mirrors(ao):
    return bool(ao.get('mirror face') or ao.get('mirror body'))


def body_mirror(ao, l, r):
    """Copy the changed side of an arm, leg or finger. The left hand on the gun is moved by the gun, not by the mirror."""
    return not (l.name[:-2] in LIMBS[0] and 2 in (ao['hand follows L'], ao['hand follows R']))


def seen(ao):
    SEEN[ao.name] = (bpy.context.scene.frame_current, snap(ao))


def same(a, b):
    return all(abs(x - y) < 1e-7 for r, q in zip(a, b) for x, y in zip(r, q))


def mirror_to(ao, src, dst):
    M = src.matrix_basis
    if src.name.startswith('pupil'): loc, R = M.translation.copy(), M.to_3x3()  # both eyes look the same way
    else:
        F = Matrix.Diagonal((-1, 1, 1)); T = rest(ao, dst.name).to_3x3().normalized().transposed() @ F @ rest(ao, src.name).to_3x3().normalized()
        loc, R = T @ M.translation, T @ M.to_3x3() @ T.transposed()
    N = R.to_4x4(); N.translation = loc
    keys = ('location',)
    if src.name in FACE_REST: dst.location = loc
    elif src.name.startswith('tweak'): dst.matrix_basis = N
    else:
        dst.location = loc; dst.scale = src.scale
        if dst.rotation_mode == 'QUATERNION': dst.rotation_quaternion = R.to_quaternion(); keys += ('rotation_quaternion',)
        elif dst.rotation_mode == 'AXIS_ANGLE': dst.matrix_basis = N; keys += ('rotation_axis_angle',)
        else: dst.rotation_euler = R.to_euler(dst.rotation_mode); keys += ('rotation_euler',)
    if bpy.context.scene.tool_settings.use_keyframe_insert_auto:
        for k in keys: dst.keyframe_insert(k)


@bpy.app.handlers.persistent
def rrpose_mirror(scene, dg=None):
    if dg is None: return
    for u in dg.updates:
        if not isinstance(u.id, bpy.types.Object) or u.id.type != 'ARMATURE': continue
        ao = u.id.original
        if not mirrors(ao): SEEN.pop(ao.name, None); continue
        if ao.name in QUIET: continue
        old = SEEN.get(ao.name)
        if old is None or old[0] != scene.frame_current: seen(ao); continue  # switched on just now, or playing an animation
        hit = False; moved = lambda p: p.name not in old[1] or not same(p.matrix_basis, old[1][p.name])
        for on, groups in (('mirror face', [[x] for x in face_pairs(ao)]), ('mirror body', body_groups(ao))):
            for g in groups:
                ml, mr = any(moved(l) for l, _ in g), any(moved(r) for _, r in g)
                if ml != mr and ao.get(on):  # both moved: a preset, or both picked by hand
                    for l, r in g:
                        if on == 'mirror face' or body_mirror(ao, l, r): mirror_to(ao, *((l, r) if ml else (r, l)))
                hit = hit or ml or mr
        if hit: seen(ao)


@bpy.app.handlers.persistent
def rrpose_mirror_forget(*_):
    SEEN.clear()  # after undo or loading a file nothing was moved by hand
    for ao in bpy.data.objects:
        if ao.type == 'ARMATURE' and mirrors(ao): seen(ao)


TABLETS = {'camera': None}  # whether the camera rays see the tablets now; None = look at every object again


def unseen(ob):
    """Never in reflections, light or shadows. The camera sees it until a viewport goes to Rendered (tablets_watch)."""
    for k in ('diffuse', 'glossy', 'transmission', 'volume_scatter', 'shadow'): setattr(ob, 'visible_' + k, False)
    TABLETS['camera'] = None


def tablets_watch():
    """EEVEE also draws Material Preview, and Blender has one camera switch for both: off only while a viewport is Rendered.
    Final renders never show the tablets (hide_render)."""
    if bpy.app.is_job_running('RENDER'): return
    see = not any(a.type == 'VIEW_3D' and a.spaces.active.shading.type == 'RENDERED' for w in bpy.context.window_manager.windows for a in w.screen.areas)
    if see == TABLETS['camera']: return
    for ob in bpy.data.objects:
        if ob.get('rr tablet') and ob.library is None and ob.visible_camera != see: ob.visible_camera = see
    TABLETS['camera'] = see


@bpy.app.handlers.persistent
def rrpose_tablets_unseen(*_):
    for ob in bpy.data.objects:  # rigs made before the tablet was hidden from the rendered viewport
        if ob.get('rr tablet') and ob.visible_shadow + ob.visible_transmission and ob.library is None: unseen(ob)
    TABLETS['camera'] = None


@bpy.app.handlers.persistent
def rrpose_tablets_again(*_): TABLETS['camera'] = None  # undo brings back the old switch


def handlers(on=True):
    H = bpy.app.handlers
    for lst, f in ((H.depsgraph_update_post, rrpose_mirror), (H.undo_post, rrpose_mirror_forget), (H.redo_post, rrpose_mirror_forget), (H.load_post, rrpose_mirror_forget), (H.load_post, rrpose_tablets_unseen), (H.undo_post, rrpose_tablets_again), (H.redo_post, rrpose_tablets_again)):
        for x in [x for x in lst if x.__name__ == f.__name__]: lst.remove(x)
        if on: lst.append(f)


def rig_of(context):
    ob = context.object
    while ob is not None and ob.type != 'ARMATURE': ob = ob.parent
    return ob if ob is not None and ob.get('rr pose rig') else None


class quiet:
    """The mirror looks away while a button changes how a limb works: the pose is meant to stay."""
    def __init__(self, ao): self.ao = ao
    def __enter__(self): QUIET.add(self.ao.name)
    def __exit__(self, *_):
        QUIET.discard(self.ao.name)
        if mirrors(self.ao): seen(self.ao)


def switch(ao, side, arm, to_ik):
    match_limb(ao, pose_of(ao), side, arm, ik=to_ik, fk=not to_ik)
    ao[('arm' if arm else 'leg') + ' ik ' + side] = 1.0 if to_ik else 0.0; ao.update_tag(); upd()


def follow(ao, side, to):
    h, e = ao.pose.bones['hand.' + side], ao.pose.bones['elbow.' + side]; H, E = h.matrix.copy(), e.matrix.copy()
    ao['hand follows ' + side] = to; ao.update_tag(); upd()
    put(ao, h.name, H); put(ao, e.name, E)


class Base:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context): return rig_of(context) is not None


class RRPOSE_OT_face(Base, bpy.types.Operator):
    bl_idname = 'rrpose.face'; bl_label = 'Face'; bl_description = 'Set the face panel to this expression. Fine-tune it on the panel after'
    name: bpy.props.StringProperty()

    def execute(self, context):
        set_face(rig_of(context), FACES[self.name]); return {'FINISHED'}


class RRPOSE_OT_hand(Base, bpy.types.Operator):
    bl_idname = 'rrpose.hand'; bl_label = 'Hand'; bl_description = 'Set the fingers of the chosen hand'
    name: bpy.props.StringProperty()

    def execute(self, context):
        ao = rig_of(context)
        for s in {'L': 'L', 'R': 'R', 'B': 'LR'}[context.window_manager.rrpose_side]: set_hand(ao, s, HANDS[self.name])
        return {'FINISHED'}


class RRPOSE_OT_switch(Base, bpy.types.Operator):
    bl_idname = 'rrpose.switch'; bl_label = 'Switch limb'
    bl_description = 'Switch this limb between IK (drag the hand or foot) and FK (rotate each joint). The pose stays the same'
    side: bpy.props.StringProperty(); arm: bpy.props.BoolProperty()

    def execute(self, context):
        ao = rig_of(context); key = ('arm' if self.arm else 'leg') + ' ik '; to_ik = ao[key + self.side] < .5
        with quiet(ao):
            for s in 'LR' if ao.get('mirror body') else self.side: switch(ao, s, self.arm, to_ik)
        return {'FINISHED'}


class RRPOSE_OT_space(Base, bpy.types.Operator):
    bl_idname = 'rrpose.space'; bl_label = 'Hand follows'; bl_description = 'What this hand sticks to. The hand does not jump when you switch'
    side: bpy.props.StringProperty(); to: bpy.props.IntProperty()

    def execute(self, context):
        ao = rig_of(context)
        with quiet(ao):
            for s in 'LR' if ao.get('mirror body') and self.to != 2 else self.side: follow(ao, s, self.to)
        return {'FINISHED'}


class RRPOSE_OT_mirror(Base, bpy.types.Operator):
    bl_idname = 'rrpose.mirror'; bl_label = 'Mirror body'
    bl_description = 'Move an arm, hand, finger or leg on one side and the other side does the same. The other side changes when you move something'

    def execute(self, context):
        ao = rig_of(context); on = not ao.get('mirror body')
        with quiet(ao):
            if on:  # both sides have to work the same way, or the copy would land somewhere else
                for arm, k in ((True, 'arm ik '), (False, 'leg ik ')):
                    if (ao[k + 'L'] > .5) != (ao[k + 'R'] > .5):
                        switch(ao, 'L' if ao[k + 'L'] < .5 else 'R', arm, True)
                if 2 not in (ao['hand follows L'], ao['hand follows R']) and ao['hand follows L'] != ao['hand follows R']:
                    for s in 'LR':
                        if ao['hand follows ' + s] != 1: follow(ao, s, 1)
        ao['mirror body'] = on
        if on: seen(ao)
        ao.update_tag(); upd(); return {'FINISHED'}


def show_tablet(ao, on):
    ao.data.collections['face'].is_visible = on
    for o in ao.children:
        if o.get('rr tablet') and o.type == 'MESH' and len(o.modifiers) + len(o.data.polygons): o.hide_viewport = not on


def tablet_rigs(context):
    return [o for o in context.scene.objects if o.type == 'ARMATURE' and o.get('rr pose rig') and not o.data.library and 'face' in o.data.collections]


class RRPOSE_OT_tablet(Base, bpy.types.Operator):
    bl_idname = 'rrpose.tablet'; bl_label = 'Face tablet'; bl_description = 'Show or hide the face tablet of this character'

    def execute(self, context):
        ao = rig_of(context); show_tablet(ao, not ao.data.collections['face'].is_visible)
        return {'FINISHED'}


class RRPOSE_OT_tablets(bpy.types.Operator):
    bl_idname = 'rrpose.tablets'; bl_label = 'Hide or show face tablets'; bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Hide or show the face tablets of all characters in the scene, with their face controls'

    @classmethod
    def poll(cls, context): return bool(tablet_rigs(context))

    def execute(self, context):
        rigs = tablet_rigs(context); on = not any(r.data.collections['face'].is_visible for r in rigs)
        for r in rigs: show_tablet(r, on)
        return {'FINISHED'}


class RRPOSE_OT_mode(Base, bpy.types.Operator):
    bl_idname = 'rrpose.mode'; bl_label = 'Start posing'; bl_description = 'Switch between moving the controls (Pose Mode) and moving whole objects (Object Mode)'

    def execute(self, context):
        ao = rig_of(context)
        if context.mode == 'POSE': bpy.ops.object.mode_set(mode='OBJECT'); return {'FINISHED'}
        if context.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
        for o in list(context.selected_objects): o.select_set(False)
        ao.hide_set(False); ao.select_set(True); context.view_layer.objects.active = ao; bpy.ops.object.mode_set(mode='POSE'); return {'FINISHED'}


class RRPOSE_OT_reset(Base, bpy.types.Operator):
    bl_idname = 'rrpose.reset'; bl_label = 'Reset'; bl_description = 'Put these controls back to where they started'
    what: bpy.props.StringProperty()

    def execute(self, context):
        ao = rig_of(context); face = set(FACE_REST)
        for p in ao.pose.bones:
            if p.name.endswith('_jnt') or p.name in ('face panel',): continue
            f = p.name in face or p.name.startswith('tweak ') or p.name == 'eye target'
            if self.what == 'selected' and not getattr(p, 'select', p.bone.select if hasattr(p.bone, 'select') else False): continue
            if (self.what == 'face' and not f) or (self.what == 'body' and f): continue
            p.matrix_basis = Matrix()
        if mirrors(ao) and self.what != 'selected': seen(ao)
        upd(); return {'FINISHED'}


class RRPOSE_PT_panel(bpy.types.Panel):
    bl_label = 'Pose rig'; bl_idname = 'RRPOSE_PT_panel'; bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = 'Rob Run'

    @classmethod
    def poll(cls, context): return rig_of(context) is not None

    def draw(self, context):
        ao = rig_of(context); col = self.layout.column()
        row = col.row(); row.scale_y = 1.4; posing = context.mode == 'POSE'
        row.operator('rrpose.mode', text='Stop posing' if posing else 'Start posing', icon='POSE_HLT', depress=posing); col.separator()
        col.label(text='Show')
        g = col.grid_flow(columns=2, align=True)
        for c in ao.data.collections:
            if c.name in ('game bones', 'mechanism'): continue
            if c.name == 'gun' and not ao.get('has gun'): continue
            if c.name == 'face': g.operator('rrpose.tablet', text='Face tablet', depress=c.is_visible)
            else: g.prop(c, 'is_visible', text=c.name.capitalize(), toggle=True)
        col.separator(); col.label(text='Face')
        g = col.grid_flow(columns=3, align=True)
        for n in FACES: g.operator('rrpose.face', text=n).name = n
        if 'mirror face' in ao: col.prop(ao, '["mirror face"]', text='Mirror face', toggle=True, icon='MOD_MIRROR')
        col.prop(ao, '["eyes follow target"]', text='Eyes follow target', slider=True)
        col.separator(); col.operator('rrpose.mirror', text='Mirror body', icon='MOD_MIRROR', depress=bool(ao.get('mirror body')))
        col.label(text='Hands')
        col.row().prop(context.window_manager, 'rrpose_side', expand=True)
        g = col.grid_flow(columns=3, align=True)
        for n in HANDS: g.operator('rrpose.hand', text=n).name = n
        col.separator(); col.label(text='Arms and legs')
        for arm, what in ((True, 'arm'), (False, 'leg')):
            row = col.row(align=True)
            for s, word in (('R', 'Right'), ('L', 'Left')):
                op = row.operator('rrpose.switch', text=f"{word} {what}: {'IK' if ao[f'{what} ik {s}'] > .5 else 'FK'}")
                op.side = s; op.arm = arm
        for s, word in (('R', 'Right'), ('L', 'Left')):
            row = col.row(align=True); row.label(text=f'{word} hand on')
            opts = [(0, 'World'), (1, 'Chest')] + ([(2, 'Gun')] if s == 'L' and ao.get('has gun') else [])
            for i, t in opts:
                op = row.operator('rrpose.space', text=t, depress=ao['hand follows ' + s] == i); op.side = s; op.to = i
        col.prop(ao, '["head follows chest"]', text='Head follows chest', slider=True)
        col.separator(); col.label(text='Reset')
        row = col.row(align=True)
        for w in ('selected', 'body', 'face', 'all'): row.operator('rrpose.reset', text=w.capitalize()).what = w


CLASSES = (RRPOSE_OT_mode, RRPOSE_OT_tablet, RRPOSE_OT_tablets, RRPOSE_OT_face, RRPOSE_OT_hand, RRPOSE_OT_switch, RRPOSE_OT_space, RRPOSE_OT_mirror, RRPOSE_OT_reset, RRPOSE_PT_panel)


def register():
    for c in CLASSES:
        old = getattr(bpy.types, c.__name__, None)
        if old is not None: bpy.utils.unregister_class(old)
        bpy.utils.register_class(c)
    handlers()
    bpy.types.WindowManager.rrpose_side = bpy.props.EnumProperty(
        items=[('R', 'Right', ''), ('B', 'Both', ''), ('L', 'Left', '')], default='B', name='Hand')


def unregister():
    handlers(False); SEEN.clear()
    for c in reversed(CLASSES):
        old = getattr(bpy.types, c.__name__, None)
        if old is not None: bpy.utils.unregister_class(old)
    if hasattr(bpy.types.WindowManager, 'rrpose_side'): del bpy.types.WindowManager.rrpose_side
