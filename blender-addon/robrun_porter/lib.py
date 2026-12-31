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
    if not os.path.exists(p): return None
    im = bpy.data.images.load(p, check_existing=True)
    im.alpha_mode = 'CHANNEL_PACKED'  # alpha is often a mask of its own: as real transparency it turned the colour black where it is 0
    return im

def srgb_lin(c):
    return [(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for x in c[:3]] + [1.0]

def _tidy(nt):
    """Node columns by distance from the output, so nothing lies on top of each other."""
    out = next((n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL'), None); order, seen = [], set()
    def visit(n):
        if n in seen: return
        seen.add(n)
        for s in n.inputs:
            for l in s.links: visit(l.from_node)
        order.append(n)
    if out: visit(out)
    depth = {out: 0}
    for n in reversed(order):
        for s in n.inputs:
            for l in s.links: depth[l.from_node] = max(depth.get(l.from_node, 0), depth[n] + 1)
    col = {}
    for n in nt.nodes:
        k = depth.get(n, 0); y = col.get(k, 400); n.location = (400 - 260 * k, y)
        col[k] = y - {'TEX_IMAGE': 320, 'BSDF_PRINCIPLED': 700, 'MIX': 240, 'NORMAL_MAP': 200}.get(n.type, 190)

def _uv(nt, name, st=(1, 1, 0, 0)):
    """UV layout by name, scaled and moved like the game's xy * scale + offset."""
    u = nt.nodes.new('ShaderNodeUVMap'); u.uv_map = name
    if tuple(st) == (1, 1, 0, 0): return u.outputs[0]
    m = nt.nodes.new('ShaderNodeVectorMath'); m.operation = 'MULTIPLY_ADD'; nt.links.new(u.outputs[0], m.inputs[0])
    m.inputs[1].default_value = (st[0], st[1], 1); m.inputs[2].default_value = (st[2], st[3], 0); return m.outputs[0]

def _picture(nt, d, f, uv, data=False, sharp=False):
    im = load_img(d, f) if f else None
    if not im: return None
    if data and not im.get('rr_how', 'L').startswith('S'): im.colorspace_settings.name = 'Non-Color'
    n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; nt.links.new(uv, n.inputs[0])
    if sharp: n.interpolation = 'Closest'
    return n

def _zones(nt):
    vc = nt.nodes.new('ShaderNodeAttribute'); vc.attribute_name = 'VC'; vc.label = 'Paint zones'
    sp = nt.nodes.new('ShaderNodeSeparateColor'); nt.links.new(vc.outputs['Color'], sp.inputs['Color'])
    return sp.outputs[0], sp.outputs[1], sp.outputs[2], vc.outputs['Alpha']

def car_paint(d, md, m):
    """FACT: written after the game's own shader (Kefir_Vehicle_Paint). Vertex colours say what each spot is:
    R .8 body paint, R 0 second colour, G .8 mouldings, G 0 cabin, B .8 chrome trim, B 0 rims, all 1 = the texture itself
    (tyres, plastics, engine, grille); vertex alpha is baked shading. The print goes on body paint only, where its alpha allows.
    Left out: dust, wetness, metal flakes and lit lamps, which the game drives while playing."""
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'); K = nt.links.new
    M, V, scale, mix, step = _node_kit(nt)
    col, t, num = md['col'], md['tex'], md.get('num', {})
    f = lambda k, v: num.get(k, v)
    rgb = lambda k, v=(1, 1, 1): srgb_lin(col.get(k) or v)
    grey = lambda v: _grey(nt, v)
    R, G, B, shade = _zones(nt)
    near = lambda x, v: M('MAXIMUM', M('SUBTRACT', 1.0, M('ABSOLUTE', M('MULTIPLY', M('SUBTRACT', x, v), 255.0))), 0.0)
    trim, chrome, cabin, rim = near(G, 0.8), near(B, 0.8), near(G, 0.0), near(B, 0.0)
    hull = M('MULTIPLY', M('SUBTRACT', 1.0, R), 5.0, clamp=True)
    if f('_MoldingsFromHull', 0): hull = M('ADD', hull, trim, clamp=True)
    second = M('MULTIPLY_ADD', R, -1.25, 1.0, clamp=True)
    other = M('SUBTRACT', 1.0, hull); plain = M('SUBTRACT', M('SUBTRACT', other, cabin), rim, clamp=True)
    uv0 = _uv(nt, 'UV0')
    paint = mix(second, rgb('_MainColor'), rgb('_SubColor', col.get('_MainColor')))
    c = mix(hull, (0, 0, 0, 1), paint); cover = None
    pt = _picture(nt, d, t.get('_PrintMap'), _uv(nt, 'UV3', [*(col.get('_PrintOffset') or (0, 0, 1, 1))[2:], *(col.get('_PrintOffset') or (0, 0, 1, 1))[:2]])) if f('_UsingPrint', 1) else None
    if pt:
        area = 1.0 if f('_ApplyPrintWithoutMask', 0) else M('SUBTRACT', hull, second, clamp=True) if f('_ApplyPrintOnSubcolor', 0) else hull
        cover = M('MULTIPLY', area, pt.outputs['Alpha']); c = mix(cover, c, pt.outputs['Color'])
    if f('_UseFresnel', 1) and any(f(k, 0) for k in ('_FresnelAdd', '_FresnelMultiply', '_FresnelReplace')):  # sheen towards the edges
        fc = rgb('_FresnelColor'); lw = nt.nodes.new('ShaderNodeLayerWeight'); lw.inputs[0].default_value = 0.5
        edge = M('MULTIPLY', M('POWER', lw.outputs['Facing'], f('_FresnelPower', 1)), hull); goal = None
        for key, val in (('_FresnelAdd', lambda: mix(1.0, c, fc, 'ADD')), ('_FresnelReplace', lambda: fc), ('_FresnelMultiply', lambda: mix(1.0, c, fc, 'MULTIPLY'))):
            if f(key, 0): goal = val() if goal is None else mix(1.0, goal, val(), 'ADD')
        c = mix(edge, c, goal)
    bt = _picture(nt, d, t.get('_BaseMap'), uv0); base = bt.outputs['Color'] if bt else (1, 1, 1, 1)
    look = mix(1.0, base, grey(plain), 'MULTIPLY')
    if bt: look = mix(bt.outputs['Alpha'], scale(base, f('_LightsTint', 1)), look)  # alpha marks the lamps, which have their own tint
    if cover is not None: look = mix(cover, look, (0, 0, 0, 1))
    c = mix(1.0, c, look, 'ADD')
    c = mix(rim, c, rgb('_DiskColor', (.717, .717, .717)))
    tile = f('_InteriorTile', 1); it = _picture(nt, d, t.get('_Interior_Map') or t.get('_InteriorMap'), _uv(nt, 'UV1', (tile, tile, 0, 0)))
    inside = base if f('_InteriorMode', 0) else it.outputs['Color'] if it else (1, 1, 1, 1)
    c = mix(cabin, c, mix(1.0, inside, rgb('_InteriorColor'), 'MULTIPLY'))
    c = mix(chrome, c, mix(1.0, c, rgb('_AntichromeColor'), 'MULTIPLY'))
    mk = _picture(nt, d, t.get('_MaskMap'), uv0, data=True); ao = shade
    if mk:
        ms = nt.nodes.new('ShaderNodeSeparateColor'); K(mk.outputs['Color'], ms.inputs[0]); ao = M('MULTIPLY', shade, ms.outputs[1])
    def part(ch, hull_v, rim_v, chrome_f, cabin_f):  # metal and smoothness: the mask map, but paint and rims have their own value
        x = M('MULTIPLY', ms.outputs[ch], M('SUBTRACT', other, rim, clamp=True)) if mk else 0.0
        x = M('ADD', M('MULTIPLY', rim, rim_v), M('MULTIPLY_ADD', hull, hull_v, x), clamp=True)
        x = M('MULTIPLY', x, M('MULTIPLY_ADD', chrome, chrome_f - 1, 1.0))
        return M('MULTIPLY', x, M('MULTIPLY_ADD', cabin, cabin_f - 1, 1.0))
    metal = part(0, f('_HullMetalic', .4), f('_DiskMetalic', .5), f('_AntichromeMetalic', 1), f('_InteriorMetalic', 1))
    smooth = part(2, f('_HullSmoothness', .6), f('_DiskSmoothness', .5), f('_AntichromeSmoothness', 1), f('_InteriorSmoothness', 1))
    nz = _picture(nt, d, t.get('_NoisesMap'), _uv(nt, 'UV1', col.get('_ScuffsTilingOffset') or (10, 10, 0, 0)), data=True)
    if nz and f('_ScuffsBlend', 0) > 0:  # fine scratches dull the paint
        ns = nt.nodes.new('ShaderNodeSeparateColor'); K(nz.outputs['Color'], ns.inputs[0])
        worn = step(M('ADD', ns.outputs[1], f('_ScuffsIntensity', 1), clamp=True), f('_ScuffValueMin', 0), f('_ScuffValueMax', 1))
        worn = M('MULTIPLY', worn, M('MAXIMUM', hull, f('_ScuffsBesidesHull', 0)))
        smooth = M('MULTIPLY_ADD', worn, -f('_ScuffsBlend', 0), smooth, clamp=True)
        if (a := (col.get('_ScurffColor') or (0, 0, 0, 0))[3]) > 0: c = mix(M('MULTIPLY', worn, a), c, rgb('_ScurffColor'))
    K(mix(1.0, c, grey(ao), 'MULTIPLY'), bsdf.inputs['Base Color'])  # Blender has no slot for baked shading
    K(metal, bsdf.inputs['Metallic']); K(M('SUBTRACT', 1.0, smooth, clamp=True), bsdf.inputs['Roughness'])
    if f('_HullClearCoat', 0) > 0:
        K(M('MULTIPLY', hull, f('_HullClearCoat', 0)), bsdf.inputs['Coat Weight']); bsdf.inputs['Coat Roughness'].default_value = 1 - f('_HullCoatSmoothness', 1)
    if t.get('_BumpMap'): _bumps(d, md, nt, bsdf, t['_BumpMap'])
    cut = _picture(nt, d, t.get('_BaseMap'), uv0, sharp=True)
    if cut: K(M('GREATER_THAN', M('ABSOLUTE', M('SUBTRACT', cut.outputs['Alpha'], 0.2)), max(f('_AlphaClipAccuracyError', 0), 0.001)), bsdf.inputs['Alpha'])  # alpha .2 = a hole
    m.diffuse_color = (*rgb('_MainColor')[:3], 1); _tidy(nt)
    return m

def _grey(nt, v):
    n = nt.nodes.new('ShaderNodeCombineColor')
    for s in n.inputs: nt.links.new(v, s)
    return n.outputs[0]

def car_glass(md, m):
    """FACT: Kefir_Vehicle_Glass. Vertex colours: B 0 rear windows, B .8 front windows, G .8 front lamps, G 0 rear lamps, R 0 frames."""
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'); K = nt.links.new
    M, V, scale, mix, step = _node_kit(nt); col, num = md['col'], md.get('num', {}); R, G, B, _ = _zones(nt)
    c, a = (0, 0, 0, 1), 0.0
    for x, key, low in ((B, '_BackGlassColor', 1), (B, '_FrontGlassColor', 0), (G, '_BackLightsGlassColor', 1), (G, '_FrontLightsGlassColor', 0)):
        w0 = M('MULTIPLY_ADD', x, -1.25, 1.0, clamp=True)
        w = w0 if low else M('SUBTRACT', M('MULTIPLY', M('SUBTRACT', 1.0, x), 5.0, clamp=True), w0)
        v = col.get(key) or (.2, .2, .2, .6); c = mix(w, c, srgb_lin(v)); a = M('MULTIPLY_ADD', w, v[3], a)
    frame = M('LESS_THAN', R, 1 / 255)
    if num.get('_FramesUsingCustomColor'): c = mix(frame, c, srgb_lin(col.get('_FramesColor') or (0, 0, 0, 1)))
    K(c, bsdf.inputs['Base Color']); K(M('MAXIMUM', a, frame, clamp=True), bsdf.inputs['Alpha'])
    bsdf.inputs['Metallic'].default_value = num.get('_GlassMetalic', 0); bsdf.inputs['Roughness'].default_value = 1 - num.get('_GlassSmoothness', 1)
    if hasattr(m, 'surface_render_method'): m.surface_render_method = 'BLENDED'
    m.diffuse_color = (.1, .11, .12, .5); _tidy(nt)
    return m

SURFACES = ('Kefir/Kefir_Solid', 'Kefir_City_Solid_Mask_Blend', 'Kefir_Settlement_Blend', 'Kefir_Decor_WindAnimated', 'Kefir_Decor_PropsBreakAnimation', 'Kefir_Decor_Decal')


def surface_kind(md):
    """Which of the game's own surface formulas to rebuild, or None (older exports carry no settings)."""
    sh = md.get('shader') or ''
    if not md.get('num') or 'Glass' in sh: return None
    return next((s for s in SURFACES if s in sh), None)


def mesh_layers(md):
    """Mesh data a material reads besides its first UV layout."""
    sh, num, kind, out = md.get('shader') or '', md.get('num') or {}, surface_kind(md), set()
    if 'Kefir_Vehicle' in sh or not sh and '_DiskColor' in md.get('col', {}): return {'UV1', 'UV3', 'VC'}
    if k := other_kind(md): return OTHERS[k]
    if kind == 'Kefir/Kefir_Solid' and num.get('_Mode') in (1, 2, 3) or kind in ('Kefir_Settlement_Blend', 'Kefir_Decor_Decal'): out.add('VC')
    if num.get('_SupportEmission') or kind == 'Kefir_City_Solid_Mask_Blend' or kind == 'Kefir_Decor_WindAnimated' and '_EmissionMap' in md['tex']: out.add('UV2')
    return out


def game_surface(d, md, m, kind):
    """FACT: walls, props and furniture, written after the game's own shaders. The mask map holds metal, smoothness, shading and
    a tint mask; vertex colours and a noise picture lay a second painted layer over the first; tints, grunge and glow on top."""
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'); K = nt.links.new
    M, V, scale, mix, step = _node_kit(nt); col, t, num, st = md['col'], md['tex'], md['num'], md.get('st') or {}
    f = lambda k, v=0.0: num.get(k, v)
    rgb = lambda k: srgb_lin(col.get(k) or (1, 1, 1))
    white = (1, 1, 1, 1); solid = kind == 'Kefir/Kefir_Solid'; mode = f('_Mode') if solid else 0
    key = '_MainTex' if kind == 'Kefir_Decor_Decal' and '_MainTex' in t else '_BaseMap'
    uv = _uv(nt, 'UV0', st.get(key) or col.get('_Base_Map_Tiling_Offset') or (1, 1, 0, 0))
    def times(a, b):
        if all(isinstance(x, (tuple, list)) for x in (a, b)): return tuple(x * y for x, y in zip(a, b))
        for x, y in ((a, b), (b, a)):
            if isinstance(x, (tuple, list)) and min(x[:3]) == 1: return y
        return mix(1.0, a, b, 'MULTIPLY')
    def blend(w, a, b): return a if not isinstance(w, bpy.types.NodeSocket) and w == 0 or a is b or (isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)) and tuple(a) == tuple(b)) else mix(w, a, b)
    def lerp(w, a, b): return M('ADD', M('MULTIPLY', M('SUBTRACT', b, a), w), a)
    def by(x, v): return x if v == 1 else M('MULTIPLY', x, v)
    def mask(k, missing):
        n = _picture(nt, d, t.get(k), uv, data=True)
        if not n: return (missing,) * 4
        s = nt.nodes.new('ShaderNodeSeparateColor'); K(n.outputs['Color'], s.inputs[0]); return (*s.outputs, n.outputs['Alpha'])
    zones = _zones(nt) if 'VC' in mesh_layers(md) else (1.0,) * 4
    base = _picture(nt, d, t.get(key), uv); B, A = (base.outputs['Color'], base.outputs['Alpha']) if base else (white, 1.0)
    ms = mask('_MaskMap', .5 if kind == 'Kefir_Decor_Decal' else 1.0 if solid or kind in ('Kefir_Settlement_Blend', 'Kefir_Decor_WindAnimated') else 0.0)
    metal, smooth, tint = by(ms[0], f('_Metallic', 1)), by(ms[1], f('_Smoothness', 1)), rgb('_BaseColor')
    normal = _normal(nt, d, t.get('_BumpMap'), uv); alpha = None
    if solid:
        if f('_SupportGrunge') and (g := _picture(nt, d, t.get('_GrungeMap'), _uv(nt, 'UV0', st.get('_GrungeMap') or (1, 1, 0, 0)), data=True)):
            s = nt.nodes.new('ShaderNodeSeparateColor'); K(g.outputs['Color'], s.inputs[0]); w = s.outputs[0]; q = f('_GrungeSmoothness', .5)
            tint = blend(w, tint, rgb('_GrungeColor'))
            over = lerp(M('GREATER_THAN', smooth, .5), M('MULTIPLY', smooth, 2 * q), M('SUBTRACT', 1.0, M('MULTIPLY', M('SUBTRACT', 1.0, smooth), 2 * (1 - q))))
            smooth = lerp(w, smooth, over)
        two = rgb('_BaseColorSecondary')
        if mode == 4:  # two tints with a mask each
            c = blend(ms[2], B, times(B, tint)); c = blend(ms[3], c, times(c, two))
        else:
            c = times(B, blend(M('MULTIPLY', ms[3], zones[1]) if mode in (1, 2) and f('_BaseTints') > 1 else ms[3], tint, two))
        if mode in (1, 2):
            if mode == 2: B1, m1, n1 = B, (by(metal, f('_Layer1Metallic', 1)), by(smooth, f('_Layer1Smoothness', 1)), 0, ms[3]), None
            else:
                b1 = _picture(nt, d, t.get('_Layer1BaseMap'), uv); B1 = b1.outputs['Color'] if b1 else white
                m1 = mask('_Layer1MaskMap', 1.0); n1 = _normal(nt, d, t.get('_Layer1BumpMap'), uv) or (.5, .5, 1, 1)
            w1 = M('MULTIPLY', m1[3], zones[2]) if f('_Layer1Tints') > 1 else m1[3]
            c1 = times(B1, blend(w1, rgb('_Layer1BaseColor'), rgb('_Layer1BaseColorSecondary')))
            k = _spread(nt, d, t.get('_BlendNoise'), uv, f('_BlendNoiseScale', 1), zones[0], f('_BlendNoiseSmoothEdge1'), f('_BlendNoiseSmoothEdge2', 1), f('_BlendPower', 1))
            c = blend(k, c, c1); metal, smooth = lerp(k, metal, m1[0]), lerp(k, smooth, m1[1])
            if n1 is not None: normal = mix(k, normal or (.5, .5, 1, 1), n1)
        if mode in (1, 2) and (how := f('_SupportVertexAColoring')):  # one more colour where the mesh's alpha is low
            w = M('SUBTRACT', 1.0, zones[3]); vc, vm, vs = (*(col.get('_VertexAColor') or (0, 0, 0))[:3], 1), f('_VertexAMetallic'), f('_VertexASmoothness')
            c = mix(w, c, times(c, vc) if how == 2 else mix(1.0, c, vc, 'ADD') if how == 3 else vc)
            go = (lambda x, v: M('MULTIPLY', x, v)) if how == 2 else (lambda x, v: M('ADD', x, v, clamp=True)) if how == 3 else (lambda x, v: v)
            metal, smooth = lerp(w, metal, go(metal, vm)), lerp(w, smooth, go(smooth, vs))
        if mode == 3:  # painted straight with vertex colours
            vc = nt.nodes.new('ShaderNodeAttribute'); vc.attribute_name = 'VC'; v = vc.outputs['Color']; how = f('_VertexPaintBlendMode')
            if how == 2: c = mix(zones[3], mix(1.0, c, times(v, [x for x in (col.get('_VertexPaintTintColor') or white)[:3]] + [1]), 'ADD'), c)
            else: c = mix(zones[3], c, mix(1.0, c, v, 'OVERLAY' if how == 1 else 'MULTIPLY'))
    elif kind == 'Kefir_Settlement_Blend':
        b1 = _picture(nt, d, t.get('_Layer1BaseMap'), uv); m1 = mask('_Layer1MaskMap', 1.0)
        k = _spread(nt, d, t.get('_BlendNoise'), uv, f('_BlendNoiseScale', 1), zones[0], f('_BlendNoiseSmoothEdge1'), f('_BlendNoiseSmoothEdge2', 1), f('_BlendPower', 1))
        c = blend(k, times(B, tint), times(b1.outputs['Color'] if b1 else white, rgb('_Layer1BaseColor')))
        metal, smooth = lerp(k, ms[0], by(m1[0], f('_Layer1Metallic', 1))), lerp(k, ms[1], by(m1[1], f('_Layer1Smoothness', 1)))
        normal = mix(k, normal or (.5, .5, 1, 1), _normal(nt, d, t.get('_Layer1BumpMap'), uv) or (.5, .5, 1, 1))
        a = _spread(nt, d, t.get('_AlphaNoise'), uv, f('_AlphaNoiseScale', 1), zones[1], f('_AlphaNoiseSmoothEdge1'), f('_AlphaNoiseSmoothEdge2', 1), 1.0)
        alpha = M('SUBTRACT', 1.0, M('MULTIPLY', M('SUBTRACT', 1.0, a) if f('_AlphaBlendType') else a, f('_AlphaPower', 1), clamp=True))
    elif kind == 'Kefir_Decor_WindAnimated':
        c = times(B, blend(ms[3], tint, rgb('_BaseColorSecondary')))
    elif kind == 'Kefir_Decor_Decal':
        vc = nt.nodes.new('ShaderNodeAttribute'); vc.attribute_name = 'VC'
        c = mix(zones[3], B, mix(1.0, B, vc.outputs['Color'], 'MULTIPLY')); c = blend(ms[2], c, times(c, rgb('_BlendColor')))
        alpha = M('MULTIPLY', M('MULTIPLY_ADD', M('SUBTRACT', A, .2176), f('_MaskContrast', 1), .2176), f('_Transparency', 1), clamp=True)
        c = (B if c is B else c)
    else:  # house walls and breakable props: two tints with a mask each
        c = blend(ms[2], B, times(B, tint)); c = blend(ms[3], c, times(c, rgb('_Base_Color_A')))
        if dm := _picture(nt, d, t.get('_Details_Mask'), _uv(nt, 'UV2'), data=True):  # dirt, damage and leaks, picked by the row of the second layout
            s = nt.nodes.new('ShaderNodeSeparateXYZ'); K(_uv(nt, 'UV2'), s.inputs[0]); dc = rgb('_Damage_Color_1')
            for lim, name in ((.25, '_Leaks_Color'), (.5, '_Damage_Color_2'), (.75, '_Dirt_Color')): dc = blend(M('GREATER_THAN', s.outputs[1], lim), dc, rgb(name))
            q = nt.nodes.new('ShaderNodeSeparateColor'); K(dm.outputs['Color'], q.inputs[0]); w = None
            for x, v in zip((*q.outputs, dm.outputs['Alpha']), col.get('_DetailMaskSelectedChannel') or (1, 0, 0, 0)):
                if v: w = M('MULTIPLY', x, v) if w is None else M('MULTIPLY_ADD', x, v, w)
            if w is not None: c = mix(w, c, blend(f('_BlendType'), dc, times(dc, c)))
    put = lambda name, v: K(v, bsdf.inputs[name]) if isinstance(v, bpy.types.NodeSocket) else setattr(bsdf.inputs[name], 'default_value', v)
    put('Base Color', c if isinstance(c, bpy.types.NodeSocket) else (*c[:3], 1)); put('Metallic', metal)
    put('Roughness', M('SUBTRACT', 1.0, smooth, clamp=True) if isinstance(smooth, bpy.types.NodeSocket) else 1 - smooth)
    if isinstance(normal, bpy.types.NodeSocket):
        nm = nt.nodes.new('ShaderNodeNormalMap'); K(normal, nm.inputs['Color']); K(nm.outputs[0], bsdf.inputs['Normal'])
    if alpha is None and base and (md.get('cutout') is not None or kind == 'Kefir_Decor_WindAnimated'): alpha = M('GREATER_THAN', A, md.get('cutout') or .5)
    if alpha is not None: put('Alpha', alpha)
    glow = col.get('_EmissionColor') or (0, 0, 0)
    if (f('_SupportEmission') if solid else '_EmissionMap' in t) and max(glow[:3]) > 0:
        e = _picture(nt, d, t.get('_EmissionMap'), _uv(nt, 'UV0' if kind == 'Kefir_Decor_PropsBreakAnimation' else 'UV2', st.get('_EmissionMap') or (1, 1, 0, 0)))
        if e or solid:
            top = max(1.0, *glow[:3]); put('Emission Color', times(e.outputs['Color'] if e else white, (*(x / top for x in glow[:3]), 1)))
            bsdf.inputs['Emission Strength'].default_value = top * (f('_Emission', 1) if kind == 'Kefir_Decor_PropsBreakAnimation' else 1)
    if '_BaseColor' in col: m.diffuse_color = rgb('_BaseColor')
    _tidy(nt)
    if is_foliage(md['shader'], md['name']): foliage_shading(m)
    return m


OTHERS = {'Kefir_Settlement_Road_New_Builder': {'UV1', 'UV2'}, 'Kefir_Settlement_Road': {'UV1', 'UV2', 'UV3', 'UV4', 'UV5'}, 'Kefir_City_Road': {'VC'}, 'Kefir_Decor_SkyscraperSurface': set(),
          'Kefir_Decor_Transparent': {'UV1'}, 'Kefir_Decor_Glass_Interior': {'UV1', 'UV2', 'UV3'}, 'Kefir_Decor_Gradient_Linear': set(), 'Building_Decal_MaskSwitch': {'VC'}}


def other_kind(md):
    return next((k for k in OTHERS if k in (md.get('shader') or '')), None) if md.get('num') else None


def other_surface(d, md, m, kind):
    """FACT: roads, windows, glass, light cards and wall shadows, written after the game's own shaders (where not, it says so)."""
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'); K = nt.links.new
    M, V, scale, mix, step = _node_kit(nt); col, t, num, st = md['col'], md['tex'], md['num'], md.get('st') or {}
    f = lambda k, v=0.0: num.get(k, v)
    rgb = lambda k: srgb_lin(col.get(k) or (1, 1, 1, 1))
    white, flat = (1, 1, 1, 1), (.5, .5, 1, 1)
    def split(sock):
        s = nt.nodes.new('ShaderNodeSeparateColor'); K(sock, s.inputs[0]); return s.outputs
    def pic(k, uv, missing=white, data=False):
        n = _picture(nt, d, t.get(k), uv, data); return (n.outputs['Color'], n.outputs['Alpha']) if n else (missing, missing[3])
    def put(name, v):
        if isinstance(v, bpy.types.NodeSocket): K(v, bsdf.inputs[name])
        else: bsdf.inputs[name].default_value = v
    def finish(c, ms=None, normal=None):
        put('Base Color', c)
        if ms is not None: s = split(ms); put('Metallic', s[0]); put('Roughness', M('SUBTRACT', 1.0, s[1], clamp=True))
        if isinstance(normal, bpy.types.NodeSocket): nm = nt.nodes.new('ShaderNodeNormalMap'); K(normal, nm.inputs['Color']); K(nm.outputs[0], bsdf.inputs['Normal'])
        _tidy(nt); return m
    see_through = lambda: hasattr(m, 'surface_render_method') and setattr(m, 'surface_render_method', 'BLENDED')
    world = lambda x, y: V('MULTIPLY', nt.nodes.new('ShaderNodeNewGeometry').outputs['Position'], (x, y, 0.0))
    if kind == 'Kefir_Settlement_Road_New_Builder':  # five layers, picked by a splat picture with noisy edges
        uv = _uv(nt, 'UV0'); sp, sa = pic('_SplatMap', _uv(nt, 'UV2'), (0, 0, 0, 0), True); sp = (*split(sp), sa) if isinstance(sp, bpy.types.NodeSocket) else (0.0,) * 4
        c = mix(1.0, pic('_Layer0BaseMap', uv)[0], rgb('_Layer0Color'), 'MULTIPLY'); ms = pic('_Layer0MaskMap', uv, (0, 0, 1, 1), True)[0]; no = _normal(nt, d, t.get('_Layer0BumpMap'), uv) or flat
        for i in (1, 2, 3, 4):
            size = f(f'_Layer{i}SpaltMapNoiseTiling', 10) or 1; n, na = pic('_SplatMapNoiseMap', world(1 / size, 1 / size), white, True)
            x = (*split(n), na)[i - 1 if i < 4 else 3] if isinstance(n, bpy.types.NodeSocket) else 1.0
            q = f(f'_Layer{i}BlendNoiseContrast', 1); x = M('MULTIPLY_ADD', x, q, (1 - q) * .5, clamp=True)
            e = sorted((f(f'_Layer{i}SplatSmoothstep0'), f(f'_Layer{i}SplatSmoothstep1', 1)))
            k = M('DIVIDE', M('SUBTRACT', M('ADD', sp[i - 1], e[1]), x), (e[1] - e[0]) or 1e-4, clamp=True)
            k = M('MULTIPLY', M('MULTIPLY', k, k), M('MULTIPLY_ADD', k, -2.0, 3.0)); u = _uv(nt, 'UV1') if i == 4 else uv
            c = mix(k, c, mix(1.0, pic(f'_Layer{i}BaseMap', u)[0], rgb(f'_Layer{i}Color'), 'MULTIPLY'))
            ms = mix(k, ms, pic(f'_Layer{i}MaskMap', u, (0, 0, 1, 1), True)[0]); no = mix(k, no, _normal(nt, d, t.get(f'_Layer{i}BumpMap'), u) or flat)
        return finish(c, ms, no)
    if kind == 'Kefir_Settlement_Road':  # asphalt with up to four layers laid over it, each with its own UV layout
        uv, u0 = _uv(nt, 'UV1'), _uv(nt, 'UV0'); c, ms, no = pic('_BaseMap', uv)[0], pic('_MaskMap', uv, (0, 0, 0, 0), True)[0], _normal(nt, d, t.get('_BumpMap'), uv) or flat
        size = f('_SpaltMapNoiseTiling', (col.get('_SpaltMapNoiseTiling') or [1])[0]); power = col.get('_SplatMapNoisePower') or (0, 0, 0, 0)
        a, aa = pic('_SplatMap', u0, white, True); b, ba = pic('_SplatMapNoiseMap', scale(u0, size), white, True)
        sp = (*split(a), aa) if isinstance(a, bpy.types.NodeSocket) else (1.0,) * 4; ns = (*split(b), ba) if isinstance(b, bpy.types.NodeSocket) else (1.0,) * 4
        use = [i for i, L in enumerate('RGBA') if L != 'A' or t.get('_LayerABaseMap')]
        s = {i: M('MULTIPLY', sp[i], M('MULTIPLY_ADD', M('SUBTRACT', ns[i], 1.0), power[i], 2.0), clamp=True) for i in use}
        total = 0.001
        for i in use: total = M('ADD', s[i], total)
        lc, lm, ln, cover, left = (0, 0, 0, 1), (0, 0, 0, 1), None, 0.0, 1.0; alpha = 1.0
        for i in use:
            L = 'RGBA'[i]; z = f(f'_Layer{L}Scale', 1); u = _uv(nt, f'UV{i + 2}', (z, z, 0, 0)); p, pa = pic(f'_Layer{L}BaseMap', u)
            alpha = alpha if L == 'A' else pa; w = M('MULTIPLY', M('DIVIDE', s[i], total), alpha); cover = M('MULTIPLY_ADD', s[i], alpha, cover)
            lc = mix(w, lc, mix(1.0, p, rgb(f'_Layer{L}Color'), 'MULTIPLY'), 'ADD'); lm = mix(w, lm, pic(f'_Layer{L}MaskMap', u, (0, 0, 0, 0), True)[0], 'ADD')
            left = M('SUBTRACT', left, w); n = _normal(nt, d, t.get(f'_Layer{L}BumpMap'), u) or flat; ln = mix(w, ln or (0, 0, 0, 1), n, 'ADD')
        ln = mix(left, ln, flat, 'ADD'); cover = M('MINIMUM', cover, 1.0)
        return finish(mix(cover, c, lc), mix(cover, ms, lm), mix(cover, no, ln))
    if kind == 'Kefir_City_Road':  # two worn layers, painted with vertex colours and broken up by a mask laid over the whole city
        uv = _uv(nt, 'UV0'); vc = _zones(nt); c = pic('_BaseMap', uv)[0]; no = _normal(nt, d, t.get('_BumpMap'), uv) or flat
        for i in (1, 2):
            z = col.get(f'_Layer{i}MaskTiling') or (.02, .02); a = pic('_LayersMask', world(z[0], z[1]), white, True)[0]
            x = M('MULTIPLY', split(a)[i - 1] if isinstance(a, bpy.types.NodeSocket) else 1.0, f(f'_Layer{i}MaskAlpha', 1))
            k = M('MULTIPLY', vc[i - 1], M('MULTIPLY_ADD', vc[2], M('SUBTRACT', 1.0, x), x, clamp=True))
            c = mix(k, c, pic(f'_Layer{i}BaseMap', uv)[0]); no = mix(k, no, _normal(nt, d, t.get(f'_Layer{i}BumpMap'), uv) or flat)
        return finish(c, None, no)
    if kind == 'Kefir_Decor_SkyscraperSurface':  # rows and columns of panes with a frame round each; the slight tilt of every pane is left out
        s = nt.nodes.new('ShaderNodeSeparateXYZ'); nx, ny = f('_Columns', 1), f('_Rows', 1); K(_uv(nt, 'UV0', (nx, ny, 0, 0)), s.inputs[0])
        far = lambda q, n, thick: M('GREATER_THAN', M('SUBTRACT', 1.0, M('ABSOLUTE', M('MULTIPLY_ADD', M('FRACT', s.outputs[q]), 2.0, -1.0))), 1 / max(n * thick, 1e-3))
        pane = M('MULTIPLY', far(0, nx, f('_FrameThicknessX', 5)), far(1, ny, f('_FrameThicknessY', 5))); two = lambda a, b: M('MULTIPLY_ADD', pane, b - a, a)
        put('Metallic', two(f('_FrameMetallic'), f('_GlassMetallic', .9))); put('Roughness', two(1 - f('_FrameSmoothness'), 1 - f('_GlassSmoothness', .95)))
        m.diffuse_color = rgb('_GlassBaseColor'); return finish(mix(pane, rgb('_FrameBaseColor'), rgb('_GlassBaseColor')))
    if kind == 'Kefir_Decor_Transparent':  # glass with dirt on it; also puddles, cracks and stickers
        at = lambda k, u='UV0': _uv(nt, u, st.get(k) or (1, 1, 0, 0)); tint, thick = rgb('_Color'), rgb('_OpacityColor')
        b, a = pic('_BaseMap', at('_BaseMap')); c = mix(1.0, b, mix(a, tint, thick), 'MULTIPLY') if '_BaseMap' in t else thick
        lw = nt.nodes.new('ShaderNodeLayerWeight'); lw.inputs['Blend'].default_value = .5; rim = M('POWER', lw.outputs['Facing'], max(f('_FresnelPower', 2), .01))
        dirt = 0.0
        for k, v, u in (('_DirtTex', f('_DirtIntensity', 1), 'UV0'), ('_GradientTex', f('_GradientIntensity', 1), 'UV1')):
            if k in t and v: dirt = M('MULTIPLY_ADD', split(pic(k, at(k, u), data=True)[0])[0], v, dirt, clamp=True)
        if isinstance(dirt, bpy.types.NodeSocket): c = mix(dirt, c, rgb('_DirtColor'), 'ADD')
        a0 = M('MULTIPLY', a, (col.get('_Color') or white)[3]) if '_BaseMap' in t else (col.get('_Color') or white)[3]
        put('Alpha', M('MULTIPLY', a0, M('MULTIPLY_ADD', rim, f('_FresnelAlphaIntensity', 1) - 1, 1.0), clamp=True))
        s = f('_SmoothnessMapIntensity', 1); s = M('MULTIPLY', split(pic('_SmoothnessMap', at('_SmoothnessMap'), data=True)[0])[0], s) if '_SmoothnessMap' in t else s
        put('Roughness', M('SUBTRACT', 1.0, M('SUBTRACT', s, M('MULTIPLY', dirt, f('_DirtRoughnessIntensity'))), clamp=True))
        put('Metallic', M('MULTIPLY_ADD', dirt, f('_DirtMetallic') - f('_Metallic'), f('_Metallic')))
        m.diffuse_color = (*tint[:3], .4); see_through(); return finish(c, None, _normal(nt, d, t.get('_BumpMap'), at('_BumpMap')))
    if kind == 'Kefir_Decor_Glass_Interior':  # INFERENCE: the game fakes a deep room behind the glass; here its picture sits flat behind the curtains
        fr = V('FRACTION', _uv(nt, 'UV2')); cell = V('FLOOR', _uv(nt, 'UV3')); z = col.get('_RoomAtlasTiling') or (4, 4)
        c = pic('_RoomAtlasMap', V('MULTIPLY', V('ADD', cell, fr), (1 / (z[0] or 1), 1 / (z[1] or 1), 0)), (.02, .02, .02, 1))[0]
        b, a = pic('_CurtainsBaseMap', _uv(nt, 'UV1'), (0, 0, 0, 0)); c = mix(a, c, b); b, a = pic('_GlassBaseMap', _uv(nt, 'UV0'), (0, 0, 0, 0)); c = mix(a, c, b)
        s = pic('_GlassSmoothMap', _uv(nt, 'UV0'), data=True)[0]; put('Roughness', M('SUBTRACT', 1.0, split(s)[0], clamp=True) if isinstance(s, bpy.types.NodeSocket) else .05)
        return finish(c)
    out = next(n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL'); clear = nt.nodes.new('ShaderNodeBsdfTransparent'); nt.nodes.remove(bsdf)
    if kind == 'Building_Decal_MaskSwitch':  # soft wall shadows: they only darken what is behind
        b, ba = pic('_DecalsAtlas', _uv(nt, 'UV0'), (0, 0, 0, 0), True); w = 0.0
        if isinstance(b, bpy.types.NodeSocket):
            for x, v in zip((*split(b), ba), col.get('_MaskSwitch') or (1, 0, 0, 0)):
                if v: w = M('MULTIPLY_ADD', x, v, w)
        vc = nt.nodes.new('ShaderNodeAttribute'); vc.attribute_name = 'VC'
        K(mix(w, white, mix(M('MULTIPLY', w, .8), vc.outputs['Color'], vc.outputs['Color'], 'OVERLAY')), clear.inputs[0]); K(clear.outputs[0], out.inputs['Surface'])
    else:  # light cards: light added on top of what is behind
        s = nt.nodes.new('ShaderNodeSeparateXYZ'); K(_uv(nt, 'UV0'), s.inputs[0]); e, soft = f('_Edge'), f('_EdgeBlend')
        x = M('SUBTRACT', 1.0, M('ABSOLUTE', M('MULTIPLY_ADD', s.outputs[1], 2.0, -1.0)))
        glow = nt.nodes.new('ShaderNodeEmission'); add = nt.nodes.new('ShaderNodeAddShader'); c = col.get('_Color') or white; top = max(1.0, *c[:3])
        K(mix(1.0, pic('_GradientTexture', _uv(nt, 'UV0', st.get('_GradientTexture') or (1, 1, 0, 0)))[0], (*(v / top for v in c[:3]), 1), 'MULTIPLY'), glow.inputs[0])
        K(M('MULTIPLY', step(x, e - soft, e), top) if soft else M('MULTIPLY', M('GREATER_THAN', x, e - 1e-4), top), glow.inputs[1])
        K(clear.outputs[0], add.inputs[0]); K(glow.outputs[0], add.inputs[1]); K(add.outputs[0], out.inputs['Surface'])
    m.diffuse_color = (.5, .5, .5, 0.0); see_through(); _tidy(nt); return m


def _spread(nt, d, noise, uv, size, x, lo, hi, power):
    """How far the second layer has spread: the painted amount, broken up by a noise picture, between two soft edges."""
    M, V, scale, mix, step = _node_kit(nt)
    n = _picture(nt, d, noise, scale(uv, size) if size != 1 else uv, data=True)
    if n:
        s = nt.nodes.new('ShaderNodeSeparateColor'); nt.links.new(n.outputs['Color'], s.inputs[0]); x = M('MULTIPLY_ADD', s.outputs[0], x, x)
    else: x = M('MULTIPLY', x, 2.0)
    k = M('DIVIDE', M('SUBTRACT', x, lo), (hi - lo) or 1e-4, clamp=True)
    k = M('MULTIPLY', M('MULTIPLY', k, k), M('MULTIPLY_ADD', k, -2.0, 3.0))
    return M('MULTIPLY', k, power, clamp=True)


def _normal(nt, d, file, uv):
    """The game's normal picture (X in alpha, Y in green) as a usual one."""
    n = _picture(nt, d, file, uv, data=True)
    if not n: return None
    M, V, scale, mix, step = _node_kit(nt)
    s = nt.nodes.new('ShaderNodeSeparateColor'); nt.links.new(n.outputs['Color'], s.inputs[0]); x, y = M('MULTIPLY', n.outputs['Alpha'], s.outputs[0]), s.outputs[1]
    a, b = M('MULTIPLY_ADD', x, 2.0, -1.0), M('MULTIPLY_ADD', y, 2.0, -1.0)
    z = M('SQRT', M('SUBTRACT', 1.0, M('MULTIPLY_ADD', a, a, M('MULTIPLY', b, b)), clamp=True))
    c = nt.nodes.new('ShaderNodeCombineColor')
    for q, v in zip(c.inputs, (x, y, M('MULTIPLY_ADD', z, .5, .5))): nt.links.new(v, q)
    return c.outputs[0]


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


def _bumps(d, md, nt, bsdf, nrm):
    im = load_img(d, nrm)
    if not im: return
    im.colorspace_settings.name = 'Non-Color'
    n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-1000, -300)
    n.image.alpha_mode = 'CHANNEL_PACKED'
    # Rob Run normals are DXT5nm: X in alpha, Y in green, Z rebuilt
    sp = nt.nodes.new('ShaderNodeSeparateColor'); sp.location = (-800, -400)
    cb = nt.nodes.new('ShaderNodeCombineColor'); cb.location = (-550, -350)
    nt.links.new(n.outputs['Color'], sp.inputs['Color'])
    nt.links.new(n.outputs['Alpha'], cb.inputs[0]); nt.links.new(sp.outputs[1], cb.inputs[1]); cb.inputs[2].default_value = 1.0
    if md.get('character'):  # the real Z, sqrt(1 - x2 - y2): with Z = 1 steep folds and wrinkles came out too flat
        xy = nt.nodes.new('ShaderNodeCombineColor'); xy.inputs[2].default_value = 0.5; xy.location = (-800, -600)
        nt.links.new(n.outputs['Alpha'], xy.inputs[0]); nt.links.new(sp.outputs[1], xy.inputs[1])
        off = nt.nodes.new('ShaderNodeVectorMath'); off.operation = 'MULTIPLY_ADD'; off.inputs[1].default_value = (2, 2, 2); off.inputs[2].default_value = (-1, -1, -1)
        dot = nt.nodes.new('ShaderNodeVectorMath'); dot.operation = 'DOT_PRODUCT'
        nt.links.new(xy.outputs[0], off.inputs[0]); nt.links.new(off.outputs[0], dot.inputs[0]); nt.links.new(off.outputs[0], dot.inputs[1])
        z2 = nt.nodes.new('ShaderNodeMath'); z2.operation = 'SUBTRACT'; z2.inputs[0].default_value = 1.0; z2.use_clamp = True
        z = nt.nodes.new('ShaderNodeMath'); z.operation = 'SQRT'
        pk = nt.nodes.new('ShaderNodeMath'); pk.operation = 'MULTIPLY_ADD'; pk.inputs[1].default_value = 0.5; pk.inputs[2].default_value = 0.5
        nt.links.new(dot.outputs['Value'], z2.inputs[1]); nt.links.new(z2.outputs[0], z.inputs[0]); nt.links.new(z.outputs[0], pk.inputs[0]); nt.links.new(pk.outputs[0], cb.inputs[2])
        for i, x in enumerate((off, dot, z2, z, pk)): x.location = (-800 + i * 60, -780 - i * 40)
    nm = nt.nodes.new('ShaderNodeNormalMap'); nm.location = (-300, -300)
    nt.links.new(cb.outputs['Color'], nm.inputs['Color']); nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])


