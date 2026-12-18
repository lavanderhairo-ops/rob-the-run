"""Decode Unity generic AnimationClips (streamed + dense + constant curves) into per-frame local TRS per transform."""
import struct, zlib
import numpy as np


def _f(u): return struct.unpack('<f', struct.pack('<I', u & 0xffffffff))[0]


def _streamed(data):
    """-> {curve index: [(time, c0, c1, c2, c3), ...]}"""
    keys, pos, n = {}, 0, len(data)
    while pos + 1 < n:
        t = _f(data[pos]); nk = data[pos + 1]; pos += 2
        for _ in range(nk):
            idx = data[pos]; c = [_f(x) for x in data[pos + 1:pos + 5]]; pos += 5
            keys.setdefault(idx, []).append((t, *c))
    return keys


def _eval(klist, t):
    best = None
    for k in klist:
        if k[0] <= t + 1e-6: best = k
        else: break
    if best is None: best = klist[0]
    dt = t - best[0]
    if not np.isfinite(dt) or dt < 0: return best[4]
    c0, c1, c2, c3 = best[1:]
    return ((c0 * dt + c1) * dt + c2) * dt + c3


def path_hashes(nodes, root_index):
    """crc32 of 'a/b/c' path under root -> node index"""
    out, kids = {}, {}
    for i, n in enumerate(nodes): kids.setdefault(n['parent'], []).append(i)
    def rec(i, path):
        out[zlib.crc32(path.encode()) & 0xffffffff] = i
        for c in kids.get(i, []): rec(c, (path + '/' if path else '') + nodes[c]['name'])
    rec(root_index, '')
    return out


def decode(clip, nodes, fps=30, whole=True, frame=None):
    """-> (frames, {node index: list of (p, r, s) per frame}); only transform curves that map to nodes"""
    mc = clip.m_MuscleClip; d = mc.m_Clip.data
    sk = _streamed(list(d.m_StreamedClip.data)); ns = d.m_StreamedClip.curveCount
    dense = d.m_DenseClip; nd = dense.m_CurveCount
    darr = np.array(dense.m_SampleArray, np.float32).reshape(-1, nd) if nd else None
    const = list(d.m_ConstantClip.data)
    start, stop = mc.m_StartTime, mc.m_StopTime
    total = max(1, int(round((stop - start) * fps)) + 1)
    nfr = total if whole else 1
    times = [start + f / fps for f in range(nfr)]
    if frame is not None and not whole:  # one chosen frame (timeline scrubbing)
        times = [start + min(max(0, int(frame)), total - 1) / fps]

    def curve(ci, t):
        if ci < ns: return _eval(sk[ci], t) if ci in sk else 0.0
        ci -= ns
        if ci < nd:
            fi = min(len(darr) - 1, max(0, int(round((t - dense.m_BeginTime) * dense.m_SampleRate))))
            return float(darr[fi, ci])
        return const[ci - nd]

    # find which node is the animator root: the one whose path hashes match the most bindings
    binds = clip.m_ClipBindingConstant.genericBindings
    best = (0, None)
    for ri, n in enumerate(nodes):
        if n.get('mesh') or n['parent'] < -1: continue
        h = path_hashes(nodes, ri); hit = sum(1 for b in binds if b.path in h)
        if hit > best[0]: best = (hit, h)
    hmap = best[1] or {}
    out, ci = {}, 0
    for b in binds:
        dims = {1: 3, 2: 4, 3: 3, 4: 3}.get(b.attribute, 1) if b.typeID == 4 else 1
        node = hmap.get(b.path) if b.typeID == 4 else None
        if node is not None and b.attribute in (1, 2, 3, 4):
            vals = [[curve(ci + k, t) for k in range(dims)] for t in times]
            slot = out.setdefault(node, [[None, None, None] for _ in times])
            for f, v in enumerate(vals):
                if b.attribute == 1: slot[f][0] = v
                elif b.attribute == 2: slot[f][1] = v
                elif b.attribute == 3: slot[f][2] = v
                else:  # euler degrees -> quaternion (unity ZXY order)
                    x, y, z = np.radians(v)
                    cx, sx, cy, sy, cz, sz = np.cos(x/2), np.sin(x/2), np.cos(y/2), np.sin(y/2), np.cos(z/2), np.sin(z/2)
                    slot[f][1] = [sx*cy*cz + cx*sy*sz, cx*sy*cz - sx*cy*sz, cx*cy*sz - sx*sy*cz, cx*cy*cz + sx*sy*sz]
        ci += dims
    return len(times), out, best[0], len(binds), ci, total
