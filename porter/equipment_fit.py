"""Fit rigid facewear to the selected head while preserving the game socket."""
import numpy as np


def radial_clearance(head, faces, gear):
    """Return each gear point's signed distance from the head along its radial ray.

    Positive clearance is outside the head. Ray/triangle intersections use the
    exterior-most hit so that eye and mouth geometry cannot hide the outer shell.
    """
    lo, hi = head.min(axis=0), head.max(axis=0)
    center = (lo + hi) / 2
    center[1] = lo[1] + (hi[1] - lo[1]) * 0.61
    origin, b, c = head[faces].transpose(1, 0, 2)
    ab, ac = b - origin, c - origin
    normal = np.cross(ab, ac)
    area = np.einsum("ni,ni->n", normal, normal)
    good = area > 1e-14
    origin, normal, ab, ac, area = (value[good] for value in (origin, normal, ab, ac, area))
    if not len(area):
        return np.full(len(gear), np.inf), np.zeros_like(gear)

    offset = center - origin
    plane = -np.einsum("ni,ni->n", offset, normal)
    u_axis = np.cross(ac, normal) / area[:, None]
    v_axis = np.cross(normal, ab) / area[:, None]
    u_origin = np.einsum("ni,ni->n", u_axis, offset)
    v_origin = np.einsum("ni,ni->n", v_axis, offset)

    ray = gear - center
    radius = np.linalg.norm(ray, axis=1)
    direction = ray / np.maximum(radius, 1e-10)[:, None]
    outer = np.zeros(len(gear))
    for start in range(0, len(gear), 128):
        batch = direction[start:start + 128]
        facing = np.einsum("ij,kj->ik", batch, normal)
        t = np.divide(plane, facing, out=np.zeros_like(facing), where=np.abs(facing) > 1e-10)
        u = u_origin + t * np.einsum("ij,kj->ik", batch, u_axis)
        v = v_origin + t * np.einsum("ij,kj->ik", batch, v_axis)
        hit = (t > 0) & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1.000001)
        outer[start:start + len(batch)] = np.max(np.where(hit, t, 0), axis=1)
    return np.where(outer > 0, radius - outer, np.inf), direction


def fit_facewear(head, faces, vertices):
    clearance, direction = radial_clearance(head, faces, vertices)
    # Give straps a small clearance. Deeply buried fasteners are part of the
    # authored shell and taper back to the original geometry.
    correction = np.clip(0.0015 - clearance, 0, 0.022)
    correction *= np.clip((clearance + 0.045) / 0.023, 0, 1)
    fitted = vertices + correction[:, None] * direction
    return fitted.astype(vertices.dtype, copy=False), correction


def nearest_surface(vertices, faces, point):
    a, b, c = vertices[faces].transpose(1, 0, 2)
    ab, ac = b - a, c - a
    cross = np.cross(ab, ac)
    area = np.einsum("ni,ni->n", cross, cross)
    offset = point - a
    along_u = np.einsum("ni,ni->n", offset, np.cross(ac, cross)) / np.maximum(area, 1e-14)
    along_v = np.einsum("ni,ni->n", offset, np.cross(cross, ab)) / np.maximum(area, 1e-14)
    inside = (area > 1e-14) & (along_u >= 0) & (along_v >= 0) & (along_u + along_v <= 1)
    points = [a[inside] + along_u[inside, None] * ab[inside] + along_v[inside, None] * ac[inside]]
    for start, direction in ((a, ab), (b, c - b), (c, a - c)):
        length = np.einsum("ni,ni->n", direction, direction)
        amount = np.einsum("ni,ni->n", point - start, direction) / np.maximum(length, 1e-14)
        points.append(start + np.clip(amount, 0, 1)[:, None] * direction)
    candidates = np.concatenate(points)
    return candidates[np.argmin(np.sum((candidates - point)**2, axis=1))]