def _hair_px(raw, cols):
    """Hair colour per pixel, from the raw 0..1 texture."""
    first, second, brow = cols
    if brow: return np.array(first, np.float32) * (raw[..., :3] @ np.array([0.2126, 0.7152, 0.0722], np.float32))[..., None]
    a, b = np.array(first, np.float32), np.array(second, np.float32)
    return (a + (b - a) * raw[..., 1:2]) * raw[..., :1]


def _hair(d, md, m, nt, bsdf, im):
    """FACT: a hair card texture is no picture: red = strand shading, green = where the second colour goes (_BaseMapAsSecondMask),
    alpha = cut-out. INFERENCE: main colour = _HairColorR with _HairSecondColorR; the others are not named in the data."""
    N, K = nt.nodes, nt.links; col, t = md['col'], md['tex']
    brow = any(w in md['name'].lower() for w in ('brow', 'lash'))
    first = srgb_lin(col['_HairColorR'])[:3]; second = srgb_lin(col.get('_HairSecondColorR') or col['_HairColorR'])[:3]
    m['rr_hair'] = [*first, *second, float(brow)]
    if brow: m.roughness = m.metallic = 1.0
    im.colorspace_settings.name = 'Non-Color'; im.alpha_mode = 'CHANNEL_PACKED'
    n = N.new('ShaderNodeTexImage'); n.image = im; n.location = (-1000, 300)
    if brow: n.interpolation = 'Cubic'  # 128 pixels wide: blocky up close
    def mix(kind, f, a, b, label=''):
        x = N.new('ShaderNodeMix'); x.data_type = 'RGBA'; x.blend_type = kind; x.label = label
        for sock, v in ((x.inputs['Factor'], f), (x.inputs[6], a), (x.inputs[7], b)):
            if isinstance(v, bpy.types.NodeSocket): K.new(v, sock)
            else: sock.default_value = v
        return x.outputs[2]
    if brow:
        bw = N.new('ShaderNodeRGBToBW'); K.new(n.outputs['Color'], bw.inputs[0]); out = mix('MULTIPLY', 1.0, bw.outputs[0], (*first, 1), 'Brow colour')
        bsdf.inputs['Roughness'].default_value = 0.8; bsdf.inputs['Specular IOR Level'].default_value = 0.02
    else:
        sp = N.new('ShaderNodeSeparateColor'); K.new(n.outputs['Color'], sp.inputs[0])
        floor = N.new('ShaderNodeMath'); floor.operation = 'MAXIMUM'; floor.inputs[1].default_value = 0.5; K.new(sp.outputs[0], floor.inputs[0])  # the texture is black beside the strands: soft edges drew black lines
        out = mix('MULTIPLY', 1.0, mix('MIX', sp.outputs[1], (*first, 1), (*second, 1), 'Hair colour, second colour'), floor.outputs[0])
        bsdf.inputs['Roughness'].default_value = 0.4; bsdf.inputs['Specular IOR Level'].default_value = 0.4
        if t.get('_BumpMap'): _bumps(d, md, nt, bsdf, t['_BumpMap'])
    K.new(out, bsdf.inputs['Base Color']); K.new(n.outputs['Alpha'], bsdf.inputs['Alpha'])
    if not brow:
        try: _strands(nt, bsdf)
        except Exception: traceback.print_exc()
    if not brow and t.get('_MaskMap') and (mi := load_img(d, t['_MaskMap'])):
        mi.colorspace_settings.name = 'Non-Color'
        a = N.new('ShaderNodeTexImage'); a.image = mi; a.location = (-1000, 700); _shade(nt, bsdf, a, 0.5, '_MAS' in t['_MaskMap'])
    return m


