bl_info = {"name": "Rob The Run", "author": "Ilm", "version": (0, 8, 0), "blender": (4, 2, 0),
           "location": "3D View > Sidebar > Rob Run",
           "category": "Import-Export", "description": "Receives Rob Run models and characters from the Rob The Run app"}

import bpy, json, os, queue, socket, threading, traceback
import bpy.utils.previews
from . import lib, pose_rig, pose_rig_ui

PORT = 38630
APP_PORT = 38631  # the app listens here for 'edit this character'
Q = queue.Queue()
STATE = {'listening': False, 'last': '', 'error': ''}
_srv = None


def _listen():
    global _srv
    try:
        # exclusive: on Windows SO_REUSEADDR let a stale listener keep the port and swallow imports
        _srv = socket.socket(); _srv.setsockopt(socket.SOL_SOCKET, getattr(socket, 'SO_EXCLUSIVEADDRUSE', socket.SO_REUSEADDR), 1)
        _srv.bind(('127.0.0.1', PORT)); _srv.listen(4); STATE['listening'] = True
        _srv.settimeout(None)  # another add-on may set a global timeout: after a second of quiet that ended this listener
    except OSError as e:
        STATE['error'] = f'Port {PORT} busy: {e}'; return
    while True:
        try:
            c, _ = _srv.accept(); c.settimeout(30)
        except OSError:
            STATE['listening'] = False; return
        try:
            data = b''
            while chunk := c.recv(65536): data += chunk
            Q.put(json.loads(data))
        except Exception: pass
        c.close()


def _redraw():
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D': a.tag_redraw()


def _job_for(d):
    """The app writes <export folder>.job.json next to each character export: the parts it was built from."""
    try:
        job = json.load(open(d.rstrip('/\\') + '.job.json', encoding='utf-8'))
        job.pop('out', None); job.pop('preview_textures', None)
        return job
    except (OSError, ValueError):
        return None


def _copy_missing_bones(src, dst):
    """Add bones that exist on src but not on dst (same rest frame), keeping their parent, so parts and guns
    parented to them land where they should instead of at the rig origin."""
    missing = [b.name for b in src.data.bones if b.name not in dst.data.bones]
    if not missing: return []
    rest = {n: (src.data.bones[n].head_local.copy(), src.data.bones[n].tail_local.copy(),
                src.data.bones[n].matrix_local.copy(), src.data.bones[n].parent.name if src.data.bones[n].parent else None)
            for n in missing}
    from mathutils import Matrix
    S = Matrix.Identity(4)  # same character rest pose: armature spaces match, wherever the rigs stand
    act = bpy.context.view_layer.objects.active; mode = dst.mode
    sel = [o for o in bpy.context.selected_objects]
    for o in sel: o.select_set(False)
    dst.select_set(True); bpy.context.view_layer.objects.active = dst
    bpy.ops.object.mode_set(mode='EDIT')
    eb = dst.data.edit_bones
    for n in missing:  # parents first: src.data.bones is in hierarchy order
        h, t, m, p = rest[n]
        b = eb.new(n); b.head = S @ h; b.tail = S @ t
        b.matrix = S @ m
        # parent to the nearest src ancestor whose rest matches dst: an old rig can hold a dummy Weapone1_jnt at the
        # origin (FACT 12-20), and hanging WeaponSubJoint off it threw the gun a metre away from the hand
        while p and not (p in eb and p in src.data.bones and p in dst.data.bones and
                         (dst.data.bones[p].head_local - src.data.bones[p].head_local).length < 0.005):
            p = src.data.bones[p].parent.name if p in src.data.bones and src.data.bones[p].parent else None
        if p: b.parent = eb[p]
        b.use_deform = src.data.bones[n].use_deform
    bpy.ops.object.mode_set(mode='OBJECT')
    if mode != 'OBJECT':
        try: bpy.ops.object.mode_set(mode=mode)
        except RuntimeError: pass
    dst.select_set(False)
    for o in sel: o.select_set(True)
    bpy.context.view_layer.objects.active = act
    return missing


def _keep_colour(old, new, was, before, parts):
    """Skin colour set in Blender stays, unless another one was picked in the app."""
    if was is None: return
    lib.set_skin_colour(new, was[0] if before.get('skin') == (parts or {}).get('skin') else None, was[1], now=True)


