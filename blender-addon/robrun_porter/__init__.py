bl_info = {"name": "Rob Run Porter", "author": "Ilm", "version": (0, 2, 0), "blender": (4, 2, 0),
           "location": "3D View > Sidebar > Rob Run",
           "category": "Import-Export", "description": "Receives Rob Run models and characters from the Rob Run Porter app"}

import bpy, json, os, queue, socket, threading, traceback
from . import lib

PORT = 38630
Q = queue.Queue()
STATE = {'listening': False, 'last': '', 'error': ''}
_srv = None


def _listen():
    global _srv
    try:
        _srv = socket.socket(); _srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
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


def _tick():
    while not Q.empty():
        job = Q.get()
        try:
            d, tag = job['dir'], 'RR_' + job['name']
            info = lib.build(d, tag)
            if info.get('skinned'):
                ao = lib.rig(info, tag)
                A = json.load(open(os.path.join(d, 'scene.json'))).get('anim')
                if A: lib.animate(info, ao, A)
            STATE['last'] = job['name']; STATE['error'] = ''
            print('[Rob Run Porter] imported', tag)
        except Exception as e:
            STATE['error'] = str(e)[:200]; traceback.print_exc()
        try: _redraw()
        except Exception: pass
    return 0.25


class RRP_PT_panel(bpy.types.Panel):
    bl_label = 'Rob Run Porter'; bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = 'Rob Run'

    def draw(self, context):
        col = self.layout.column()
        col.label(text='Listening for the app' if STATE['listening'] else 'Not listening',
                  icon='CHECKMARK' if STATE['listening'] else 'ERROR')
        if STATE['last']: col.label(text='Last import: ' + STATE['last'])
        if STATE['error']: col.label(text=STATE['error'], icon='ERROR')
        col.separator(); col.label(text='Open the app: Start Rob Run Porter.bat')


def register():
    bpy.utils.register_class(RRP_PT_panel)
    threading.Thread(target=_listen, daemon=True).start()
    bpy.app.timers.register(_tick, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick): bpy.app.timers.unregister(_tick)
    if _srv: _srv.close()
    bpy.utils.unregister_class(RRP_PT_panel)