def _node_kit(nt):
    """Short helpers to wire shader nodes: math, vector math, mix colour, soft step."""
    N, K = nt.nodes, nt.links
    def put(sock, v):
        if isinstance(v, bpy.types.NodeSocket): K.new(v, sock)
        elif v is not None: sock.default_value = v
    def M(op, *a, clamp=False):
        n = N.new('ShaderNodeMath'); n.operation = op; n.use_clamp = clamp
        for q, v in zip(n.inputs, a): put(q, v)
        return n.outputs[0]
    def V(op, *a):
        n = N.new('ShaderNodeVectorMath'); n.operation = op
        for q, v in zip(n.inputs, a): put(q, v)
        return n.outputs['Value'] if op in ('DOT_PRODUCT', 'LENGTH') else n.outputs[0]
    def scale(v, f):
        n = N.new('ShaderNodeVectorMath'); n.operation = 'SCALE'; put(n.inputs[0], v); put(n.inputs['Scale'], f); return n.outputs[0]
    def mix(f, a, b, kind='MIX'):
        n = N.new('ShaderNodeMix'); n.data_type = 'RGBA'; n.blend_type = kind; put(n.inputs['Factor'], f); put(n.inputs[6], a); put(n.inputs[7], b); return n.outputs[2]
    def step(x, lo, hi, a=0.0, b=1.0):
        n = N.new('ShaderNodeMapRange'); n.interpolation_type = 'SMOOTHSTEP'
        for q, v in zip(n.inputs, (x, lo, hi, a, b)): put(q, v)
        return n.outputs[0]
    return M, V, scale, mix, step


def _strands(nt, bsdf):
    """Hair strips look flat: give them single strands. Every strand gets its own shade, sends the light back at its own spot
    along the hair, and the soft edges of a strip break up into hairs. The strips run from root to tip along V."""
    N, K = nt.nodes, nt.links; M, V, scale, mix, step = _node_kit(nt)
    uv = N.new('ShaderNodeUVMap'); lay = lambda x, y: V('MULTIPLY', uv.outputs[0], (x, y, 1.0))
    def noise(vec, detail):
        n = N.new('ShaderNodeTexNoise'); n.inputs['Scale'].default_value = 1.0; n.inputs['Detail'].default_value = detail; K.new(vec, n.inputs['Vector']); return step(n.outputs[0], 0.3, 0.7)
    fine, lock = noise(lay(520.0, 3.0), 1.0), noise(lay(110.0, 2.0), 1.0)
    bc = bsdf.inputs['Base Color']; src = bc.links[0].from_socket
    shade = M('ADD', 0.68, M('ADD', M('MULTIPLY', fine, 0.38), M('MULTIPLY', lock, 0.28)))
    cc = N.new('ShaderNodeCombineColor')
    for i in range(3): K.new(shade, cc.inputs[i])
    K.new(mix(1.0, src, cc.outputs[0], 'MULTIPLY'), bc)
    al = bsdf.inputs['Alpha']; a = al.links[0].from_socket
    fray = M('SUBTRACT', M('MULTIPLY', a, 2.2), M('MULTIPLY', fine, 1.2), clamp=True)
    lp = N.new('ShaderNodeLightPath')  # hair lets light through: full shadows drew black lines between the strips
    K.new(M('MULTIPLY', fray, M('SUBTRACT', 1.0, M('MULTIPLY', lp.outputs['Is Shadow Ray'], 0.4))), al)
    tan = N.new('ShaderNodeTangent'); tan.direction_type = 'UV_MAP'
    no = bsdf.inputs['Normal']; nrm = no.links[0].from_socket if no.links else N.new('ShaderNodeNewGeometry').outputs['Normal']
    along = V('CROSS_PRODUCT', nrm, tan.outputs[0])
    bent = V('ADD', nrm, V('ADD', scale(along, M('MULTIPLY', M('SUBTRACT', M('ADD', M('MULTIPLY', fine, 0.6), M('MULTIPLY', lock, 0.4)), 0.5), 0.55)), scale(tan.outputs[0], M('MULTIPLY', M('SUBTRACT', fine, 0.5), 0.45))))
    K.new(V('NORMALIZE', bent), no)
    bsdf.inputs['Roughness'].default_value = 0.36; bsdf.inputs['Specular IOR Level'].default_value = 0.5
    bsdf.inputs['Anisotropic'].default_value = 0.7; K.new(tan.outputs[0], bsdf.inputs['Tangent'])  # Cycles only: the shine runs across the strands


def _loose_hairs(ob, count=1300, seed=7):
    """Fine single hairs that follow the strips and lift off a little, so the outline is not a cut edge."""
    from mathutils.bvhtree import BVHTree
    import random
    me = ob.data; m = me.materials[0] if me.materials else None
    if not m or 'rr_hair' not in m or not me.uv_layers or 'rr loose' in ob: return 0
    rnd = random.Random(seed); k = len(me.vertices); up = list(range(k))
    def root(i):
        while up[i] != i: up[i] = up[up[i]]; i = up[i]
        return i
    for e in me.edges: up[root(e.vertices[0])] = root(e.vertices[1])
    uv = np.empty(len(me.loops) * 2, np.float32); me.uv_layers[0].data.foreach_get('uv', uv); uv = uv.reshape(-1, 2)
    co = np.empty(k * 3, np.float32); me.vertices.foreach_get('co', co); co = co.reshape(-1, 3)
    me.calc_loop_triangles(); T = np.empty(len(me.loop_triangles) * 3, int); me.loop_triangles.foreach_get('loops', T); T = T.reshape(-1, 3)
    lv = np.empty(len(me.loops), int); me.loops.foreach_get('vertex_index', lv); I = np.array([root(i) for i in range(k)])
    isl = I[lv[T[:, 0]]]; P = co[lv[T]]; area = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
    names, inv = np.unique(isl, return_inverse=True); inv = inv.ravel(); size = np.bincount(inv, area)
    z = inv.astype(np.float32); fl = np.concatenate([np.concatenate([uv[T[:, j]], z[:, None]], 1) for j in range(3)])
    n = len(T); tree = BVHTree.FromPolygons(fl.tolist(), [(i, i + n, i + 2 * n) for i in range(n)], all_triangles=True)
    mid = co.mean(0); lo = np.full((len(names), 2), 9.0); hi = -lo
    for j in range(3): np.minimum.at(lo, inv, uv[T[:, j]]); np.maximum.at(hi, inv, uv[T[:, j]])
    tex = next((x for x in m.node_tree.nodes if x.type == 'TEX_IMAGE' and x.image and 'BaseMap' in x.image.name), None); px = _pixels(tex.image); H, W = px.shape[:2]
    Vx, F, made = [], [], 0; pick = rnd.choices(range(len(names)), weights=(size + 1e-9).tolist(), k=count * 2)
    for c in pick:
        if made >= count: break
        u = rnd.uniform(lo[c][0], hi[c][0]); pts = []; steps = 14
        for i in range(steps):
            v = hi[c][1] + (lo[c][1] - hi[c][1]) * (i + .5) / steps
            hit = tree.ray_cast(Vector((u, v, c - .4)), Vector((0, 0, 1)), .8)[2]
            if hit is None or px[int(v * H) % H, int(u * W) % W, 3] < .35:
                if len(pts) > 3: break
                pts = []; continue
            q = uv[T[hit]]; A = np.array([[q[0][0], q[1][0], q[2][0]], [q[0][1], q[1][1], q[2][1]], [1, 1, 1]], float)
            try: w = np.linalg.solve(A, (u, v, 1.0))
            except np.linalg.LinAlgError: continue
            p = w @ P[hit]; f = np.cross(P[hit][1] - P[hit][0], P[hit][2] - P[hit][0]); f = f / (np.linalg.norm(f) + 1e-12)
            pts.append((p, f if f @ (p - mid) > 0 else -f))
        if len(pts) < 4: continue
        L = np.array([p for p, _ in pts]); step = np.linalg.norm(np.diff(L, axis=0), axis=1)
        if step.max() > 4 * np.median(step) or step.sum() < .012: continue
        tip = L[-1] - L[-2]; tip = tip / (np.linalg.norm(tip) + 1e-9) * rnd.uniform(.002, .009); L = np.vstack([L, L[-1] + tip])
        nr = np.array([f for _, f in pts] + [pts[-1][1]]); s = np.linspace(0, 1, len(L))[:, None]
        side = np.cross(nr, np.gradient(L, axis=0)); side /= np.linalg.norm(side, axis=1)[:, None] + 1e-9
        reach = min(1.0, step.sum() / .08); lift = rnd.random() ** 2 * .008 * reach + .0004; sway = rnd.gauss(0, .0022) * reach; ph = rnd.uniform(0, 6.3)
        L = L + nr * (lift * s ** 1.3 + .0003) + side * sway * (s ** 1.4 + .35 * s * np.sin(ph + 5 * s))
        t = np.gradient(L, axis=0); t /= np.linalg.norm(t, axis=1)[:, None] + 1e-9; a = np.cross(t, nr); a /= np.linalg.norm(a, axis=1)[:, None] + 1e-9; b = np.cross(t, a)
        r = .000075 * (1.0 - .75 * s); b0 = len(Vx)
        for g in range(3): ang = g * 2.0944; Vx += [tuple(x) for x in L + r * (a * np.cos(ang) + b * np.sin(ang))]
        q = len(L)
        for g in range(3):
            g2 = (g + 1) % 3
            F += [(b0 + g * q + i, b0 + g * q + i + 1, b0 + g2 * q + i + 1, b0 + g2 * q + i) for i in range(q - 1)]
        made += 1
    if not made: return 0
    import bmesh
    h = list(m['rr_hair']); flat = px.reshape(-1, px.shape[-1]); tone = _hair_px(flat[flat[:, 3] > .6][::50], (h[:3], h[3:6], False)).mean(0)
    x = bpy.data.materials.new(m.name + ' loose'); x.use_nodes = True; x['rr_hair'] = [*map(float, tone), *map(float, tone), 1.0]; nt = x.node_tree
    bs = next(q for q in nt.nodes if q.type == 'BSDF_PRINCIPLED'); ge = nt.nodes.new('ShaderNodeNewGeometry'); va = nt.nodes.new('ShaderNodeMapRange'); va.inputs[3].default_value = .6; va.inputs[4].default_value = 1.25
    nt.links.new(ge.outputs['Random Per Island'], va.inputs[0]); cc = nt.nodes.new('ShaderNodeCombineColor')
    for i in range(3): nt.links.new(va.outputs[0], cc.inputs[i])
    mu = nt.nodes.new('ShaderNodeMix'); mu.data_type = 'RGBA'; mu.blend_type = 'MULTIPLY'; mu.inputs['Factor'].default_value = 1; mu.inputs[6].default_value = (*map(float, tone), 1); nt.links.new(cc.outputs[0], mu.inputs[7])
    nt.links.new(mu.outputs[2], bs.inputs['Base Color']); bs.inputs['Roughness'].default_value = .45; bs.inputs['Specular IOR Level'].default_value = .3
    x.diffuse_color = (*map(float, tone), 1)
    y, z0 = np.unravel_index(int(np.where(px[..., 3] > .9, -abs(px[..., 0] - .75), -9).argmax()), (H, W)); spot = ((z0 + .5) / W, (y + .5) / H)  # a solid hair pixel
    me.materials.append(x); slot = len(me.materials) - 1
    bm = bmesh.new(); bm.from_mesh(me); lay = bm.loops.layers.uv.active; nv = [bm.verts.new(c) for c in Vx]
    for f in F:
        q = bm.faces.new([nv[i] for i in f]); q.smooth = True; q.material_index = slot
        for l in q.loops: l[lay].uv = spot
    bm.to_mesh(me); bm.free(); ob['rr loose'] = made
    return made