def _replace_parts(old, info, tag, parts=None):
    """Swap the character's meshes on an existing rig; its pose and animation stay."""
    tmp = lib.rig(info, tag)
    _copy_missing_bones(tmp, old)  # FACT 12-20: a gun added in the app hangs on WeaponSubJoint, which the old rig lacked
    look, skin, colour, paint = lib.eye_look(old), lib.skin_look(old), lib.skin_colour(old), lib.face_paint(old)
    for ob in list(old.children):
        if ob.type == 'MESH': bpy.data.objects.remove(ob, do_unlink=True)
    cols = old.users_collection
    for ob in list(tmp.children):
        pin, basis = ob.matrix_parent_inverse.copy(), ob.matrix_basis.copy()
        ptype, pbone = ob.parent_type, ob.parent_bone
        ob.parent = old; ob.parent_type = ptype
        if ptype == 'BONE': ob.parent_bone = pbone
        ob.matrix_parent_inverse = pin; ob.matrix_basis = basis
        for m in ob.modifiers:
            if m.type == 'ARMATURE': m.object = old
        base = ob.name.rsplit('.', 1)[0] if ob.name[-4:-3] == '.' and ob.name[-3:].isdigit() else ob.name
        if base != ob.name and base not in bpy.data.objects: ob.name = base  # old parts are gone: drop .001
        for c in list(ob.users_collection): c.objects.unlink(ob)
        for c in cols: c.objects.link(ob)
    if look: lib.set_eyes(old, *look)  # a chosen eye colour stays
    if skin: lib.set_skin(old, *skin)
    _keep_colour(old, old, colour, json.loads(old.get('rr_job') or '{}'), parts)
    if paint is not None: lib.set_skin_colour(old, paint=paint)
    data = tmp.data
    for c in list(bpy.data.collections):
        if tag in c.name and not c.all_objects: bpy.data.collections.remove(c)
    bpy.data.objects.remove(tmp, do_unlink=True)
    if data.users == 0: bpy.data.armatures.remove(data)
    for c in list(bpy.data.collections):  # empty import collections left by build()
        if c.name.startswith(tag) and not c.all_objects: bpy.data.collections.remove(c)


def _clip(d):
    return json.load(open(os.path.join(d, 'scene.json'))).get('anim')


def _object_mode():
    """The user may be posing or editing something when the app sends a character."""
    if bpy.context.mode != 'OBJECT' and bpy.context.view_layer.objects.active is not None: bpy.ops.object.mode_set(mode='OBJECT')


def _want_rig():
    a = bpy.context.preferences.addons.get(__package__); return a is None or a.preferences.pose_rig


def _take(info, ao, A):
    """Put a pose or clip from the game on the rig: on the controls if it has them."""
    if not ao.get('rr pose rig'): lib.animate(info, ao, A); return
    lib.clip_range(A); P = list(lib.clip_poses(info, A))
    if len(P) > 1: pose_rig_ui.take_clip(ao, A['name'], P)
    else:
        if ao.animation_data and ao.animation_data.action: ao.animation_data.action = None
        pose_rig_ui.match(ao, P[0])


