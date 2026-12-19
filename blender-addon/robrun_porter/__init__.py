bl_info = {"name": "Rob The Run", "author": "Ilm", "version": (0, 5, 1), "blender": (4, 2, 0),
           "location": "3D View > Sidebar > Rob Run",
           "category": "Import-Export", "description": "Receives Rob Run models and characters from the Rob The Run app"}

import bpy, json, os, queue, socket, threading, traceback
from . import lib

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
    except OSError as e:
        STATE['error'] = f'Port {PORT} busy: {e}'; return
    while True:
        try:
            c, _ = _srv.accept()
        except OSError:
            STATE['listening'] = False; return
        data = b''
        while chunk := c.recv(65536): data += chunk
        try: Q.put(json.loads(data))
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


def _replace_parts(old, info, tag):
    """Swap the character's meshes on an existing rig; its pose and animation stay."""
    tmp = lib.rig(info, tag)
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
    data = tmp.data
    for c in list(bpy.data.collections):
        if tag in c.name and not c.all_objects: bpy.data.collections.remove(c)
    bpy.data.objects.remove(tmp, do_unlink=True)
    if data.users == 0: bpy.data.armatures.remove(data)
    for c in list(bpy.data.collections):  # empty import collections left by build()
        if c.name.startswith(tag) and not c.all_objects: bpy.data.collections.remove(c)


def _tick():
    while not Q.empty():
        job = Q.get()
        try:
            d, tag = job['dir'], 'RR_' + job['name']
            old = bpy.data.objects.get(job.get('replace') or '')
            sky = json.load(open(os.path.join(d, 'scene.json'))).get('sky')
            if sky:
                info = {'report': lib.build_sky(sky)}; ao = None
            elif old is not None and old.type == 'ARMATURE':
                info = lib.build(d, tag + '_edit')
                _replace_parts(old, info, tag + '_edit')
                ao = old
                A = json.load(open(os.path.join(d, 'scene.json'))).get('anim')
                if A and info.get('bw'):  # the pose / clip chosen in the app replaces the old one
                    lib.animate(info, ao, A)
            else:
                info = lib.build(d, tag)
                ao = None
                if info.get('skinned'):
                    ao = lib.rig(info, tag)
                    A = json.load(open(os.path.join(d, 'scene.json'))).get('anim')
                    if A: lib.animate(info, ao, A)
            parts = _job_for(d)
            if ao is not None and parts: ao['rr_job'] = json.dumps(parts)
            STATE['last'] = job['name']; STATE['error'] = ''
            STATE['report'] = info.get('report', ''); STATE['missing'] = info.get('missing', 0)
            print('[Rob The Run] imported', tag); print(STATE['report'])
        except Exception as e:
            STATE['error'] = str(e)[:200]; traceback.print_exc()
        try: _redraw()
        except Exception: pass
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


class RRP_PT_panel(bpy.types.Panel):
    bl_label = 'Rob The Run'; bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = 'Rob Run'

    def draw(self, context):
        col = self.layout.column()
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


def register():
    bpy.utils.register_class(RRP_OT_edit)
    bpy.utils.register_class(RRP_PT_panel)
    threading.Thread(target=_listen, daemon=True).start()
    bpy.app.timers.register(_tick, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick): bpy.app.timers.unregister(_tick)
    if _srv: _srv.close()
    bpy.utils.unregister_class(RRP_PT_panel)
    bpy.utils.unregister_class(RRP_OT_edit)