EYE_IRIS = 0.45  # iris radius / eyeball radius. FACT: the same on every head texture


def _eye_material(name, iris):
    """Eye in one material: iris with fibres and depth, soft white, and a clear wet layer that bulges over the iris."""
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; N, K = nt.nodes, nt.links; M, V, scale, mix, step = _node_kit(nt)
    b = next(n for n in N if n.type == 'BSDF_PRINCIPLED')
    def knob(kind, label, v):
        n = N.new(kind); n.name = 'RR ' + label; n.label = label.capitalize(); n.outputs[0].default_value = v; return n.outputs[0]
    colour = knob('ShaderNodeRGB', 'iris', (*iris, 1)); size = knob('ShaderNodeValue', 'pupil', 0.47); glint = knob('ShaderNodeValue', 'catchlight', 0.6)
    at = N.new('ShaderNodeAttribute'); at.attribute_name = 'rr_ball'; sp = N.new('ShaderNodeSeparateXYZ'); K.new(at.outputs['Vector'], sp.inputs[0]); X, Y, Z = sp.outputs
    r = M('SQRT', M('ADD', M('MULTIPLY', X, X), M('MULTIPLY', Z, Z))); r = M('ADD', r, M('MULTIPLY', M('GREATER_THAN', Y, 0.0), 2.0)); t = M('DIVIDE', r, EYE_IRIS); safe = M('MAXIMUM', r, 0.001)
    ring = lambda k, d: V('ADD', scale(at.outputs['Vector'], M('DIVIDE', k, safe)), V('MULTIPLY', (1.0, 1.0, 1.0), N_xyz(N, K, M('MULTIPLY', t, d))))
    def noise(vec, detail, lo=.3, hi=.7):
        n = N.new('ShaderNodeTexNoise'); n.inputs['Scale'].default_value = 1.0; n.inputs['Detail'].default_value = detail; K.new(vec, n.inputs['Vector']); return step(n.outputs[0], lo, hi)
    fib, wide = noise(ring(11.0, 1.6), 3.0), noise(ring(3.0, 2.2), 2.0)
    light = M('ADD', 0.45, M('ADD', M('MULTIPLY', fib, 0.85), M('MULTIPLY', wide, 0.35)))
    light = M('MULTIPLY', light, M('ADD', 0.75, step(t, 0.35, 0.8, 0.75, 0.0)))  # brighter around the pupil
    light = M('MULTIPLY', light, step(t, 0.74, 1.0, 1.0, 0.12))  # dark outer ring
    light = M('MULTIPLY', light, step(t, M('SUBTRACT', size, .05), M('ADD', size, .05)))  # pupil
    cc = N.new('ShaderNodeCombineColor')
    for i in range(3): K.new(light, cc.inputs[i])
    iris_c = mix(1.0, colour, cc.outputs[0], 'MULTIPLY')
    vo = N.new('ShaderNodeTexVoronoi'); vo.feature = 'DISTANCE_TO_EDGE'; vo.inputs['Scale'].default_value = 5.0
    wob = N.new('ShaderNodeTexNoise'); wob.inputs['Scale'].default_value = 7.0; K.new(at.outputs['Vector'], wob.inputs['Vector']); K.new(V('ADD', at.outputs['Vector'], scale(wob.outputs['Color'], .35)), vo.inputs['Vector'])
    vein = M('MULTIPLY', step(vo.outputs[0], 0.0, 0.035, 1.0, 0.0), step(r, .58, .95, 0.0, 0.42))
    white = mix(step(r, .5, 1.0), (.60, .575, .55, 1), (.40, .27, .235, 1)); white = mix(vein, white, (.36, .07, .05, 1))
    edge = step(t, .93, 1.07); K.new(mix(edge, iris_c, white), b.inputs['Base Color'])
    b.inputs['Roughness'].default_value = .5; b.inputs['Specular IOR Level'].default_value = 0.0  # all shine comes from the clear layer
    K.new(M('MULTIPLY', edge, .25), b.inputs['Subsurface Weight']); b.inputs['Subsurface Scale'].default_value = .002
    def bump(h, dist, k=1.0):
        n = N.new('ShaderNodeBump'); n.inputs['Distance'].default_value = dist; n.inputs['Strength'].default_value = k; K.new(h, n.inputs['Height']); return n.outputs[0]
    e = M('MINIMUM', t, 1.0); dome = M('SUBTRACT', 1.0, M('MULTIPLY', e, e))
    only = M('MULTIPLY', step(t, M('ADD', size, .02), M('ADD', size, .15)), step(t, .8, 1.0, 1.0, 0.0))  # no fibres in the pupil and the white
    K.new(bump(M('SUBTRACT', M('MULTIPLY', M('MULTIPLY', fib, only), .04), dome), .0014), b.inputs['Normal'])  # iris: a shallow bowl, lit on the side away from the light
    clear = bump(M('MULTIPLY', dome, dome), .0011); K.new(clear, b.inputs['Coat Normal'])
    b.inputs['Coat Weight'].default_value = .3;  # a big lamp close by would grey out the pupil at full strength
    m.roughness = m.metallic = 1.0  # solid view: no shine over the pupil
    b.inputs['Coat Roughness'].default_value = .02; b.inputs['Coat IOR'].default_value = 1.376
    # catchlight: a soft window up and to the left, seen in the clear layer, also when no lamp is placed for it
    ge = N.new('ShaderNodeNewGeometry'); tr = N.new('ShaderNodeVectorTransform'); tr.vector_type = 'VECTOR'; tr.convert_from = 'WORLD'; tr.convert_to = 'CAMERA'
    K.new(V('REFLECT', scale(ge.outputs['Incoming'], -1.0), clear), tr.inputs[0]); L = Vector((-.42, .50, -.76)).normalized()
    spot = step(V('DOT_PRODUCT', tr.outputs[0], tuple(L)), .955, .972); K.new(M('MULTIPLY', spot, glint), b.inputs['Emission Strength']); b.inputs['Emission Color'].default_value = (1, .98, .95, 1)
    return m


def N_xyz(N, K, v):
    n = N.new('ShaderNodeCombineXYZ'); K.new(v, n.inputs[0]); K.new(v, n.inputs[1]); return n.outputs[0]


def paint_eyes(m):
    """The eye picture for solid view, from the colours set on the material."""
    N = m.node_tree.nodes; c = np.array(N['RR iris'].outputs[0].default_value[:3]); size = N['RR pupil'].outputs[0].default_value; w = 256
    y, x = (np.mgrid[0:w, 0:w] + .5) / w * 2 - 1; t = np.sqrt(x * x + y * y) / EYE_IRIS; a = np.arctan2(y, x)
    sm = lambda v, lo, hi: (lambda q: q * q * (3 - 2 * q))(np.clip((v - lo) / (hi - lo), 0, 1))
    f = (.95 + .22 * np.sin(a * 23 + 2 * np.sin(a * 7)) + .15 * np.sin(a * 41 + t * 5)) * (1.5 - .75 * sm(t, .35, .8)) * (1 - .88 * sm(t, .74, 1)) * sm(t, size - .05, size + .05)
    e = sm(t, .93, 1.07)[..., None]; g = sm(t * EYE_IRIS, .5, 1)[..., None]
    rgb = np.clip(c * f[..., None], 0, 1) * (1 - e) + (np.array((.60, .575, .55)) * (1 - g) + np.array((.40, .27, .235)) * g) * e
    rgb += .8 * np.exp(-(((x + .13) / .05) ** 2 + ((y - .15) / .05) ** 2) ** 2)[..., None] * min(1, N['RR catchlight'].outputs[0].default_value / .6)
    px = np.ones((w, w, 4), np.float32); px[..., :3] = _srgb(np.clip(rgb, 0, 1)); n = N.get('RR solid')
    if n and n.image and tuple(n.image.size) == (w, w):
        n.image.pixels.foreach_set(px.ravel()); n.image.update()
        if n.image.packed_file: n.image.pack()
    else: _solid_node(m, m.name + ' solid', px, w, w)
    N.active = N['RR solid']


def make_eyes(ob, n=14, paint=None):
    """The game's eyeball is a 73 point ball with a small painted iris. Put a smooth ball in the same place, on the same bone."""
    import bmesh
    me = ob.data; at = me.attributes.get('rr_eye')
    if not at or not me.uv_layers or me.attributes.get('rr_ball'): return None
    hit = np.empty(len(me.vertices), np.float32); at.data.foreach_get('value', hit); hit = hit > .5
    base = next((x for m in me.materials if m and m.use_nodes for x in m.node_tree.nodes if x.type == 'TEX_IMAGE' and x.image and 'BaseMap' in x.image.name), None)
    balls = []
    for s in 'LR':
        g = ob.vertex_groups.get(f'{s}_head01_eye_jnt')
        if not g: return None
        ids = [v.index for v in me.vertices if hit[v.index] and any(q.group == g.index and q.weight > .5 for q in v.groups)]
        if len(ids) < 30: return None
        P = np.array([me.vertices[i].co for i in ids]); keep = np.ones(len(P), bool)
        for _ in range(4):  # ball through the points; strays (tear line and such) drop out
            q = np.linalg.lstsq(np.c_[2 * P[keep], np.ones(keep.sum())], (P[keep] ** 2).sum(1), rcond=None)[0]; c = q[:3]; R = float((q[3] + c @ c) ** .5); d = np.linalg.norm(P - c, axis=1); keep = abs(d - R) < .04 * R
            if keep.sum() < 30: return None
        balls.append((s, g.index, c, R, {ids[i] for i in range(len(ids)) if d[i] < 1.02 * R}))
    iris = None
    if base:  # the painted iris colour
        px = _pixels(base.image); H, W = px.shape[:2]; uv = me.uv_layers[0].data; _, _, c, R, ids = balls[0]
        A = np.array([(*((np.array(me.vertices[l.vertex_index].co) - c) / R), *uv[l.index].uv) for l in me.loops if l.vertex_index in ids]); A = A[A[:, 1] < -.6]
        if len(A) > 5:
            S = np.linalg.lstsq(np.c_[A[:, 0], A[:, 2], np.ones(len(A))], A[:, 3:], rcond=None)[0]; a = np.linspace(0, 6.283, 60)
            q = np.concatenate([np.c_[t * np.cos(a), t * np.sin(a), np.ones(60)] for t in np.linspace(.22, .38, 7)]) @ S
            c3 = _lin_a(px[(q[:, 1] * H).astype(int) % H, (q[:, 0] * W).astype(int) % W, :3]); lum = c3 @ np.array((.2126, .7152, .0722)); top = c3[lum >= np.quantile(lum, .7)].mean(0)
            iris = top * 1.25
    lum = float(iris @ np.array((.2126, .7152, .0722))) if iris is not None else 0
    if lum < .012: iris = np.array((.050, .024, .011))  # painted plain black: very dark brown, so the eye has life
    m = _eye_material(ob.name + ' eyes', [float(x) for x in np.clip(iris, 0, 1)]); m['rr_eye_own'] = [float(x) for x in np.clip(iris, 0, 1)]; me.materials.append(m); slot = len(me.materials) - 1
    slots = dict.fromkeys('LR', slot)
    if paint:  # a mark over the eye: that eye is blind, milky and without a pupil
        px = _pixels(paint)[..., 3]; uv = me.uv_layers[0].data; H, W = px.shape
        for s, _, _, _, ids in balls:
            q = np.array([uv[l.index].uv for l in me.loops if l.vertex_index in ids])
            if px[(q[:, 1] * H).astype(int) % H, (q[:, 0] * W).astype(int) % W].max() > .5:  # the mark covers only the front of the ball
                bad = _eye_material(ob.name + ' blind eye', (.30, .32, .31)); me.materials.append(bad); slots[s] = len(me.materials) - 1
                bad.node_tree.nodes['RR pupil'].outputs[0].default_value = 0.0; bad.node_tree.nodes['RR catchlight'].outputs[0].default_value = .35; paint_eyes(bad)
    bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
    gone = set().union(*(q[4] for q in balls)); ball = bm.verts.layers.float_vector.new('rr_ball'); ey = bm.verts.layers.float.get('rr_eye'); de = bm.verts.layers.deform.verify(); lay = bm.loops.layers.uv.active
    bmesh.ops.delete(bm, geom=[bm.verts[i] for i in gone], context='VERTS')
    for s, g, c, R, _ in balls:
        vs = {}
        def vert(p):  # p on a cube: an even ball without poles, which would pinch the shine
            k = tuple(round(float(x), 5) for x in p)
            if k not in vs:
                w = np.tan(np.array(p) * .7854); w = w / np.linalg.norm(w); v = vs[k] = bm.verts.new(c + w * R); v[ball] = Vector(w); v[de][g] = 1.0
                if ey: v[ey] = 1.0
            return vs[k]
        for ax in range(3):
            for sg in (-1, 1):
                def at_(i, j):
                    p = [0, 0, 0]; p[ax] = sg; p[(ax + 1) % 3] = i / n * 2 - 1; p[(ax + 2) % 3] = j / n * 2 - 1; return vert(p)
                for i in range(n):
                    for j in range(n):
                        q = [at_(i, j), at_(i + 1, j), at_(i + 1, j + 1), at_(i, j + 1)]
                        f = bm.faces.new(q if sg > 0 else q[::-1]); f.smooth = True; f.material_index = slots[s]
                        for l in f.loops: b = l.vert[ball]; l[lay].uv = (b.x * .5 + .5, b.z * .5 + .5)
    bm.to_mesh(me); bm.free(); paint_eyes(m)
    return m


def eye_materials(ao):
    return [m for o in ao.children if o.type == 'MESH' for m in o.data.materials if m and 'rr_eye_own' in m]


def eye_look(ao):
    """What was set on the eyes: (colour or None when it is still the game's, pupil, catchlight)."""
    for m in eye_materials(ao):
        N = m.node_tree.nodes; c = list(N['RR iris'].outputs[0].default_value[:3])
        return (c if max(abs(a - b) for a, b in zip(c, m['rr_eye_own'])) > 1e-4 else None), N['RR pupil'].outputs[0].default_value, N['RR catchlight'].outputs[0].default_value


def set_eyes(ao, colour=None, pupil=None, catchlight=None, own=False):
    for m in eye_materials(ao):
        N = m.node_tree.nodes
        if own: colour = list(m['rr_eye_own'])
        if colour is not None: N['RR iris'].outputs[0].default_value = (*colour[:3], 1)
        if pupil is not None: N['RR pupil'].outputs[0].default_value = pupil
        if catchlight is not None: N['RR catchlight'].outputs[0].default_value = catchlight
        paint_eyes(m)


def skin_materials(ao):
    return [m for m in dict.fromkeys(m for o in ao.children if o.type == 'MESH' for m in o.data.materials) if m and m.use_nodes and 'RR skin detail' in m.node_tree.nodes]


def skin_look(ao):
    for m in skin_materials(ao): return tuple(m.node_tree.nodes[n].outputs[0].default_value for n in ('RR skin detail', 'RR skin shine'))


def set_skin(ao, detail=None, shine=None):
    """Head and body together, or the neck would not match."""
    for m in skin_materials(ao):
        for n, v in (('RR skin detail', detail), ('RR skin shine', shine)):
            if v is not None: m.node_tree.nodes[n].outputs[0].default_value = v


def dye_materials(ao):
    return [m for m in dict.fromkeys(m for o in ao.children if o.type == 'MESH' for m in o.data.materials) if m and m.use_nodes and 'RR skin colour' in m.node_tree.nodes]


def skin_colour(ao):
    """(skin colour, strength of the tattoos or None when it has none). None: imported with an older add-on."""
    N = [m.node_tree.nodes for m in dye_materials(ao)]
    if N: return tuple(N[0]['RR skin colour'].outputs[0].default_value[:3]), next((n['RR tattoo strength'].outputs[0].default_value for n in N if 'RR tattoo strength' in n), None)