def _swap_rigged(old, info, tag, parts):
    """New outfit for a character with a posing rig. Heads and genders have different bones, so the rig is made anew and
    takes over everything from the old one: pose, animation, settings, place in the scene and objects attached to it."""
    from mathutils import Matrix
    before = json.loads(old.get('rr_job') or '{}')
    new = lib.rig(info, tag); pose_rig.build(new)
    pose = {p.name: (p.matrix_basis.copy(), p.rotation_mode) for p in old.pose.bones}
    game = {b.name for b in old.data.bones if not any(c.name.startswith('follow') for c in old.pose.bones[b.name].constraints)}
    for n, (M, mode) in pose.items():
        if n in new.pose.bones and n in game: p = new.pose.bones[n]; p.rotation_mode = mode; p.matrix_basis = M
    for k in new.keys():
        if k in old.keys() and k not in ('rr pose rig', 'has gun', 'rr_job'): new[k] = old[k]
    if not new['has gun'] and new['hand follows L'] == 2: new['hand follows L'] = 1
    for c in new.data.collections:
        o = old.data.collections.get(c.name)
        if o and c.name != 'gun': c.is_visible = o.is_visible
    hide = not new.data.collections['face'].is_visible
    for o in new.children:
        if o.name.startswith('tablet'): o.hide_viewport = hide
    look, skin = lib.eye_look(old), lib.skin_look(old)
    if look: lib.set_eyes(new, *look)
    if skin: lib.set_skin(new, *skin)
    _keep_colour(old, new, lib.skin_colour(old), before, parts)
    if (paint := lib.face_paint(old)) is not None: lib.set_skin_colour(new, paint=paint)
    ad = old.animation_data
    if ad and ad.action:
        new.animation_data_create(); act, slot = ad.action, getattr(ad, 'action_slot', None); new.animation_data.action = act
        if slot is not None: new.animation_data.action_slot = slot
    marked = any(o.get('rr part') for o in old.children)
    hidden = {o.name.rsplit('.', 1)[0] if o.name[-4:-3] == '.' else o.name for o in old.children if o.hide_render and not o.get('rr tablet') and (o.get('rr part') or not marked)}
    for o in list(old.children):
        if o.get('rr part') or o.get('rr tablet') or (o.type == 'MESH' and not marked): bpy.data.objects.remove(o, do_unlink=True)
    new.parent, new.parent_type, new.parent_bone = old.parent, old.parent_type, old.parent_bone
    new.matrix_parent_inverse = old.matrix_parent_inverse; new.rotation_mode = old.rotation_mode; new.matrix_basis = old.matrix_basis
    for a in ('show_in_front', 'hide_render'): setattr(new, a, getattr(old, a))
    cols, mine, name, data = list(old.users_collection), [new, *new.children], old.name, old.data
    for o in mine:
        for c in list(o.users_collection): c.objects.unlink(o)
        for c in cols: c.objects.link(o)
        base = o.name.rsplit('.', 1)[0] if o.name[-4:-3] == '.' and o.name[-3:].isdigit() else o.name
        if base != o.name and base not in bpy.data.objects: o.name = base
        if base in hidden: o.hide_render = True; o.hide_set(True)
    for c in cols: c.objects.unlink(old)
    old.user_remap(new)  # things parented to or following the character now do so with the new rig
    if old.animation_data: old.animation_data_clear()
    bpy.data.objects.remove(old, do_unlink=True)
    if data.users == 0: bpy.data.armatures.remove(data)
    new.name = name; new.data.name = name
    for c in list(bpy.data.collections):
        if c.name.startswith(tag) and not c.all_objects: bpy.data.collections.remove(c)
    bpy.context.view_layer.objects.active = new; new.select_set(True)
    new.update_tag(); bpy.context.view_layer.update()
    # the app sends its own pose along every time: use it only when another one was picked there, not over the user's work
    return new, any(before.get(k) != (parts or {}).get(k) for k in {*before, *(parts or {})} if k.startswith(('anim', 'frame', 'time')))


def _tick():
    while not Q.empty():
        job = Q.get()
        try:
            _object_mode()
            d, tag = job['dir'], 'RR_' + job['name']
            old = bpy.data.objects.get(job.get('replace') or '')
            sky = json.load(open(os.path.join(d, 'scene.json'))).get('sky')
            if sky:
                info = {'report': lib.build_sky(sky)}; ao = None
            elif old is not None and old.get('rr pose rig'):
                info = lib.build(d, tag + '_edit'); A = _clip(d)
                ao, other = _swap_rigged(old, info, tag + '_edit', _job_for(d))
                if A and other: _take(info, ao, A)
            elif old is not None and old.type == 'ARMATURE':
                info = lib.build(d, tag + '_edit')
                _replace_parts(old, info, tag + '_edit', _job_for(d))
                ao = old
                A = json.load(open(os.path.join(d, 'scene.json'))).get('anim')
                if A and info.get('bw'):  # the pose / clip chosen in the app replaces the old one
                    lib.animate(info, ao, A)
            else:
                info = lib.build(d, tag)
                ao = None
                if info.get('skinned'):
                    ao = lib.rig(info, tag)
                    A = _clip(d)
                    if _want_rig():
                        try: pose_rig.build(ao)
                        except Exception: traceback.print_exc(); STATE['rig'] = 'The posing rig could not be made for this one: plain bones instead'
                    if A: _take(info, ao, A)
            parts = _job_for(d)
            if ao is not None and parts: ao['rr_job'] = json.dumps(parts)
            STATE['last'] = job['name']; STATE['error'] = ''
            STATE['report'] = info.get('report', ''); STATE['missing'] = info.get('missing', 0)
            print('[Rob The Run] imported', tag); print(STATE['report'])
        except Exception as e:
            STATE['error'] = str(e)[:200]; traceback.print_exc()
        try: _redraw()
        except Exception: pass
    try: pose_rig_ui.tablets_watch()
    except Exception: traceback.print_exc()
    return 0.25


