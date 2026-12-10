"""Shared helpers for Zero Dam breakable building glass (BP_Breakable_Glass_* -> prop_physics sp_win_*).

Conventions (see REPORT_zerodam_3_issues.md section 3):
  * UE BP_Breakable_Glass root: pane centre = RelativeLocation, local X = width, local Y = pane normal
    (CollisionBox extent 62x2x96 for 128x192), local Z = height.  Width/height scale with RelativeScale3D X / Z.
  * Spaceport sp_win_<W*10>x<H*10>.vmdl: origin = pane centre, local +X = normal, local Y = width, local Z = height.
  * UE -> CS2: x' = 0.36*x + OX, y' = -0.36*y + OY, z' = 0.36*z + OZ (mirror in Y); lengths scale 0.36.
"""
import math
import re

SCALE = 0.36
UE_BASE_RE = re.compile(r"^BP_Breakable_Glass_(\d+)_(\d+)(?:_[A-Za-z]+)*_C$")
SNAP_TOL = 0.04  # max relative error per dimension when snapping to an available model


def norm_deg(a: float) -> float:
    return ((float(a) + 180.0) % 360.0) - 180.0


def ue_rot_cols(pitch, yaw, roll):
    """UE FRotator (deg) -> (Xaxis, Yaxis, Zaxis) world vectors (UE space)."""
    p, y, r = (math.radians(norm_deg(v)) for v in (pitch, yaw, roll))
    sp, cp = math.sin(p), math.cos(p)
    sy, cy = math.sin(y), math.cos(y)
    sr, cr = math.sin(r), math.cos(r)
    xa = (cp * cy, cp * sy, sp)
    ya = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    za = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return xa, ya, za


def _cs(v):
    return (v[0], -v[1], v[2])  # UE vector -> CS2 vector (mirror Y)


def pane_axes_cs2(rot):
    """Return (normal, width_axis, height_axis) unit vectors in CS2 space for a UE rotator, canonicalised:
    the most vertical of (width,height) axes points up (pane flipped 180 deg about its normal if needed)."""
    xa, ya, za = ue_rot_cols(*rot)
    n, w, h = _cs(ya), _cs(xa), _cs(za)
    dom = h if abs(h[2]) >= abs(w[2]) else w
    if dom[2] < 0.0:
        w = (-w[0], -w[1], -w[2])
        h = (-h[0], -h[1], -h[2])
    return n, w, h


def axes_to_qangle(n, w, h):
    """Source 2 QAngle (pitch,yaw,roll) whose rotation (Rz(yaw)Ry(pitch)Rx(roll)) maps model X->n, Y->w, Z->h."""
    # rotation matrix columns = images of model X,Y,Z
    r20 = n[2]
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, -r20))))
    if abs(r20) < 0.9999:
        yaw = math.degrees(math.atan2(n[1], n[0]))
        roll = math.degrees(math.atan2(w[2], h[2]))
    else:
        yaw = math.degrees(math.atan2(-w[0], w[1]))
        roll = 0.0
    return [round(pitch % 360.0, 4), round(yaw % 360.0, 4), round(roll % 360.0, 4)]


def pane_qangle_cs2(rot):
    n, w, h = pane_axes_cs2(rot)
    return axes_to_qangle(n, w, h), n


def pane_size_cs2(cls: str, scl):
    """(w, h) in CS2 units, unrounded, from class name (cm) and RelativeScale3D (X = width, Z = height)."""
    m = UE_BASE_RE.match(cls)
    if not m:
        return None
    bw, bh = float(m.group(1)), float(m.group(2))
    sx = float(scl["X"]) if scl else 1.0
    sz = float(scl["Z"]) if scl else 1.0
    return bw * abs(sx) * SCALE, bh * abs(sz) * SCALE


def key_for(w: float, h: float) -> str:
    return f"sp_win_{int(round(w * 10))}x{int(round(h * 10))}"


def parse_key(key: str):
    m = re.match(r"^sp_win_(\d+)x(\d+)$", key)
    return (int(m.group(1)) / 10.0, int(m.group(2)) / 10.0) if m else None


def _err(c, p):
    return max(abs(c[0] - p[0]) / p[0], abs(c[1] - p[1]) / p[1])


def snap_sizes(panes_wh, existing_keys, tol=SNAP_TOL - 1e-4):
    """Greedy set cover (numpy). panes_wh: list of exact (w,h). Returns (model key per pane, set of chosen keys).
    Candidates = already-available models (small preference, they cost nothing to compile) + a grid of 0.5-rounded
    sizes built from every pane's width/height jittered by +-1.5/3 % (so one model can serve a whole size cluster).
    A model covers a pane when BOTH |dw|/w and |dh|/h <= tol.  Redundant picks are pruned afterwards."""
    import numpy as np
    P = np.asarray(panes_wh, dtype=np.float64)
    jit = (-0.03, -0.015, 0.0, 0.015, 0.03)
    xs = sorted({round(w * (1 + j) * 2) / 2.0 for w, _ in panes_wh for j in jit})
    ys = sorted({round(h * (1 + j) * 2) / 2.0 for _, h in panes_wh for j in jit})
    ex = {}
    for k in existing_keys:
        wh = parse_key(k)
        if wh:
            ex[k] = wh
    cands = [(x, y, False) for x in xs for y in ys]
    cands += [(wh[0], wh[1], True) for wh in ex.values()]
    C = np.asarray([(c[0], c[1]) for c in cands], dtype=np.float64)
    isex = np.asarray([c[2] for c in cands])
    E = np.maximum(np.abs(C[:, None, 0] - P[None, :, 0]) / P[None, :, 0], np.abs(C[:, None, 1] - P[None, :, 1]) / P[None, :, 1])
    cov = E <= tol
    unc = np.ones(len(P), dtype=bool)
    chosen = []
    while unc.any():
        score = cov[:, unc].sum(axis=1) + 0.5 * isex - 0.001 * np.where(cov, E, 0.0)[:, unc].sum(axis=1)
        b = int(np.argmax(score))
        if cov[b, unc].sum() == 0:
            raise RuntimeError("snap failed")
        chosen.append(b)
        unc &= ~cov[b]
    # prune: drop a chosen model if every pane it covers is also covered by another chosen one (try non-existing first)
    for b in sorted(chosen, key=lambda i: (bool(isex[i]), int(cov[i].sum()))):
        others = [c for c in chosen if c != b]
        if others and cov[others].any(axis=0).all():
            chosen = others
    assign_idx = [min(chosen, key=lambda c: (E[c, i], not isex[c])) for i in range(len(P))]
    keys = [key_for(C[c, 0], C[c, 1]) for c in assign_idx]
    return keys, {key_for(C[c, 0], C[c, 1]) for c in chosen}