_REPAINT = set()


def _repaint():
    for name in list(_REPAINT):
        _REPAINT.discard(name); m = bpy.data.materials.get(name)
        if m:
            try: _paint_solid(m)
            except Exception: traceback.print_exc()


def face_paint(ao):
    """Strength of marks and makeup, or None when the character has none."""
    return next((m.node_tree.nodes['RR face paint strength'].outputs[0].default_value for m in dye_materials(ao) if 'RR face paint strength' in m.node_tree.nodes), None)


def set_skin_colour(ao, colour=None, tattoo=None, now=False, paint=None):
    """Head and body together. The picture for solid view follows a moment later, so dragging a colour stays smooth."""
    for m in dye_materials(ao):
        N = m.node_tree.nodes
        if colour is not None: N['RR skin colour'].outputs[0].default_value = (*colour[:3], 1)
        if tattoo is not None and 'RR tattoo strength' in N: N['RR tattoo strength'].outputs[0].default_value = tattoo
        if paint is not None and 'RR face paint strength' in N: N['RR face paint strength'].outputs[0].default_value = paint
        _REPAINT.add(m.name)
    if now: _repaint(); return
    if bpy.app.timers.is_registered(_repaint): bpy.app.timers.unregister(_repaint)
    bpy.app.timers.register(_repaint, first_interval=0.4)


def _lashes(meshes):
    """Eyelashes share the brow material but come without a texture layout, and their vertex colour is black."""
    for ob in meshes:
        me = ob.data
        if 'lash' not in ob.name.lower() or me.uv_layers or not me.materials or not me.materials[0]: continue
        m = me.materials[0]; k = next((x for x in m.node_tree.nodes if x.type == 'TEX_IMAGE' and x.image), None)
        if not k: continue
        a = _pixels(k.image)[..., 3]; y, x = np.unravel_index(int(a.argmax()), a.shape)
        lay = me.uv_layers.new(name='UV0'); lay.data.foreach_set('uv', np.tile(((x + 0.5) / a.shape[1], (y + 0.5) / a.shape[0]), len(me.loops)))
        c = m.copy(); c.name = m.name + ' lashes'; me.materials[0] = c
        b = next(q for q in c.node_tree.nodes if q.type == 'BSDF_PRINCIPLED')
        for s in ('Base Color', 'Alpha'):
            for l in list(b.inputs[s].links): c.node_tree.links.remove(l)
        b.inputs['Base Color'].default_value = (0.004, 0.004, 0.004, 1); b.inputs['Alpha'].default_value = 1.0; b.inputs['Roughness'].default_value = 0.7; b.inputs['Specular IOR Level'].default_value = 0.05
        c['rr_hair'] = [0.004] * 6 + [1.0]


def make_mat(d, md, tag):
    """One game material. md['how'] says how the game reads each picture: colour or plain numbers, repeating or not."""
    for k, how in (md.get('how') or {}).items():
        if im := load_img(d, md['tex'][k]):
            im['rr_how'] = how
            if how.startswith('L'): im.colorspace_settings.name = 'Non-Color'
    m = _make_mat(d, md, tag)
    for n in m.node_tree.nodes:
        edge = n.image.get('rr_how', '')[1:] if n.type == 'TEX_IMAGE' and n.image else ''
        if edge: n.extension = {'C': 'EXTEND', 'M': 'MIRROR'}[edge]
    return m


def _make_mat(d, md, tag):
    name = f'{tag}_{md["name"]}'
    old = bpy.data.materials.get(name)
    if old and old.get('rr_src') == d: return old  # same export: share it; a newer export gets a fresh material
    m = bpy.data.materials.new(name); m.use_nodes = True; m['rr_src'] = d
    nt = m.node_tree; bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    if 'Road_Terrain_Blend' in md.get('shader', '') and not md.get('terrain') and md['tex'].get('_SplatMap'):  # sand strips laid out like the ground itself
        one = lambda k, v: md.get('num', {}).get(k, v)  # the plain numbers count; the colour entries of the same name are leftovers
        md = dict(md, terrain={'layers': [md['tex'].get(f'_Layer{i}BaseMap') for i in range(5)], 'splat': md['tex']['_SplatMap'], 'world': one('_SplatMapWorldSize', 3840),
                               'origin': [-one('_SplatMapWorldSize', 3840) / 2] * 2, 'tiling': [one(f'_Layer{i}Tiling', 512) for i in range(5)]})
    if md.get('terrain'): return make_terrain(d, md, m, nt, bsdf)
    t = md['tex']
    base = t.get('_BaseMap') or t.get('_MainTex') or t.get('_BaseColorMap') or t.get('_BASE_COLOR_MAP')
    col = md.get('col', {})
    known = md.get('shader') or ''  # materials keep settings of shaders they used before: go by the shader where it is known
    if '_MainColor' in col and '_DiskColor' in col and (not known or 'Vehicle_Paint' in known):  # Rob Run car paint (skin = these colours)
        return car_paint(d, md, m)
    shader = md.get('shader') or ''
    if '_FrontGlassColor' in col and '_BackGlassColor' in col and (not known or 'Vehicle_Glass' in known): return car_glass(md, m)
    if kind := surface_kind(md): return game_surface(d, md, m, kind)
    if kind := other_kind(md): return other_surface(d, md, m, kind)
    if 'FaceMask_Glass' in shader and md.get('num'):  # visors and lenses: picture x colour, both with their own transparency
        M, V, scale, mix, step = _node_kit(nt); c = col.get('_Color') or (1, 1, 1, 1); L = nt.links.new
        if n := _picture(nt, d, base, _uv(nt, 'UV0')):
            L(mix(1.0, n.outputs['Color'], srgb_lin(c), 'MULTIPLY'), bsdf.inputs['Base Color']); L(M('MULTIPLY', n.outputs['Alpha'], c[3]), bsdf.inputs['Alpha'])
        else: bsdf.inputs['Base Color'].default_value = srgb_lin(c); bsdf.inputs['Alpha'].default_value = c[3]
        bsdf.inputs['Metallic'].default_value = md['num'].get('_Metallic', 0); bsdf.inputs['Roughness'].default_value = 1 - md['num'].get('_Smothness', .9)
        if hasattr(m, 'surface_render_method'): m.surface_render_method = 'BLENDED'
        _tidy(nt); return m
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
    if md.get('character') and base and '_HairColorR' in col and (im := load_img(d, base)):
        return _hair(d, md, m, nt, bsdf, im)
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
              'Kefir_Decor_Decal', 'Kefir_Decor_TrafficLights')
    SEE_THROUGH = ('Kefir_Decor_Bush', 'Kefir_Decor_WindAnimated', 'Tile_GradientPaint', 'Kefir_Decor_Decal', 'Kefir_VFX',
                   'Kefir/Grass')  # FACT 12-20: grass cards rendered as black squares without their alpha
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
    nrm = t.get('_BumpMap') or t.get('_NormalMap') or t.get('_BUMP_MAP')
    if nrm: _bumps(d, md, nt, bsdf, nrm)
    msk = t.get('_MaskMap')
    if msk and (im := load_img(d, msk)):
        im.colorspace_settings.name = 'Non-Color'
        n = nt.nodes.new('ShaderNodeTexImage'); n.image = im; n.location = (-800, 0)
        sp = nt.nodes.new('ShaderNodeSeparateColor'); sp.location = (-500, 0)
        inv = nt.nodes.new('ShaderNodeMath'); inv.operation = 'SUBTRACT'; inv.inputs[0].default_value = 1; inv.location = (-300, 0)
        nt.links.new(n.outputs['Color'], sp.inputs['Color'])
        nt.links.new(sp.outputs[0], bsdf.inputs['Metallic'])
        smooth = sp.outputs[2] if '_MAS' in msk and not shader else sp.outputs[1]  # _MSA = metal/smooth/AO, _MAS = metal/AO/smooth
        nt.links.new(smooth, inv.inputs[1])
        if '_SSSMap' in t or '_Skin' in msk:  # skin + eyes: game uses a matcap glint, not real mirror reflections
            inv.use_clamp = True; mr = nt.nodes.new('ShaderNodeMapRange'); mr.location = (-150, 0)
            mr.inputs['To Min'].default_value = 0.4; nt.links.new(inv.outputs[0], mr.inputs['Value'])
            nt.links.new(mr.outputs['Result'], bsdf.inputs['Roughness'])
            for k in ('Specular IOR Level',):
                if k in bsdf.inputs: bsdf.inputs[k].default_value = 0.3
        else:
            nt.links.new(inv.outputs[0], bsdf.inputs['Roughness'])
    if 'glass' in md['name'].lower() and not shader or 'Aim_Glass' in shader:  # no shader info (older exports, vehicles): guess by name
        bsdf.inputs['Transmission Weight'].default_value = 1.0; bsdf.inputs['Roughness'].default_value = 0.05
    _tile(nt, md)
    if is_foliage(shader, md['name']): foliage_shading(m)
    return m


def _tile(nt, md):
    """Texture scale and offset. The game reads every map of a surface with the base map's numbers; effects have their own per map."""
    st = md.get('st') or {}
    v = next((st[k] for k in ('_BaseMap', '_MainTex', '_BaseColorMap') if k in st), None)
    if not v: return
    uv = nt.nodes.new('ShaderNodeUVMap'); uv.location = (-1400, 0)
    mp = nt.nodes.new('ShaderNodeMapping'); mp.location = (-1200, 0); mp.label = 'Texture scale'
    mp.inputs['Scale'].default_value = (v[0], v[1], 1); mp.inputs['Location'].default_value = (v[2], v[3], 0)
    nt.links.new(uv.outputs[0], mp.inputs[0])
    for n in nt.nodes:
        if n.type == 'TEX_IMAGE' and not n.inputs[0].links: nt.links.new(mp.outputs[0], n.inputs[0])


PLANT_WORDS = ('agave', 'yucca', 'palm', 'cactus', 'bush', 'tree', 'grass', 'flower', 'cypress', 'leaf', 'leaves',
               'fern', 'plant', 'acacia', 'vine', 'ivy', 'hedge')


def is_foliage(shader, name):
    low = name.lower()
    if 'bark' in low: return False
    return ('Kefir_Decor_Bush' in shader or 'Kefir/Grass' in shader
            or ('WindAnimated' in shader and any(w in low for w in PLANT_WORDS)))