def _character(context):
    ob = context.active_object
    while ob is not None and ob.type != 'ARMATURE': ob = ob.parent
    return ob if ob is not None and ob.get('rr_job') else None


class RRP_OT_edit(bpy.types.Operator):
    bl_idname = 'robrun.edit_character'; bl_label = 'Edit in Rob The Run'
    bl_description = 'Open this character in the app. Update in Blender there swaps the outfit on this rig'

    @classmethod
    def poll(cls, context): return _character(context) is not None

    def execute(self, context):
        rig = _character(context)
        msg = json.dumps({'edit': json.loads(rig['rr_job']), 'rig': rig.name}).encode()
        try:
            with socket.create_connection(('127.0.0.1', APP_PORT), timeout=2) as c: c.sendall(msg)
        except OSError:
            self.report({'ERROR'}, 'Rob The Run is not open. Start the app, then try again.')
            return {'CANCELLED'}
        self.report({'INFO'}, f'Opened {rig.name} in Rob The Run')
        return {'FINISHED'}


EYES = {'Brown': (.13, .055, .02), 'Hazel': (.17, .10, .03), 'Green': (.07, .15, .05), 'Blue': (.07, .17, .32), 'Grey': (.17, .20, .22), 'Dark': (.050, .024, .011)}


def _rig(context):
    ob = context.active_object
    while ob is not None and ob.type != 'ARMATURE': ob = ob.parent
    return ob


class RRP_OT_eyes(bpy.types.Operator):
    bl_idname = 'robrun.eye_colour'; bl_label = 'Eye colour'; bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Set the eye colour. Game brings back the colour from the game'
    name: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context): return _rig(context) is not None

    def execute(self, context):
        lib.set_eyes(_rig(context), EYES.get(self.name), own=self.name == 'Game')
        return {'FINISHED'}


def _eye_prop(node, size=0):
    """A material setting that also repaints the eye in solid view."""
    def get(m):
        v = m.node_tree.nodes[node].outputs[0].default_value
        return tuple(v[:3]) if size else v
    def put(m, v):
        m.node_tree.nodes[node].outputs[0].default_value = (*v, 1) if size else v
        lib.paint_eyes(m)
    return dict(get=get, set=put)


def _skin_prop(i):
    """A slider on the rig that sets head and body together."""
    def get(ao): return (lib.skin_look(ao) or (1.0, 1.0))[i]
    def put(ao, v): lib.set_skin(ao, **{('detail', 'shine')[i]: v})
    return dict(get=get, set=put)


# key in the app: what the skin is multiplied with (sRGB), the colour on the button. FACT: the game's two sets of six
SKINS = {'': ((1, 1, 1), (.96, .82, .70)),
         'standard1': ((.9333, .8980, .8275), (.9608, .8588, .7608)), 'standard2': ((.9137, .8824, .8039), (.9137, .7725, .6392)),
         'standard3': ((.8902, .8471, .7647), (.8078, .6431, .5059)), 'standard4': ((.8500, .8181, .7225), (.7098, .5255, .3961)),
         'standard5': ((.8392, .7765, .6784), (.6226, .4566, .3544)), 'standard6': ((.7500, .7098, .6375), (.5710, .4194, .3266)),
         'afro1': ((.5804, .5373, .4510), (.5723, .4332, .3366)), 'afro2': ((.5686, .5490, .5176), (.5176, .4353, .3333)),
         'afro3': ((.5176, .4706, .3882), (.4969, .3876, .3172)), 'afro4': ((.5451, .5020, .4235), (.4118, .3586, .3020)),
         'afro5': ((.4745, .4196, .3333), (.3608, .3137, .2471)), 'afro6': ((.4039, .4157, .4196), (.3373, .3261, .3137))}
_icons = None


def _skin_icon(key):
    global _icons
    if _icons is None:
        _icons = bpy.utils.previews.new()
    name = 'skin ' + key
    if name not in _icons:
        p = _icons.new(name); p.icon_size = (32, 32); p.icon_pixels_float = [*SKINS[key][1], 1.0] * 1024
    return _icons[name].icon_id