def foliage_shading(m):
    """Game foliage is lit from both sides; in Cycles leaf undersides went black, most of all with sky light off.
    Mix a translucent BSDF (same leaf colour) under the principled one, so leaves glow when lit from behind."""
    nt = m.node_tree
    if any(n.get('rr_foliage') for n in nt.nodes): return
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    out = next(n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL')
    tr = nt.nodes.new('ShaderNodeBsdfTranslucent'); tr.location = (bsdf.location.x, bsdf.location.y - 650)
    mix = nt.nodes.new('ShaderNodeMixShader'); mix.location = (bsdf.location.x + 300, bsdf.location.y); mix['rr_foliage'] = 1
    mix.inputs['Fac'].default_value = 0.3; mix.label = 'Leaf translucency'
    bl = bsdf.inputs['Base Color'].links
    if bl: nt.links.new(bl[0].from_socket, tr.inputs['Color'])
    else: tr.inputs['Color'].default_value = bsdf.inputs['Base Color'].default_value
    if bsdf.inputs['Normal'].links: nt.links.new(bsdf.inputs['Normal'].links[0].from_socket, tr.inputs['Normal'])
    nt.links.new(bsdf.outputs[0], mix.inputs[1]); nt.links.new(tr.outputs[0], mix.inputs[2])
    al = bsdf.inputs['Alpha'].links
    if al:  # keep the cut-out: transparent where the leaf texture is empty
        tp = nt.nodes.new('ShaderNodeBsdfTransparent'); tp.location = (mix.location.x, mix.location.y - 250)
        cut = nt.nodes.new('ShaderNodeMixShader'); cut.location = (mix.location.x + 250, mix.location.y)
        nt.links.new(al[0].from_socket, cut.inputs['Fac'])
        nt.links.new(tp.outputs[0], cut.inputs[1]); nt.links.new(mix.outputs[0], cut.inputs[2])
        nt.links.new(cut.outputs[0], out.inputs['Surface'])
    else:
        nt.links.new(mix.outputs[0], out.inputs['Surface'])


def flip_against_normals(me):
    """Rob Run foliage cards carry 'puffy' normals from the bush centre; about half the cards face the other way.
    Cycles shades a face whose normals point behind it black, so flip faces whose corner normals all disagree."""
    if not me.has_custom_normals or not len(me.polygons): return 0
    cn = np.empty(len(me.loops) * 3); me.corner_normals.foreach_get('vector', cn); cn = cn.reshape(-1, 3)
    fn = np.empty(len(me.polygons) * 3); me.polygons.foreach_get('normal', fn); fn = fn.reshape(-1, 3)
    lt = np.empty(len(me.polygons), int); me.polygons.foreach_get('loop_total', lt)
    ls = np.empty(len(me.polygons), int); me.polygons.foreach_get('loop_start', ls)
    pi = np.repeat(np.arange(len(lt)), lt)
    neg = (cn * fn[pi]).sum(1) < 0
    allneg = np.logical_and.reduceat(neg, ls) if len(ls) else neg[:0]
    flip = np.nonzero(allneg)[0]
    if not len(flip): return 0
    vi = np.empty(len(me.loops), int); me.loops.foreach_get('vertex_index', vi)
    key = {(int(pi[l]), int(vi[l])): tuple(cn[l]) for l in range(len(vi))}
    import bmesh
    bm = bmesh.new(); bm.from_mesh(me); bm.faces.ensure_lookup_table()
    for i in flip: bm.faces[int(i)].normal_flip()
    bm.to_mesh(me); bm.free()
    vi = np.empty(len(me.loops), int); me.loops.foreach_get('vertex_index', vi)
    me.normals_split_custom_set([key[(int(p), int(v))] for p, v in zip(pi, vi)])
    return len(flip)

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
                if k in c: c[k] = list(hair[k]) if hair and k in hair else [0.25, 0.18, 0.15, 1.0]  # what the game gives its own brows


def build(d, tag):
    J = json.load(open(os.path.join(d, 'scene.json')))
    _brow_colours(J.get('mats', {}))
    if 'character' in J:
        for x in J.get('mats', {}).values(): x['character'] = True
    nodes = J['nodes']; byid = {n['id']: i for i, n in enumerate(nodes)}
    W = []
    for n in nodes:
        m = trs(n); W.append(m if n['parent'] < 0 else W[n['parent']] @ m)
    col = bpy.data.collections.new(tag); bpy.context.scene.collection.children.link(col)
    root = None  # no wrapper empty (Ilm's rule): objects sit loose in their collection
    out = {'col': col, 'W': W, 'nodes': nodes, 'skin': J.get('skin'), 'tattoo': {k: os.path.join(d, f) for k, f in (J.get('tattoo') or {}).items()},
           'face': {k: os.path.join(d, f) if isinstance(f, str) else f for k, f in (J.get('face') or {}).items()}}
    import re
    dropped = {'lower LOD name': 0, 'first-person / stencil copy': 0, 'mirrored reflection copy': 0, 'lamp glow or ground shadow card': 0, 'helper copy (underwater glass, shadow or minimap shape)': 0}
    helper = re.compile(r'Glass_Underwater|Shadowcaster|^MapLayer')  # drawn by the game in special cases only
    lone = all(helper.search(m or '') for n in nodes if 'mesh' in n for m in n.get('mats', []))
    for i, n in enumerate(nodes):
        if 'mesh' not in n: continue
        if re.search(r'_lod[1-9]$', n['name'], re.I): dropped['lower LOD name'] += 1; continue  # keep the best LOD only
        if 'DoubleRenderer' in n['name']: dropped['mirrored reflection copy'] += 1; continue  # Rob Run SSR helper, drawn flipped under the car
        mn = [m or '' for m in n.get('mats', [])]
        if mn and all(('FPV' in m or 'Stencil' in m) for m in mn): dropped['first-person / stencil copy'] += 1; continue
        if mn and all(any(k in (J['mats'].get(m) or {}).get('shader', '') for k in ('Vehicle_Lamp', 'Vehicle_BlobShadow')) for m in mn):
            dropped['lamp glow or ground shadow card'] += 1; continue
        if mn and not lone and all(helper.search(m) for m in mn): dropped['helper copy (underwater glass, shadow or minimap shape)'] += 1; continue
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
        want = set().union(*(mesh_layers(J['mats'][m]) for m in mn if m in J['mats'])) if mn else set()
        if 'num' not in next((J['mats'][m] for m in mn if m in J['mats']), {}): want = {'UV1', 'UV2', 'UV3', 'VC'}  # exports from before 0.8
        if J.get('tattoo'): want.add('UV2')
        if 'uv1' in A.files and 'UV1' in want:  # car cabin and scratches
            lay1 = me.uv_layers.new(name='UV1')
            li1 = np.zeros(len(me.loops), int); me.loops.foreach_get('vertex_index', li1)
            lay1.data.foreach_set('uv', A['uv1'][li1].ravel())
        if 'uv2' in A.files and 'UV2' in want:  # tattoos, glow, dirt
            lay2 = me.uv_layers.new(name='UV2')
            li2 = np.zeros(len(me.loops), int); me.loops.foreach_get('vertex_index', li2)
            lay2.data.foreach_set('uv', A['uv2'][li2].ravel())
        for q in ('4', '5'):  # more road layers
            if 'uv' + q in A.files and 'UV' + q in want:
                lx = me.uv_layers.new(name='UV' + q); lix = np.empty(len(me.loops), np.int64); me.loops.foreach_get('vertex_index', lix); lx.data.foreach_set('uv', A['uv' + q][lix].ravel())
        if 'uv3' in A.files and 'UV3' in want:  # car print (livery) UVs: Kefir_Vehicle_Paint reads the print on UV3
            lay3 = me.uv_layers.new(name='UV3')
            li3 = np.zeros(len(me.loops), int); me.loops.foreach_get('vertex_index', li3)
            lay3.data.foreach_set('uv', A['uv3'][li3].ravel())
        if 'vc' in A.files and 'VC' in want:  # paint zones and second layers (raw values, no colour management)
            ca = me.color_attributes.new('VC', 'FLOAT_COLOR', 'POINT')
            ca.data.foreach_set('color', (A['vc'].astype(np.float32) / 255).ravel())
        elif 'VC' in want and len(v):  # the game reads white where a mesh has no colours
            me.color_attributes.new('VC', 'FLOAT_COLOR', 'POINT').data.foreach_set('color', np.ones(len(v) * 4, np.float32))
        me.polygons.foreach_set('material_index', fmat)
        if 'n' in A.files:
            nn = A['n'].astype(np.float64) @ C3.T
            me.normals_split_custom_set_from_vertices(nn.tolist())
            try: flip_against_normals(me)
            except Exception: traceback.print_exc()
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
            game = np.empty(len(ob.data.loops) * 3, np.float32); ob.data.corner_normals.foreach_get('vector', game)
            ob.data.attributes.new('rr_n', 'FLOAT_VECTOR', 'CORNER').data.foreach_set('vector', game)
            bm = bmesh.new(); bm.from_mesh(ob.data)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
            _hard_edges(bm)
            # pairs of triangles back to quads: smoothing plain triangles for the render pulled colour edges into zigzags
            bmesh.ops.join_triangles(bm, faces=bm.faces[:], cmp_seam=False, cmp_sharp=True, cmp_uvs=True, cmp_vcols=False, cmp_materials=True,
                                     angle_face_threshold=0.7, angle_shape_threshold=1.05)
            bm.to_mesh(ob.data); bm.free()
            # stored normals differ per piece: they made lighting steps at seams
            if 'custom_normal' in ob.data.attributes:
                ob.data.attributes.remove(ob.data.attributes['custom_normal'])
            elif ob.data.has_custom_normals:
                with bpy.context.temp_override(object=ob): bpy.ops.mesh.customdata_custom_splitnormals_clear()
        if 'head' not in ob.name.lower():  # faces keep their shape; bodies get rounder joints
            cs = ob.modifiers.new('RR smooth', 'CORRECTIVE_SMOOTH')  # rounds elbows and knees
            cs.rest_source = 'ORCO'; cs.smooth_type = 'LENGTH_WEIGHTED'; cs.iterations = 6
            cs.factor = 0.5; cs.use_only_smooth = False  # only what a bend changes: True melted clothes and dragged their texture into waves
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
    try: join_neck([ob for ob, *_ in sk])
    except Exception: traceback.print_exc()
    unify_skin([ob for ob, *_ in sk], info.get('skin'), info.get('tattoo'), info.get('face'))
    polish_skin([ob for ob, *_ in sk], [ob for ob, _ in info.get('attach', [])])
    parts = [ob for ob, *_ in sk] + [ob for ob, _ in info.get('attach', [])]
    face = info.get('face') or {}; blind = load_img(*os.path.split(face['paint'])) if face.get('blind') else None
    for ob in parts: ob['rr part'] = 1  # an outfit swap replaces these and leaves the user's own objects alone
    try: _lashes(parts)
    except Exception: traceback.print_exc()
    for ob in parts:
        try:
            if ob.type != 'MESH': continue
            if 'head' in ob.name.lower() and ob.data.attributes.get('rr_eye'): make_eyes(ob, paint=blind)
            elif 'hair' in ob.name.lower(): _loose_hairs(ob)
        except Exception: traceback.print_exc()
    for m in {m for ob in parts if ob.type == 'MESH' for m in ob.data.materials if m and m.use_nodes}:  # the picture solid view shows
        N = m.node_tree.nodes; n = N.get('RR solid')
        t = next((x for x in N if x.type == 'TEX_IMAGE' and x.image and 'BaseMap' in x.image.name), None)
        if n: N.active = n; _paint_solid(m)
        elif t and 'rr_hair' in m:
            try:
                h = list(m['rr_hair']); px = _pixels(t.image).copy()
                px[..., :3] = _srgb(np.clip(_hair_px(px, (h[:3], h[3:6], h[6] > 0.5)), 0, 1)); _solid_node(m, m.name + ' solid', px, *t.image.size)
            except Exception: traceback.print_exc()
        elif t: N.active = t
    for ob in parts:  # solid view reads the active layout, materials the render one
        lay = ob.type == 'MESH' and ob.data.uv_layers.get('RR solid')
        if lay: ob.data.uv_layers.active = lay; ob.data.uv_layers['UV0'].active_render = True
    tidy_bones(ao)
    # the game turns the forearm twist bones with the hand; do the same here
    for side in 'RL':
        tw, hand = f'{side}_armTwist_jnt', f'{side}_arm_3_jnt'
        if tw in ao.pose.bones and hand in ao.pose.bones:
            c = ao.pose.bones[tw].constraints.new('COPY_ROTATION'); c.name = 'RR twist'
            c.target, c.subtarget = ao, hand
            c.use_x, c.use_y, c.use_z = True, False, False
            c.owner_space = c.target_space = 'LOCAL'; c.mix_mode = 'ADD'; c.influence = 0.6
    # solid view outlines every object: that drew a dark line where the head meets the body
    for scr in bpy.data.screens:
        for area in scr.areas:
            for sp in area.spaces:
                if sp.type == 'VIEW_3D': sp.shading.show_object_outline = False
    return ao



def untwist(own, hand):
    """The rig turns the forearm twist bone 60% with the hand. The game clip already holds that turn: take it out, or it counts twice."""
    e = own.to_euler('XYZ'); e.x -= 0.6 * hand.to_euler('XYZ').x
    M = e.to_matrix().to_4x4(); M.translation = own.translation; return M


def clip_poses(info, A):
    """Each frame of a game clip as {bone name: matrix in the rig's space}."""
    nodes, bw = info['nodes'], info['bw']
    tracks = {int(k): v for k, v in A['tracks'].items()}
    up, rest_local, order, done = {}, {}, [], set()
    for k in bw:
        p = nodes[k]['parent']
        while p >= 0 and p not in bw: p = nodes[p]['parent']
        up[k] = p; rest_local[k] = (bw[p].inverted() @ bw[k]) if p >= 0 else bw[k]
    def add(k):
        if k in done: return
        done.add(k)
        if up[k] >= 0: add(up[k])
        order.append(k)
    for k in bw: add(k)
    for f in range(A['frames']):
        world, out = {}, {}
        for k in order:
            L = rest_local[k]
            if k in tracks:
                pp, rr, ss = tracks[k][f]; lo, ro, so = L.decompose()
                L = Matrix.LocRotScale(Vector(pp) if pp else lo, Quaternion((rr[3], rr[0], rr[1], rr[2])) if rr else ro, Vector(ss) if ss else so)
            world[k] = world[up[k]] @ L if up[k] >= 0 else L
            M = u2b(world[k]); out[nodes[k]['name']] = Matrix.LocRotScale(M.to_translation(), M.to_quaternion(), Vector((1, 1, 1)))
        yield out


def clip_range(A):
    if A['frames'] > 1:  # a single chosen frame leaves the scene's range alone
        sc = bpy.context.scene; sc.render.fps = A['fps']; sc.frame_start = 1; sc.frame_end = A['frames']


def animate(info, ao, A):
    """key the game clip onto the rig (pose bone basis per frame)"""
    clip_range(A); ao.animation_data_create()
    act = bpy.data.actions.new(A['name']); ao.animation_data.action = act
    for f, G in enumerate(clip_poses(info, A)):
        B = {}
        for b in ao.data.bones:
            if b.name not in G: continue
            p = b.parent; Mp = (G.get(p.name) or p.matrix_local) if p else None
            B[b.name] = (p.matrix_local.inverted() @ b.matrix_local).inverted() @ Mp.inverted() @ G[b.name] if p else b.matrix_local.inverted() @ G[b.name]
        for s in 'RL':
            tw = ao.pose.bones.get(s + '_armTwist_jnt')
            if tw and tw.name in B and 'RR twist' in tw.constraints: B[tw.name] = untwist(B[tw.name], B[s + '_arm_3_jnt'])
        for n, M in B.items():
            pb = ao.pose.bones[n]; pb.rotation_mode = 'QUATERNION'; pb.matrix_basis = M
            if A['frames'] > 1:
                pb.keyframe_insert('location', frame=f + 1); pb.keyframe_insert('rotation_quaternion', frame=f + 1)
    return act


def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rim(me):
    """vertices on open edges"""
    n = {}
    for p in me.polygons:
        for k in p.edge_keys: n[k] = n.get(k, 0) + 1
    return {v for k, c in n.items() if c == 1 for v in k}


def _hard_edges(bm, angle=0.7):
    """Edges the game shades hard (collars, pouches, badges) stay crisp when the mesh is subdivided for the render."""
    n = bm.loops.layers.float_vector['rr_n']; crease = bm.edges.layers.float.get('crease_edge') or bm.edges.layers.float.new('crease_edge')
    for e in bm.edges:
        if len(e.link_loops) != 2: continue
        a, b = e.link_loops; a2, b2 = a.link_loop_next, b.link_loop_next
        if a.vert is b.vert: pairs = ((a, b), (a2, b2))
        else: pairs = ((a, b2), (a2, b))
        if all(x[n].angle(y[n], 0) > angle for x, y in pairs): e.smooth = False; e[crease] = 0.7
    bm.loops.layers.float_vector.remove(n)


def _weights(o, v):
    nm = {g.index: g.name for g in o.vertex_groups}
    return {nm[g.group]: g.weight for g in v.groups if g.group in nm and g.weight > 0 and not nm[g.group].startswith('RR')}


def _fix_mouth(o):
    """FACT: heads 1, 5, 6, 7 and 8 have the inside of the mouth partly on the neck bone (up to 49%): it stayed behind and
    showed through the lips when the head turned. Hand that share to the head bone."""
    ao = o.parent; B = ao.data.bones if ao and ao.type == 'ARMATURE' else {}
    lip, neck, head = (B.get(n) for n in ('M_lipsDn_jnt', 'M_neck_jnt', 'M_head_1_jnt'))
    a, b = o.vertex_groups.get('M_neck_jnt'), o.vertex_groups.get('M_head_1_jnt')
    if not (lip and neck and head and a and b): return
    M = ao.matrix_world.inverted() @ o.matrix_world; front = (lip.head_local.y + head.head_local.y) / 2
    for v in o.data.vertices:
        w = next((g.weight for g in v.groups if g.group == a.index), 0); p = M @ v.co
        if w > 0 and p.z > lip.head_local.z - 0.02 and p.y < front: a.remove([v.index]); b.add([v.index], w, 'ADD')


def _weld_seams(o):
    """Heads come split along texture seams. Weld those, but never lips or eyelids (they touch, yet move apart)."""
    import bmesh
    me = o.data; spot = {}; vn = {}
    for p in me.polygons:
        for v in p.vertices: vn[v] = vn.get(v, Vector()) + p.normal * p.area
    for v in vn: spot.setdefault(tuple(round(c, 5) for c in me.vertices[v].co), []).append(v)
    into = {}
    for g in spot.values():
        for k, a in enumerate(g):
            if a in into: continue
            wa = _weights(o, me.vertices[a])
            if any(k in n for n in wa for k in ('lips', 'eye', 'tongue', 'jaw')): continue
            for b in g[k + 1:]:
                wb = _weights(o, me.vertices[b])
                if b not in into and vn[a].angle(vn[b], 3) < 0.8 and sum(abs(wa.get(n, 0) - wb.get(n, 0)) for n in {*wa, *wb}) < 0.1: into[b] = a
    bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
    bmesh.ops.weld_verts(bm, targetmap={bm.verts[b]: bm.verts[a] for b, a in into.items()})
    bm.to_mesh(me); bm.free()
    if 'custom_normal' in me.attributes: me.attributes.remove(me.attributes['custom_normal'])
    me.shade_smooth()


def _neck_nodes():
    """Last modifier: the normals were worked out with the neighbour's first faces in place; keep them, drop the faces."""
    g = bpy.data.node_groups.get('RR neck')
    if g: return g
    g = bpy.data.node_groups.new('RR neck', 'GeometryNodeTree'); N, K = g.nodes, g.links
    try:
        sn = N.new('GeometryNodeSetMeshNormal')  # Blender 4.5 and newer
        sn.mode = 'FREE'; sn.domain = 'POINT'
    except Exception:
        bpy.data.node_groups.remove(g); return None
    g.is_modifier = True
    for io in ('INPUT', 'OUTPUT'): g.interface.new_socket('Geometry', in_out=io, socket_type='NodeSocketGeometry')
    a, z = N.new('NodeGroupInput'), N.new('NodeGroupOutput')
    st = N.new('GeometryNodeStoreNamedAttribute'); st.data_type = 'FLOAT_VECTOR'; st.domain = 'POINT'; st.inputs['Name'].default_value = 'rr_normal'
    nn = N.new('GeometryNodeInputNormal')
    def named(tp, name):
        n = N.new('GeometryNodeInputNamedAttribute'); n.data_type = tp; n.inputs['Name'].default_value = name; return n.outputs['Attribute']
    de = N.new('GeometryNodeDeleteGeometry'); de.domain = 'FACE'
    K.new(a.outputs[0], st.inputs['Geometry']); K.new(nn.outputs[0], next(x for x in st.inputs if x.type == 'VECTOR' and x.enabled))
    K.new(st.outputs[0], de.inputs['Geometry']); K.new(named('BOOLEAN', 'rr_ghost'), de.inputs['Selection'])
    K.new(de.outputs[0], sn.inputs[0]); K.new(named('FLOAT_VECTOR', 'rr_normal'), next(x for x in sn.inputs if x.type == 'VECTOR' and x.enabled))
    K.new(sn.outputs[0], z.inputs[0])
    for i, n in enumerate((a, nn, st, de, sn, z)): n.location = (i * 220, 0)
    return g


def join_neck(meshes, tol=0.003, reach=0.045):
    """Head and body are separate meshes that meet at the neck. Give both edges the same place, weights and shading, and
    mark the skin around the join ('rr_neck', 1 at the join) so the materials can agree there: no line at the neck, in any
    pose. 'rr_eye' marks the eyeballs, which are not skin. Returns the number of joined points."""
    from mathutils import kdtree
    import bmesh, heapq
    cards = ('brow', 'lash', 'beard', 'hair')
    use = [o for o in meshes if o.type == 'MESH' and not any(k in o.name.lower() for k in cards)]
    heads = [o for o in use if 'head' in o.name.lower()]; bodies = [o for o in use if o not in heads]
    for o in heads:
        _fix_mouth(o); _weld_seams(o)
        eye = {g.index for g in o.vertex_groups if 'eye_jnt' in g.name}
        at = o.data.attributes.new('rr_eye', 'FLOAT', 'POINT')
        for v in o.data.vertices: at.data[v.index].value = float(sum(g.weight for g in v.groups if g.group in eye) > 0.5)
    pts = [(o, i) for o in heads for i in _rim(o.data)]
    if not pts or not bodies: return 0
    W = lambda o, i: o.matrix_world @ o.data.vertices[i].co
    kd = kdtree.KDTree(len(pts))
    for k, (o, i) in enumerate(pts): kd.insert(W(o, i), k)
    kd.balance()
    vn = {}
    for o in use:
        R = o.matrix_world.to_3x3().normalized(); vn[o] = {}
        for p in o.data.polygons:
            for v in p.vertices: vn[o][v] = vn[o].get(v, Vector()) + R @ p.normal * p.area
    pairs = {}  # (head, body) -> {head vertex: body vertex}
    for b in bodies:
        iw = b.matrix_world.inverted()
        for i in _rim(b.data):
            co, k, d = kd.find(W(b, i)); h, hv = pts[k]
            if d > tol or vn[h][hv].dot(vn[b].get(i, Vector())) <= 0 or hv in pairs.get((h, b), {}): continue  # < 0: inside layer of a collar
            pairs.setdefault((h, b), {})[hv] = i
            b.data.vertices[i].co = iw @ co
            for g in list(b.data.vertices[i].groups):
                if not b.vertex_groups[g.group].name.startswith('RR'): b.vertex_groups[g.group].remove([i])
            for n, w in _weights(h, h.data.vertices[hv]).items(): (b.vertex_groups.get(n) or b.vertex_groups.new(name=n)).add([i], w, 'REPLACE')
    if not pairs: return 0
    nodes = _neck_nodes(); seam = {}; ghosts = {}
    for (h, b), m in pairs.items():
        seam.setdefault(h, set()).update(m); seam.setdefault(b, set()).update(m.values())
        for src, dst, mp in ((b, h, {y: x for x, y in m.items()}), (h, b, m)):
            M = dst.matrix_world.inverted() @ src.matrix_world; me = src.data
            faces = [tuple(p.vertices) for p in me.polygons if any(v in mp for v in p.vertices)]
            extra = {v: (M @ me.vertices[v].co, _weights(src, me.vertices[v])) for f in faces for v in f if v not in mp}
            ghosts.setdefault(dst, []).append((faces, mp, extra))
    for o, near in seam.items():  # joint smoothing would move one side only
        vg = o.vertex_groups.get('RR smooth')
        if vg: vg.remove(list({v for p in o.data.polygons if any(i in near for i in p.vertices) for v in p.vertices}))
    if nodes:
        for o, parts in ghosts.items():
            me = o.data; me.attributes.new('rr_ghost', 'BOOLEAN', 'FACE')
            bm = bmesh.new(); bm.from_mesh(me); bm.verts.ensure_lookup_table()
            dl, gl = bm.verts.layers.deform.verify(), bm.faces.layers.bool['rr_ghost']
            old = list(bm.verts)
            for faces, mp, extra in parts:
                nv = {}
                for v, (co, w) in extra.items():
                    nv[v] = bm.verts.new(co)
                    for n, x in w.items(): nv[v][dl][(o.vertex_groups.get(n) or o.vertex_groups.new(name=n)).index] = x
                for f in faces:
                    try: q = bm.faces.new([old[mp[v]] if v in mp else nv[v] for v in f])
                    except ValueError: continue
                    q.smooth = True; q[gl] = True
            bm.to_mesh(me); bm.free()
            o.modifiers.new('RR neck', 'NODES').node_group = nodes
    for o, near in seam.items():
        # distance from the join, walked along the surface so clothes near the neck stay out
        me = o.data; link = {}; dist = {i: 0.0 for i in near}; q = [(0.0, i) for i in near]
        for e in me.edges:
            a, b = e.vertices; L = (me.vertices[a].co - me.vertices[b].co).length; link.setdefault(a, []).append((b, L)); link.setdefault(b, []).append((a, L))
        while q:
            d, i = heapq.heappop(q)
            if d > dist[i]: continue
            for j, L in link.get(i, ()):
                if d + L < reach and d + L < dist.get(j, 9): dist[j] = d + L; heapq.heappush(q, (d + L, j))
        at = me.attributes.new('rr_neck', 'FLOAT', 'POINT')
        for i, d in dist.items(): at.data[i].value = 1.0 - d / reach
    return sum(len(m) for m in pairs.values())


def _attr(nt, name):
    n = nt.nodes.new('ShaderNodeAttribute'); n.attribute_name = name; n.label = name
    return n.outputs['Fac']


def _shade(nt, bsdf, mask, amount, mas=False):
    """The game's own shadow map (blue of _MSA, green of _MAS) on the base colour."""
    bc = bsdf.inputs['Base Color']
    if not bc.links or nt.nodes.get('RR shade'): return
    sp = nt.nodes.new('ShaderNodeSeparateColor'); nt.links.new(mask.outputs['Color'], sp.inputs[0])
    cc = nt.nodes.new('ShaderNodeCombineColor')
    for i in range(3): nt.links.new(sp.outputs[1 if mas else 2], cc.inputs[i])
    mul = nt.nodes.new('ShaderNodeMix'); mul.name = 'RR shade'; mul.label = 'Shadow map'; mul.data_type = 'RGBA'; mul.blend_type = 'MULTIPLY'; mul.inputs['Factor'].default_value = amount
    nt.links.new(bc.links[0].from_socket, mul.inputs[6]); nt.links.new(cc.outputs[0], mul.inputs[7]); nt.links.new(mul.outputs[2], bc)


SHADE = 0.5  # how much of the shadow map ends up in the colour


def _lin_a(a):
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def _ramp(x, a, b):
    return np.clip((x - a) / (b - a), 0, 1)


def _skin_gate(lin, al):
    """How much of each pixel is skin. The mask alone also covers cloth at cuffs and collars, teeth and eyes."""
    r, g, b = (lin[..., i] for i in range(3)); q = g / np.maximum(r, 1e-5); w = b / np.maximum(g, 1e-5)
    return _ramp(al, 0.3, 0.6) * _ramp(q, 0.17, 0.22) * (1 - _ramp(q, 0.92, 0.98)) * _ramp(w, 0.35, 0.5)  # red fingertips start at q = .22, orange cloth ends at .16; last one: yellow cloth


def _join_tone(m, meshes, lin, gate):
    """Skin colour of this texture right at the neck join."""
    h, w = lin.shape[:2]; got = []
    for ob in meshes:
        me = ob.data; at = me.attributes.get('rr_neck'); gh = me.attributes.get('rr_ghost')
        if not at or not me.uv_layers.active or m not in list(me.materials): continue
        uv = me.uv_layers.active.data; si = {i for i, x in enumerate(me.materials) if x == m}
        for p in me.polygons:
            if p.material_index not in si or (gh and gh.data[p.index].value) or max(at.data[v].value for v in p.vertices) < 0.7: continue
            u = sum((uv[i].uv for i in p.loop_indices), Vector((0, 0))) / len(p.loop_indices)
            y, x = int(u[1] * h) % h, int(u[0] * w) % w
            if gate[y, x] > 0.5: got.append(lin[y, x])
    return np.median(got, axis=0) if len(got) > 5 else None


def unify_skin(meshes, colour=None, tattoo=None, face=None):
    """Bring the body's skin to the tone of the head and keep what is painted in the texture (lips, blush, shading)."""
    mats = {m for ob in meshes for m in ob.data.materials
            if m and m.use_nodes and any(k in m.name.lower() for k in ('body', 'head', 'naked'))}
    pic = lambda m, k: next((n for n in m.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image and k in n.image.name), None)
    # FACT: the game paints head and body so that they already meet in colour at the neck: that is the reference
    mean, join = {}, {}
    for m in mats:
        b, k = pic(m, 'BaseMap'), pic(m, 'MSA')
        if not b or not k: continue
        px, mk = _pixels(b.image), _pixels(k.image); h, w = px.shape[:2]
        lin = _lin_a(px[::2, ::2, :3]); al = mk[np.arange(0, h, 2) * mk.shape[0] // h][:, np.arange(0, w, 2) * mk.shape[1] // w, 3]
        g = _skin_gate(lin, al)
        if (g > 0.5).sum() > 50: mean[m] = np.median(lin[g > 0.5], axis=0); join[m] = _join_tone(m, meshes, lin, g)
    if not mean: return
    first = min(mean, key=lambda m: ('head' not in m.name.lower(), m.name))
    tone = [float(v) for v in (join[first] if join[first] is not None else mean[first])]
    for m in mats:
        nt = m.node_tree; N = nt.nodes; K = nt.links
        bsdf = next((n for n in N if n.type == 'BSDF_PRINCIPLED'), None); msa = pic(m, 'MSA')
        if not bsdf or not msa or not bsdf.inputs['Base Color'].links or N.get('RR skin') or m not in mean: continue
        head = 'head' in m.name.lower(); keep = 1.0 if head else 0.55  # hands are painted much darker than the face on some bodies
        fit = [1.0] * 3 if join[m] is None else [t / max(float(v), 1e-4) for t, v in zip(tone, join[m])]
        raw = bsdf.inputs['Base Color'].links[0].from_socket
        _shade(nt, bsdf, msa, SHADE); src = bsdf.inputs['Base Color'].links[0].from_socket
        def mix(kind, f, a, b, **kw):
            n = N.new('ShaderNodeMix'); n.data_type = 'RGBA'; n.blend_type = kind
            for sock, v in ((n.inputs['Factor'], f), (n.inputs[6], a), (n.inputs[7], b)):
                if isinstance(v, bpy.types.NodeSocket): K.new(v, sock)
                else: sock.default_value = v
            return n
        fitted = N.new('ShaderNodeVectorMath'); fitted.operation = 'MULTIPLY'; K.new(raw, fitted.inputs[0]); fitted.inputs[1].default_value = fit
        rgb = N.new('ShaderNodeRGB'); rgb.outputs[0].default_value = (*tone, 1); rgb.label = 'Skin tone'
        own = mix('MIX', keep, rgb.outputs[0], fitted.outputs[0])
        dark = N['RR shade']; dark2 = mix('MULTIPLY', SHADE, own.outputs[2], dark.inputs[7].links[0].from_socket)
        neck = _attr(nt, 'rr_neck')
        even = mix('MIX', neck, dark2.outputs[2], rgb.outputs[0])  # the same colour on both sides of the neck join
        # only skin-coloured pixels: see _skin_gate
        sep = N.new('ShaderNodeSeparateColor'); K.new(raw, sep.inputs[0])
        def ramp(sock, a, b, down=False):
            r = N.new('ShaderNodeMapRange'); r.inputs['From Min'].default_value = a; r.inputs['From Max'].default_value = b
            if down: r.inputs['To Min'].default_value = 1.0; r.inputs['To Max'].default_value = 0.0
            K.new(sock, r.inputs['Value']); return r.outputs[0]
        def math(op, a, b):
            n = N.new('ShaderNodeMath'); n.operation = op
            for sock, v in zip(n.inputs, (a, b)):
                if isinstance(v, bpy.types.NodeSocket): K.new(v, sock)
                else: sock.default_value = v
            return n.outputs[0]
        q = math('DIVIDE', sep.outputs[1], sep.outputs[0]); w = math('DIVIDE', sep.outputs[2], sep.outputs[1])
        fac = ramp(msa.outputs['Alpha'], 0.3, 0.6); no_eye = math('SUBTRACT', 1.0, _attr(nt, 'rr_eye')); bare = math('MULTIPLY', fac, no_eye)
        whole = math('MULTIPLY', bare, ramp(q, 0.92, 0.98, True))  # with the lips, which RR skin leaves out; without teeth
        for x in (ramp(q, 0.17, 0.22), ramp(q, 0.92, 0.98, True), ramp(w, 0.35, 0.5), no_eye): fac = math('MULTIPLY', fac, x)
        out = mix('MIX', fac, src, even.outputs[2]); out.name = 'RR skin'
        # FACT: the game multiplies the skin with the skin colour, then with the ink of the tattoos
        dye = N.new('ShaderNodeRGB'); dye.name = 'RR skin colour'; dye.label = 'Skin colour'; dye.outputs[0].default_value = srgb_lin(colour) if colour else (1, 1, 1, 1)
        out = mix('MULTIPLY', whole if head else fac, out.outputs[2], dye.outputs[0])
        # FACT: marks and makeup lie over the coloured skin, under the ink
        if head and face and os.path.exists(face.get('paint') or ''):
            t = N.new('ShaderNodeTexImage'); t.name = 'RR face paint'; t.label = 'Marks and makeup'; t.image = load_img(*os.path.split(face['paint'])); t.extension = 'EXTEND'
            power = N.new('ShaderNodeValue'); power.name = 'RR face paint strength'; power.label = 'Marks and makeup strength'; power.outputs[0].default_value = 1.0
            on = math('MULTIPLY', power.outputs[0], no_eye); out = mix('MIX', math('MULTIPLY', t.outputs['Alpha'], on), out.outputs[2], t.outputs['Color'])
            nm = next((x for x in N if x.type == 'NORMAL_MAP' and x.inputs['Color'].links), None)
            if nm and os.path.exists(face.get('normal') or ''):
                b = N.new('ShaderNodeTexImage'); b.label = 'Bumps of the mark'; b.image = load_img(*os.path.split(face['normal'])); b.image.colorspace_settings.name = 'Non-Color'; b.extension = 'EXTEND'
                K.new(mix('MIX', math('MULTIPLY', b.outputs['Alpha'], on), nm.inputs['Color'].links[0].from_socket, b.outputs['Color']).outputs[2], nm.inputs['Color'])
        sheet = (tattoo or {}).get('head' if head else 'body')
        sheet = sheet if sheet and any(m in list(o.data.materials) and 'UV2' in o.data.uv_layers for o in meshes) else None
        if sheet and os.path.exists(sheet):
            uv = N.new('ShaderNodeUVMap'); uv.uv_map = 'UV2'
            t = N.new('ShaderNodeTexImage'); t.name = 'RR tattoo'; t.label = 'Tattoos'; t.image = bpy.data.images.load(sheet, check_existing=True); K.new(uv.outputs[0], t.inputs[0])
            ink = N.new('ShaderNodeValue'); ink.name = 'RR tattoo strength'; ink.label = 'Tattoo strength'; ink.outputs[0].default_value = 1.0
            out = mix('MULTIPLY', math('MULTIPLY', bare if head else fac, ink.outputs[0]), out.outputs[2], t.outputs[0])
        K.new(out.outputs[2], bsdf.inputs['Base Color'])
        try:
            _solid_skin(m, raw.node.image if raw.node.type == 'TEX_IMAGE' else None, msa.image, tone, fit, keep, meshes)
            if N.get('RR face paint') and N.get('RR solid'): _solid_paint(m, N['RR face paint'].image)
            if N.get('RR tattoo') and N.get('RR solid'): _solid_ink(m, meshes, N['RR tattoo'].image, msa.image, raw.node.image, head)
        except Exception: traceback.print_exc()


def _solid_node(m, name, px, w, h):
    """Solid view shows the active image as it is, without the material: give it one with the colours already right."""
    img = bpy.data.images.new(name, w, h, alpha=True); img.pixels.foreach_set(px.astype(np.float32).ravel()); img.update(); img.pack()
    n = m.node_tree.nodes.new('ShaderNodeTexImage'); n.image = img; n.name = 'RR solid'; n.label = 'Solid view only'; n.location = (-1300, 700)
    m.node_tree.nodes.active = n


def _pixels(img):
    a = np.empty(img.size[0] * img.size[1] * 4, np.float32); img.pixels.foreach_get(a); return a.reshape(img.size[1], img.size[0], 4)


def _srgb(a):
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * np.maximum(a, 1e-9) ** (1 / 2.4) - 0.055)


def _solid_skin(m, base, msa, tone, fit, keep, meshes):
    """The skin material of unify_skin worked out per pixel."""
    if base is None or m.node_tree.nodes.get('RR solid'): return
    px = _pixels(base).copy(); h, w = px.shape[:2]; mk = _pixels(msa)
    mk = mk[np.arange(h) * mk.shape[0] // h][:, np.arange(w) * mk.shape[1] // w]; al = mk[..., 3]
    neck, eye = np.zeros((h, w), np.float32), np.zeros((h, w), np.float32)
    for ob in meshes:  # paint the marks of the mesh into the texture's layout
        me = ob.data; slots = [i for i, x in enumerate(me.materials) if x == m]
        if not slots or not me.uv_layers.active: continue
        uv = me.uv_layers.active.data; ghost = me.attributes.get('rr_ghost')
        for out, at in ((neck, me.attributes.get('rr_neck')), (eye, me.attributes.get('rr_eye'))):
            if not at: continue
            me.calc_loop_triangles()
            for t in me.loop_triangles:
                if t.material_index not in slots or (ghost and ghost.data[t.polygon_index].value): continue
                v = [at.data[i].value for i in t.vertices]
                if max(v) <= 0: continue
                (ax, ay), (bx, by), (cx, cy) = [(uv[l].uv[0] * w - 0.5, uv[l].uv[1] * h - 0.5) for l in t.loops]
                x0, x1 = max(int(min(ax, bx, cx)) - 3, 0), min(int(max(ax, bx, cx)) + 4, w); y0, y1 = max(int(min(ay, by, cy)) - 3, 0), min(int(max(ay, by, cy)) + 4, h)
                d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
                if x1 <= x0 or y1 <= y0 or abs(d) < 1e-6: continue
                X, Y = np.meshgrid(np.arange(x0, x1), np.arange(y0, y1))
                a = ((by - cy) * (X - cx) + (cx - bx) * (Y - cy)) / d; b = ((cy - ay) * (X - cx) + (ax - cx) * (Y - cy)) / d; c = 1 - a - b
                edge = 3 * max(((ax - bx) ** 2 + (ay - by) ** 2), ((bx - cx) ** 2 + (by - cy) ** 2), ((cx - ax) ** 2 + (cy - ay) ** 2)) ** 0.5 / abs(d)
                inside = np.minimum(np.minimum(a, b), c) >= -edge  # three pixels over the edge
                val = np.clip(a * v[0] + b * v[1] + c * v[2], 0, 1) * inside
                out[y0:y1, x0:x1] = np.maximum(out[y0:y1, x0:x1], val)
    raw = _lin_a(px[..., :3]); skin = (_skin_gate(raw, al) * (1 - eye))[..., None]
    ao = 1 - SHADE + SHADE * mk[..., 2:3]; lin = raw * ao; tone = np.array(tone, np.float32)
    own = (tone + (raw * np.array(fit, np.float32) - tone) * keep) * ao; own = own + (tone - own) * neck[..., None]
    px[..., :3] = _srgb(np.clip(lin + (own - lin) * skin, 0, 1)); px[..., 3] = 1.0
    _solid_node(m, m.name + ' solid', px, w, h)


def _picture_node(m, role, px):
    """A picture kept with the material for repainting solid view; the shader does not use it."""
    h, w = px.shape[:2]; img = bpy.data.images.new(f'{m.name} {role}', w, h, alpha=True); img.alpha_mode = 'CHANNEL_PACKED'; img.pixels.foreach_set(px.astype(np.float32).ravel()); img.update(); img.pack()
    n = m.node_tree.nodes.new('ShaderNodeTexImage'); n.image = img; n.name = 'RR ' + role; n.label = 'Solid view only'; n.location = (-1300, 1000); return n


def _solid_paint(m, paint):
    """Marks and makeup at the size of the solid view picture."""
    w, h = m.node_tree.nodes['RR solid'].image.size; a = _pixels(paint)
    _picture_node(m, 'solid paint', a[np.arange(h) * a.shape[0] // h][:, np.arange(w) * a.shape[1] // w])


def _dye_mask(m, w, h):
    """Where the skin colour goes, per pixel: the same rule as the material."""
    base, msa = (next(n.image for n in m.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image and k in n.image.name) for k in ('BaseMap', 'MSA'))
    fit = lambda a: a[np.arange(h) * a.shape[0] // h][:, np.arange(w) * a.shape[1] // w]
    lin = _lin_a(fit(_pixels(base))[..., :3]); al = fit(_pixels(msa))[..., 3]
    if 'head' not in m.name.lower(): return _skin_gate(lin, al)
    return _ramp(al, 0.3, 0.6) * (1 - _ramp(lin[..., 1] / np.maximum(lin[..., 0], 1e-5), 0.92, 0.98))


def _solid_ink(m, meshes, sheet, msa, base, head):
    """Solid view can only show one picture in one layout: work the tattoos into it. On bodies both arms or legs often share one
    place in the texture, so the picture is laid down twice side by side and a face with ink gets a place of its own."""
    solid = m.node_tree.nodes['RR solid']; w, h = solid.image.size; px = _pixels(solid.image)
    S = _pixels(sheet)[::2, ::2, :3].copy(); sh, sw = S.shape[:2]
    fit = lambda a: a[np.arange(h) * a.shape[0] // h][:, np.arange(w) * a.shape[1] // w]
    al = fit(_pixels(msa))[..., 3]; skin = _ramp(al, 0.3, 0.6) if head else _skin_gate(_lin_a(fit(_pixels(base))[..., :3]), al)
    wide = 1 if head else 2; ink = np.ones((h, w * wide, 3), np.float32); taken = np.zeros((h, w * wide), bool)
    for ob in meshes:
        me = ob.data; slots = {i for i, x in enumerate(me.materials) if x == m}
        if not slots or 'UV0' not in me.uv_layers: continue
        n = len(me.loops); u0 = np.empty(n * 2, np.float32); me.uv_layers['UV0'].data.foreach_get('uv', u0); u0 = u0.reshape(-1, 2).copy(); u2 = None
        if 'UV2' in me.uv_layers: u2 = np.empty(n * 2, np.float32); me.uv_layers['UV2'].data.foreach_get('uv', u2); u2 = u2.reshape(-1, 2)
        ghost = me.attributes.get('rr_ghost'); new = u0.copy(); faces = {}; me.calc_loop_triangles()
        for t in me.loop_triangles:
            if t.material_index in slots and not (ghost and ghost.data[t.polygon_index].value): faces.setdefault(t.polygon_index, []).append(tuple(t.loops))
        def cover(tris, second):  # the pixels of a face, with the ink on them
            for L in tris:
                L = list(L); q = u0[L] - shift; P = q * (w, h) - .5
                x0, y0 = np.maximum(np.floor(P.min(0)).astype(int) - 1, 0); x1, y1 = np.minimum(np.ceil(P.max(0)).astype(int) + 2, (w, h))
                (ax, ay), (bx, by), (cx, cy) = P; d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
                if x1 <= x0 or y1 <= y0 or abs(d) < 1e-6: continue
                X, Y = np.meshgrid(np.arange(x0, x1), np.arange(y0, y1)); a = ((by - cy) * (X - cx) + (cx - bx) * (Y - cy)) / d; b = ((cy - ay) * (X - cx) + (ax - cx) * (Y - cy)) / d; c = 1 - a - b
                edge = 1.5 * max(np.hypot(*(P[0] - P[1])), np.hypot(*(P[1] - P[2])), np.hypot(*(P[2] - P[0]))) / abs(d); low = np.minimum(np.minimum(a, b), c)
                col = None
                if second is not None:
                    at = a[..., None] * second[L[0]] + b[..., None] * second[L[1]] + c[..., None] * second[L[2]]
                    col = S[(at[..., 1] * sh).astype(int).clip(0, sh - 1), (at[..., 0] * sw).astype(int).clip(0, sw - 1)]
                yield (slice(y0, y1), x0, x1), low >= -edge, low > 0, col
        inked = set()
        if u2 is not None:
            for p, tris in faces.items():
                q = u2[[i for L in tris for i in L]]
                if (np.abs(q).sum(1) < 1e-4).any(): continue
                x0, y0 = (q.min(0) * (sw, sh)).astype(int).clip(0); x1, y1 = (q.max(0) * (sw, sh)).astype(int) + 1
                if max(x1 - x0, y1 - y0) < sw / 4 and S[y0:y1 + 1, x0:x1 + 1].min(initial=1) < .96: inked.add(p)
        for p in sorted(faces, key=lambda p: p not in inked):
            tris = faces[p]; ids = sorted({i for L in tris for i in L}); shift = np.floor(u0[ids].mean(0)); half = 0
            if wide == 2:  # the half where it is in nobody's way
                a = u0[ids] - shift; x0, y0 = (a.min(0) * (w, h)).astype(int).clip(0); x1, y1 = (a.max(0) * (w, h)).astype(int) + 2
                if taken[y0:y1, x0:min(x1, w)].any():
                    hit = [sum(int((taken[s, x0 + k * w:x1 + k * w] & inside).sum()) for (s, x0, x1), _, inside, _ in cover(tris, None)) for k in (0, 1)]; half = int(hit[1] < hit[0])
                new[ids] = (a + (half, 0)) * (.5, 1)
            if p in inked:
                for (s, x0, x1), grown, inside, col in cover(tris, u2):
                    at = (s, slice(x0 + half * w, x1 + half * w)); k = (skin[s, x0:x1] * grown)[..., None]
                    ink[at] = np.where(taken[at][..., None] & ~inside[..., None], ink[at], np.where(grown[..., None], 1 - k + k * _lin_a(col), ink[at])); taken[at] |= inside
        if wide == 2:
            if 'RR solid' not in me.uv_layers: me.uv_layers.new(name='RR solid').data.foreach_set('uv', u0.ravel())
            lay = me.uv_layers['RR solid'].data; now = np.empty(n * 2, np.float32); lay.foreach_get('uv', now); now = now.reshape(-1, 2); mine = np.zeros(n, bool); mi = [q.loop_indices for q in me.polygons if q.material_index in slots]
            mine[[i for q in mi for i in q]] = True; seen = np.zeros(n, bool); seen[[i for f in faces.values() for L in f for i in L]] = True
            now[mine & seen] = new[mine & seen]; now[mine & ~seen] = u0[mine & ~seen] * (.5, 1); lay.foreach_set('uv', now.ravel())
    src = px.copy(); src[..., 3] = _dye_mask(m, w, h); src = np.concatenate([src] * wide, 1) if wide == 2 else src
    _picture_node(m, 'solid source', src); _picture_node(m, 'solid ink', np.dstack([_srgb(np.clip(ink, 0, 1)), np.ones(ink.shape[:2], np.float32)]))


def _paint_solid(m):
    """Bring the solid view picture in line with the skin colour and the tattoos set on the material."""
    N = m.node_tree.nodes; n, dye = N.get('RR solid'), N.get('RR skin colour')
    if not n or not n.image or not dye: return
    c = np.array(dye.outputs[0].default_value[:3], np.float32); s = N.get('RR solid source'); ink = N.get('RR solid ink'); face = N.get('RR solid paint')
    if not s:
        if c.min() > .999 and not face: return
        px = _pixels(n.image); px[..., 3] = _dye_mask(m, *n.image.size); s = _picture_node(m, 'solid source', px)
    # the pictures have 256 steps: tables are ten times faster than the formulas
    to_lin = _lin_a(np.arange(256, dtype=np.float32) / 255).astype(np.float32); to_srgb = _srgb(np.arange(65536, dtype=np.float32) / 65535).astype(np.float32)
    lin = lambda a: to_lin[(a * 255 + .5).astype(np.uint8)]
    px = _pixels(s.image); h, w = px.shape[:2]; out = np.ones_like(px); k = px[..., 3]
    power = N['RR tattoo strength'].outputs[0].default_value if ink else 0; inks = _pixels(ink.image) if power else None
    show = N['RR face paint strength'].outputs[0].default_value if face else 0; paint = _pixels(face.image) if show else None
    if show and paint.shape[:2] != (h, w): paint = paint[np.arange(h) * paint.shape[0] // h][:, np.arange(w) * paint.shape[1] // w]
    for i in range(3):
        v = lin(px[..., i]) * (1 + k * (c[i] - 1))
        if show: v += (lin(paint[..., i]) - v) * paint[..., 3] * show
        if power: v *= 1 + (lin(inks[..., i]) - 1) * power
        out[..., i] = to_srgb[(np.clip(v, 0, 1) * 65535 + .5).astype(np.uint16)]
    if tuple(n.image.size) != (w, h): n.image.scale(w, h)
    n.image.pixels.foreach_set(out.ravel()); n.image.update(); n.image.pack(); N.active = n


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


def _cell(ob, m):
    """How many 1.2 mm cells fit across the skin texture of this mesh."""
    me = ob.data; lay = me.uv_layers.active; slots = {i for i, x in enumerate(me.materials) if x == m}
    if not lay: return 0
    me.calc_loop_triangles(); r = []
    for t in me.loop_triangles:
        if t.material_index not in slots: continue
        a, b, c = (lay.data[i].uv for i in t.loops); uv = abs((b - a).cross(c - a)) / 2
        if uv > 1e-9: r.append((t.area / uv) ** 0.5)
    return float(np.median(r)) / 0.0012 if r else 0


SKIN_TILE = 0.030  # the skin detail picture covers 30 mm


def _skin_heights(w=1024, seed=5):
    """Three stacked height maps in one picture, the way scanned skin is split: red = pores, green = the net of fine lines
    between them, blue = micro grain. It repeats without a seam. Made here, not taken from anywhere."""
    im = bpy.data.images.get('RR skin detail')
    if im and tuple(im.size) == (w, w): return im
    rng = np.random.default_rng(seed); y, x = np.mgrid[0:w, 0:w].astype(np.float32); mm = w / (SKIN_TILE * 1000)
    fx = np.fft.fftfreq(w)[None, :] * w; fy = np.fft.fftfreq(w)[:, None] * w; fr = np.sqrt(fx * fx + fy * fy)
    def band(lo, hi):  # noise between two sizes, in repeats per tile
        f = np.fft.fft2(rng.standard_normal((w, w))) * np.exp(-(fr / hi) ** 2) * (1 - np.exp(-(fr / lo) ** 2)); n = np.fft.ifft2(f).real; return (n / n.std()).astype(np.float32)
    wx, wy = band(3, 14) * mm * .22, band(3, 14) * mm * .22  # bends the net, so no straight cells
    def net(cells):  # distance to the nearest cell border
        c = w / cells; jx, jy = rng.random((cells, cells)), rng.random((cells, cells)); X, Y = (x + wx) / c, (y + wy) / c; gx, gy = np.floor(X).astype(int), np.floor(Y).astype(int)
        f1 = np.full((w, w), 9., np.float32); f2 = f1.copy()
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                q, r = (gx + a) % cells, (gy + b) % cells; d = np.sqrt((gx + a + .1 + .8 * jx[r, q] - X) ** 2 + (gy + b + .1 + .8 * jy[r, q] - Y) ** 2).astype(np.float32)
                f2 = np.where(d < f1, f1, np.minimum(f2, d)); f1 = np.minimum(f1, d)
        return f2 - f1
    big, small = net(26), net(58)
    lines = 1 - .62 * np.exp(-(big / .13) ** 2) * (.6 + .4 * np.clip(band(4, 10) * .5 + .5, 0, 1)) - .38 * np.exp(-(small / .16) ** 2)
    pores = np.ones((w, w), np.float32); n = 40; c = w / n
    for r in range(n):
        for q in range(n):
            if rng.random() < .16: continue
            px, py = (q + rng.uniform(.12, .88)) * c, (r + rng.uniform(.12, .88)) * c; rad = mm * rng.uniform(.08, .19); el = rng.uniform(1, 1.7); an = rng.uniform(0, 3.14); k = int(rad * 5) + 2
            iy, ix = np.mgrid[int(py) - k:int(py) + k + 1, int(px) - k:int(px) + k + 1]; dx, dy = ix - px, iy - py; u, v = dx * np.cos(an) + dy * np.sin(an), -dx * np.sin(an) + dy * np.cos(an)
            d = np.sqrt((u / el) ** 2 + v ** 2) / rad; p = 1 - (.18 + .72 * rng.random() ** 1.8) * np.exp(-d ** 2); t = (iy % w, ix % w); pores[t] = np.minimum(pores[t], p)
    grain = np.clip(.5 + .17 * band(90, 260), 0, 1)
    out = np.ones((w, w, 4), np.float32); out[..., 0], out[..., 1], out[..., 2] = pores, np.clip(lines, 0, 1), grain
    im = bpy.data.images.new('RR skin detail', w, w, alpha=False); im.colorspace_settings.name = 'Non-Color'; im.pixels.foreach_set(out.ravel()); im.update(); im.pack()
    return im


PORES = (  # (bone name part, reach in metres, amount): where pores show on a face
    ('nose', .020, .75), ('cheek', .030, .45), ('forehead', .035, .35), ('eyebrow', .022, .25), ('jaw', .030, .20),
    ('eyelid', .013, -1.1), ('lips', .011, -1.1), ('eye_jnt', .014, -.7))


def _pore_map(ob):
    """'rr_pore' on the skin points: 1 = open pores (nose, cheeks, forehead), 0 = none (eyelids, lips)."""
    me = ob.data
    if me.attributes.get('rr_pore'): return
    out = np.full(len(me.vertices), .38, np.float32); rig = ob.parent
    if 'head' in ob.name.lower() and rig and rig.type == 'ARMATURE':
        co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get('co', co); co = co.reshape(-1, 3); M = np.array(rig.matrix_world.inverted() @ ob.matrix_world); co = co @ M[:3, :3].T + M[:3, 3]
        for word, reach, amount in PORES:
            near = np.zeros(len(co), np.float32)
            for b in rig.data.bones:
                if word in b.name.lower() and b.name.endswith('_jnt'): near = np.maximum(near, np.exp(-((co - np.array(b.head_local)) ** 2).sum(1) / reach ** 2))
            out += near * amount
    me.attributes.new('rr_pore', 'FLOAT', 'POINT').data.foreach_set('value', np.clip(out, 0, 1))


def _skin_layers(ob, m, nt, bsdf, skin, neck, eye, nm):
    """Stacked skin detail: pores, fine lines and grain as heights, strongest where a face has them; pores block the shine;
    a thin oily layer lies over the soft one; the colour is a little uneven. All of it ends just before the neck join."""
    N, K = nt.nodes, nt.links; M, V, scale, mix, step = _node_kit(nt)
    size = _cell(ob, m) * 0.0012 / SKIN_TILE
    if not size: return
    for o in {ob, *(o for o in bpy.data.objects if o.type == 'MESH' and m.name in o.data.materials)}: _pore_map(o)
    def knob(label, v):
        n = N.new('ShaderNodeValue'); n.name = 'RR ' + label; n.label = label.capitalize(); n.outputs[0].default_value = v; return n.outputs[0]
    amount, oil = knob('skin detail', 1.0), knob('skin shine', 1.0)
    uv = N.new('ShaderNodeUVMap'); img = _skin_heights()
    def tex(k, turn, shift):
        mp = N.new('ShaderNodeMapping'); mp.inputs['Scale'].default_value = (size * k, size * k, 1); mp.inputs['Rotation'].default_value = (0, 0, turn); mp.inputs['Location'].default_value = (shift, shift * .6, 0); K.new(uv.outputs[0], mp.inputs[0])
        t = N.new('ShaderNodeTexImage'); t.image = img; t.interpolation = 'Cubic'; K.new(mp.outputs[0], t.inputs[0]); sp = N.new('ShaderNodeSeparateColor'); K.new(t.outputs[0], sp.inputs[0]); return sp.outputs
    a, b = tex(1.0, 0, 0), tex(.73, 1.1, .37)  # twice, turned and resized: the repeat does not show
    def noise(k, detail=2.0):
        n = N.new('ShaderNodeTexNoise'); n.inputs['Scale'].default_value = size * k; n.inputs['Detail'].default_value = detail; K.new(uv.outputs[0], n.inputs['Vector']); return n.outputs[0]
    patch = step(noise(1.3), .38, .62)
    end = M('MULTIPLY', M('SUBTRACT', 1.0, neck), 3.0, clamp=True)  # nothing at the join itself
    on = M('MULTIPLY', M('MULTIPLY', skin, end), M('SUBTRACT', 1.0, eye)); area = _attr(nt, 'rr_pore')
    pit = M('SUBTRACT', 1.0, M('MINIMUM', a[0], M('ADD', b[0], M('MULTIPLY', patch, .5))))
    pit = M('MULTIPLY', pit, area)
    line = M('SUBTRACT', 1.0, M('ADD', M('MULTIPLY', a[1], .6), M('MULTIPLY', b[1], .4)))
    line = M('MULTIPLY', line, M('ADD', .55, M('MULTIPLY', patch, .45)))
    uneven = M('MULTIPLY', noise(6.5, 1.0), 1.3)  # soft unevenness of a few millimetres: what still shows at portrait distance
    h = M('SUBTRACT', M('ADD', uneven, M('MULTIPLY', a[2], .16)), M('ADD', M('MULTIPLY', pit, 1.0), M('MULTIPLY', line, .75)))
    bp = N.new('ShaderNodeBump'); bp.name = 'RR pores'; bp.inputs['Distance'].default_value = .00016
    K.new(h, bp.inputs['Height']); K.new(M('MULTIPLY', on, amount), bp.inputs['Strength']); K.new(nm.outputs[0], bp.inputs['Normal']); K.new(bp.outputs[0], bsdf.inputs['Normal'])
    deep = M('MULTIPLY', M('MULTIPLY', M('ADD', pit, M('MULTIPLY', line, .35)), on), M('MINIMUM', amount, 1.5))
    # shine: rougher in the pores, uneven in patches, oilier where the pores are
    ro = bsdf.inputs['Roughness']; src = ro.links[0].from_socket
    K.new(M('ADD', src, M('SUBTRACT', M('ADD', M('MULTIPLY', deep, .25), M('MULTIPLY', M('MULTIPLY', M('SUBTRACT', patch, .5), on), .07)), M('MULTIPLY', M('MULTIPLY', M('MULTIPLY', area, on), oil), .05))), ro)
    sp = bsdf.inputs['Specular IOR Level']; was = sp.links[0].from_socket if sp.links else sp.default_value
    K.new(M('MULTIPLY', was, M('SUBTRACT', 1.0, M('MULTIPLY', deep, .8), clamp=True)), sp)
    K.new(M('MULTIPLY', M('MULTIPLY', M('MULTIPLY', on, oil), M('ADD', .06, M('MULTIPLY', area, .20))), M('SUBTRACT', 1.0, deep, clamp=True)), bsdf.inputs['Coat Weight'])
    bsdf.inputs['Coat Roughness'].default_value = .26; bsdf.inputs['Coat IOR'].default_value = 1.45; K.new(bp.outputs[0], bsdf.inputs['Coat Normal'])
    # colour: blood under the skin is uneven, pores are darker
    bc = bsdf.inputs['Base Color']; red = M('MULTIPLY', M('SUBTRACT', M('ADD', M('MULTIPLY', noise(2.1, 3.0), .6), M('MULTIPLY', noise(9.0, 2.0), .4)), .5), on); dark = M('SUBTRACT', 1.0, M('MULTIPLY', deep, .13))
    cc = N.new('ShaderNodeCombineColor')
    for i, k in enumerate((.10, -.32, -.30)): K.new(M('MULTIPLY', dark, M('ADD', 1.0, M('MULTIPLY', red, k))), cc.inputs[i])
    K.new(mix(1.0, bc.links[0].from_socket, cc.outputs[0], 'MULTIPLY'), bc)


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
            target = 0.9 if head else 0.3  # normal strength left on skin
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
                keep = mathn(nt, 'SUBTRACT', 1.0, mathn(nt, 'MULTIPLY', guard, 1.0 - target))
                neck = _attr(nt, 'rr_neck')  # texture bumps fade out toward the neck join
                nt.links.new(mathn(nt, 'MULTIPLY', keep, mathn(nt, 'SUBTRACT', 1.0, neck)), nm.inputs['Strength'])
                ro = bsdf.inputs['Roughness']
                if ro.links:
                    base_ro = ro.links[0].from_socket; eye = _attr(nt, 'rr_eye')  # skin has a soft sheen, eyes are wet
                    sk = N.new('ShaderNodeMix'); sk.data_type = 'FLOAT'; nt.links.new(skin, sk.inputs['Factor']); nt.links.new(base_ro, sk.inputs[2])
                    nt.links.new(mathn(nt, 'SUBTRACT', base_ro, 0.22), sk.inputs[3])
                    wet = N.new('ShaderNodeMix'); wet.data_type = 'FLOAT'; wet.inputs[3].default_value = 0.06; nt.links.new(eye, wet.inputs['Factor']); nt.links.new(sk.outputs[0], wet.inputs[2])
                    nt.links.new(wet.outputs[0], ro)
                    # a big light close by mirrors over the whole iris: at full strength it hid the pupil
                    nt.links.new(mathn(nt, 'SUBTRACT', 0.45, mathn(nt, 'MULTIPLY', eye, 0.37)), bsdf.inputs['Specular IOR Level'])
                    try: _skin_layers(ob, m, nt, bsdf, skin, neck, eye, nm)
                    except Exception: traceback.print_exc()
                if ro.links:  # and the shine evens out
                    ev = N.new('ShaderNodeMix'); ev.data_type = 'FLOAT'; ev.inputs[3].default_value = 0.55
                    src = ro.links[0].from_socket; nt.links.new(neck, ev.inputs['Factor']); nt.links.new(src, ev.inputs[2]); nt.links.new(ev.outputs[0], ro)
            # Cycles scatters light inside one object only: it stopped dead at the neck join and drew a line, so it fades out there
            away = mathn(nt, 'SUBTRACT', 1.0, mathn(nt, 'MULTIPLY', _attr(nt, 'rr_neck'), 1.0)); away = mathn(nt, 'MULTIPLY', mathn(nt, 'SUBTRACT', away, 0.2), 2.5); away.node.use_clamp = True  # none in the last centimetre
            nt.links.new(mathn(nt, 'MULTIPLY', mathn(nt, 'MULTIPLY', skin, 0.6), away), bsdf.inputs['Subsurface Weight'])
            nt.links.new(mathn(nt, 'MULTIPLY', mathn(nt, 'SUBTRACT', 1.0, _attr(nt, 'rr_neck')), 0.005), bsdf.inputs['Subsurface Scale'])
            bsdf.inputs['Subsurface Radius'].default_value = (1.0, 0.36, 0.2)
            if not head:  # tracksuit / clothing sheen, off on skin
                sheen = mathn(nt, 'SUBTRACT', 0.16, mathn(nt, 'MULTIPLY', skin, 0.16)); bc = bsdf.inputs['Base Color'].links
                if bc:  # black cloth stays black: the fuzz greyed it
                    bw = nt.nodes.new('ShaderNodeRGBToBW'); nt.links.new(bc[0].from_socket, bw.inputs[0])
                    lit = mathn(nt, 'MULTIPLY', bw.outputs[0], 6.0); lit.node.use_clamp = True; sheen = mathn(nt, 'MULTIPLY', sheen, lit)
                nt.links.new(sheen, bsdf.inputs['Sheen Weight'])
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