class RRP_OT_skin(bpy.types.Operator):
    bl_idname = 'robrun.skin_colour'; bl_label = 'Skin colour'; bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Set the skin colour of head and body'
    name: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context): return _rig(context) is not None

    @classmethod
    def description(cls, context, p): return f'Skin {list(SKINS).index(p.name)} from the game' if p.name else 'Skin as painted in the textures'

    def execute(self, context):
        ao = _rig(context)
        if self.name not in SKINS: return {'CANCELLED'}
        lib.set_skin_colour(ao, lib.srgb_lin(SKINS[self.name][0]))
        if ao.get('rr_job'): ao['rr_job'] = json.dumps({**json.loads(ao['rr_job']), 'skin': self.name or None})  # the app shows it too
        return {'FINISHED'}


def _colour_prop(i):
    def get(ao): return (lib.skin_colour(ao) or ((1.0, 1.0, 1.0), 1.0))[i] or (0.0 if i else (1.0, 1.0, 1.0))
    def put(ao, v): lib.set_skin_colour(ao, **{('colour', 'tattoo')[i]: v})
    return dict(get=get, set=put)


class RRP_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    pose_rig: bpy.props.BoolProperty(name='Posing rig on new characters', description='Give characters from the app a posing rig with a face tablet. Off: only the bones from the game', default=True)

    def draw(self, context): self.layout.prop(self, 'pose_rig')


class RRP_OT_add_rig(bpy.types.Operator):
    bl_idname = 'robrun.add_rig'; bl_label = 'Add posing rig'; bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Give this character the posing rig with the face tablet. Its pose or animation moves over to the new controls'

    @classmethod
    def poll(cls, context):
        r = _rig(context); return r is not None and not r.get('rr pose rig') and 'M_head_1_jnt' in r.data.bones and 'M_spine_1_jnt' in r.data.bones

    def execute(self, context):
        ao = _rig(context); sc = context.scene; now = sc.frame_current; _object_mode()
        act = ao.animation_data.action if ao.animation_data else None; first = int(act.frame_range[0]) if act else now
        last = int(act.frame_range[1]) if act else now
        if last - first < 1: act = None
        poses = []
        for f in (range(first, last + 1) if act else (now,)):
            if act: sc.frame_set(f)
            context.view_layer.update(); poses.append(pose_rig_ui.pose_of(ao))
        if ao.animation_data: ao.animation_data.action = None
        pose_rig.build(ao)
        if act: pose_rig_ui.take_clip(ao, act.name + ' controls', poses, first); sc.frame_set(now)
        else: pose_rig_ui.match(ao, poses[0])
        return {'FINISHED'}


class RRP_PT_panel(bpy.types.Panel):
    bl_label = 'Rob The Run'; bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = 'Rob Run'

    def draw(self, context):
        col = self.layout.column()
        rigs = pose_rig_ui.tablet_rigs(context)
        if rigs:
            shown = any(r.data.collections['face'].is_visible for r in rigs)
            row = col.row(); row.scale_y = 1.4
            row.operator('rrpose.tablets', text='Hide face tablets' if shown else 'Show face tablets', icon='HIDE_OFF' if shown else 'HIDE_ON'); col.separator()
        col.label(text='Listening for the app' if STATE['listening'] else 'Not listening',
                  icon='CHECKMARK' if STATE['listening'] else 'ERROR')
        if STATE['last']: col.label(text='Last import: ' + STATE['last'])
        if STATE['error']: col.label(text=STATE['error'], icon='ERROR')
        if STATE.get('report'):
            box = col.box()
            box.label(text='Something is missing from the last import' if STATE.get('missing') else 'Last import: nothing missing',
                      icon='ERROR' if STATE.get('missing') else 'CHECKMARK')
            for line in STATE['report'].split('\n')[:12]: box.label(text=line[:90])
        col.separator()
        row = col.row(); row.scale_y = 1.4; row.operator('robrun.edit_character', icon='GREASEPENCIL')
        if _character(context) is None:
            col.label(text='Select a character sent from the app to edit it.')
        if RRP_OT_add_rig.poll(context): col.operator('robrun.add_rig', icon='ARMATURE_DATA')
        a = context.preferences.addons.get(__package__)
        if a: col.prop(a.preferences, 'pose_rig')
        if STATE.get('rig'): col.label(text=STATE['rig'], icon='ERROR')
        rig = _rig(context); eyes = lib.eye_materials(rig) if rig else []
        if eyes:
            col.separator(); col.label(text='Eyes')
            g = col.grid_flow(columns=4, align=True)
            for n in ('Game', *EYES): g.operator('robrun.eye_colour', text=n).name = n
            col.prop(eyes[0], 'rr_eye_iris', text='Colour'); col.prop(eyes[0], 'rr_eye_pupil', text='Pupil size', slider=True); col.prop(eyes[0], 'rr_eye_glint', text='Catchlight', slider=True)
        if rig and lib.skin_look(rig):
            col.separator(); col.label(text='Skin')
            colour = lib.skin_colour(rig)
            if colour:
                g = col.grid_flow(columns=7, align=True, even_columns=True)
                for n in SKINS: g.operator('robrun.skin_colour', text='', icon_value=_skin_icon(n)).name = n
                col.prop(rig, 'rr_skin_colour', text='Tint')
                if colour[1] is not None: col.prop(rig, 'rr_tattoo', text='Tattoos', slider=True)
                if lib.face_paint(rig) is not None: col.prop(rig, 'rr_face_paint', text='Marks and makeup', slider=True)
            col.prop(rig, 'rr_skin_detail', text='Pores', slider=True); col.prop(rig, 'rr_skin_shine', text='Shine', slider=True)


def register():
    M = bpy.types.Material
    M.rr_eye_iris = bpy.props.FloatVectorProperty(name='Eye colour', subtype='COLOR', size=3, min=0, max=1, **_eye_prop('RR iris', 3))
    M.rr_eye_pupil = bpy.props.FloatProperty(name='Pupil size', min=.2, max=.8, **_eye_prop('RR pupil'))
    M.rr_eye_glint = bpy.props.FloatProperty(name='Catchlight', description='Light spot in the eye that is always there, also without a lamp', min=0, max=3, soft_max=1.5, **_eye_prop('RR catchlight'))
    bpy.types.Object.rr_skin_detail = bpy.props.FloatProperty(name='Pores', description='Strength of pores and fine lines. 0 = smooth skin', min=0, max=3, soft_max=2, **_skin_prop(0))
    bpy.types.Object.rr_skin_shine = bpy.props.FloatProperty(name='Shine', description='Oily shine on the skin', min=0, max=4, soft_max=3, **_skin_prop(1))
    bpy.types.Object.rr_skin_colour = bpy.props.FloatVectorProperty(name='Skin tint', description='The skin is multiplied with this colour. White = as painted', subtype='COLOR', size=3, min=0, max=1, **_colour_prop(0))
    bpy.types.Object.rr_tattoo = bpy.props.FloatProperty(name='Tattoos', description='How strong the tattoos show. Pick which ones in the app', min=0, max=1, **_colour_prop(1))
    bpy.types.Object.rr_face_paint = bpy.props.FloatProperty(name='Marks and makeup', description='How strong scars and makeup show. Pick which ones in the app', min=0, max=1,
                                                             get=lambda ao: lib.face_paint(ao) or 0.0, set=lambda ao, v: lib.set_skin_colour(ao, paint=v))
    bpy.utils.register_class(RRP_Preferences)
    bpy.utils.register_class(RRP_OT_skin)
    bpy.utils.register_class(RRP_OT_eyes)
    bpy.utils.register_class(RRP_OT_add_rig)
    bpy.utils.register_class(RRP_OT_edit)
    bpy.utils.register_class(RRP_PT_panel)
    pose_rig_ui.register()
    threading.Thread(target=_listen, daemon=True).start()
    bpy.app.timers.register(_tick, persistent=True)


def unregister():
    for t in (_tick, lib._repaint):
        if bpy.app.timers.is_registered(t): bpy.app.timers.unregister(t)
    if _srv: _srv.close()
    pose_rig_ui.unregister()
    bpy.utils.unregister_class(RRP_PT_panel)
    bpy.utils.unregister_class(RRP_OT_add_rig)
    bpy.utils.unregister_class(RRP_Preferences)
    bpy.utils.unregister_class(RRP_OT_edit)
    bpy.utils.unregister_class(RRP_OT_eyes)
    bpy.utils.unregister_class(RRP_OT_skin)
    global _icons
    if _icons is not None:
        bpy.utils.previews.remove(_icons); _icons = None
    for n in ('rr_eye_iris', 'rr_eye_pupil', 'rr_eye_glint'): delattr(bpy.types.Material, n)
    for n in ('rr_skin_detail', 'rr_skin_shine', 'rr_skin_colour', 'rr_tattoo', 'rr_face_paint'): delattr(bpy.types.Object, n)
