"""Thinking orbs: a Python port of the geometry engine of *thinking-orbs* by Jakub Antalik
(https://github.com/Jakubantalik/thinking-orbs, v0.3.1, MIT licence; see LICENSE in this folder).

The original is pure math: for a (state, size) pair it resolves tuned options once, and for every instant ``t`` a mode
function returns a finished, z-sorted list of grey dots (plus line segments for ``connecting``). This file is a line-by-
line port of ``src/engine/*.ts``, ``src/engine/profiles.ts`` and ``src/presets.ts``; it is checked against the project's
own golden vectors (``spec/orbs-golden.json``: 72 frames, 11,288 dots) to 1e-4 in ``tests/test_thinking_orbs.py``.

Dots: (x, y, z, r, white, a). ``white`` is the ink on paper (0 = darkest); on a dark background a renderer mirrors it
(1 - white) so near dots read bright. Lines: (x1, y1, x2, y2, white, a, w). Lines are drawn first.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

STATES = ("working", "searching", "solving", "listening", "connecting", "weaving", "composing", "breathing", "shaping")
LABELS = {"working": "Working…", "searching": "Searching…", "solving": "Solving…", "listening": "Listening…",
          "connecting": "Connecting…", "weaving": "Weaving…", "composing": "Composing…", "breathing": "Thinking…",
          "shaping": "Shaping…"}
STATIC_T = 0.6                       # the frame shown when motion is reduced (as in the original)


def jround(x: float) -> int:
    """JavaScript's Math.round (halves go up), which the original's counts rely on."""
    return math.floor(x + 0.5)


# ---------------------------------------------------------------------------------------------------- core
def lerp(a, b, f):
    return a + (b - a) * f


def frac(x):
    return x - math.floor(x)


def hashD(a, b):
    h = math.sin(a * 12.9898 + b * 78.233) * 43758.5453
    return h - math.floor(h)


def vnoise(x, y):
    xi, yi = math.floor(x), math.floor(y)
    fx, fy = x - xi, y - yi
    fx = fx * fx * (3 - 2 * fx)
    fy = fy * fy * (3 - 2 * fy)
    a, b, c, d = hashD(xi, yi), hashD(xi + 1, yi), hashD(xi, yi + 1), hashD(xi + 1, yi + 1)
    return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy


_GOLDEN = math.pi * (3 - math.sqrt(5))


def fibDir(i, n):
    y = 1 - (2 * (i + 0.5)) / n
    rad = math.sqrt(1 - y * y)
    a = i * _GOLDEN
    return (rad * math.cos(a), y, rad * math.sin(a))


def angleDelta(a, b):
    return math.atan2(math.sin(a - b), math.cos(a - b))


def makeProj(yaw, tilt, cx, cy, scale):
    st, ct, sy, cyw = math.sin(tilt), math.cos(tilt), math.sin(yaw), math.cos(yaw)

    def proj(x, y, z):
        x1 = x * cyw + z * sy
        z1 = -x * sy + z * cyw
        y1 = y * ct - z1 * st
        z2 = y * st + z1 * ct
        return (cx + x1 * scale, cy - y1 * scale, z2)
    return proj


def radiusScale(size, pow_):
    return (size / 300) ** pow_


def finalize(dots: list[list], lines: list[list], rMin=0.3):
    """Drop invisible marks, clamp radii to the floor, z-sort far→near: a finished draw list."""
    rmin = 0.3 if rMin is None else rMin
    vis = []
    for d in dots:
        if d[5] < 0.02:
            continue
        d[3] = max(rmin, d[3])
        vis.append(d)
    vis.sort(key=lambda d: d[2])
    return vis, [ln for ln in lines if ln[5] >= 0.02]


def _o(o, k, default):
    v = o.get(k)
    return default if v is None else v


# ---------------------------------------------------------------------------------------------------- orbits (working)
def frame_orbits(size, t, o):
    cx = cy = size / 2
    R = (size / 2) * 0.82
    pt = makeProj(t * 0.12, 0.3, cx, cy, 1)
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    dots = []
    orbitN, ghostN, particles = _o(o, "orbitN", 12), _o(o, "ghostN", 40), _o(o, "particles", 3)
    for orb in range(int(orbitN)):
        h1, h2, h3 = hashD(orb, 1.7), hashD(orb, 5.2), hashD(orb, 8.9)
        ro = R * (0.45 + 0.52 * h1)
        th = h1 * 2 * math.pi
        phi = math.acos(2 * h2 - 1)
        nx, ny, nz = math.sin(phi) * math.cos(th), math.cos(phi), math.sin(phi) * math.sin(th)
        ux, uy, uz = -ny, nx, 0.0
        ul = max(1e-6, math.sqrt(ux * ux + uy * uy))
        ux /= ul
        uy /= ul
        vx, vy, vz = ny * uz - nz * uy, nz * ux - nx * uz, nx * uy - ny * ux
        speed = (0.25 + 0.55 * h3) * (1 if h3 > 0.5 else -1)
        for k in range(int(ghostN)):
            a = (k / ghostN) * 2 * math.pi
            px, py, z = pt((ux * math.cos(a) + vx * math.sin(a)) * ro, (uy * math.cos(a) + vy * math.sin(a)) * ro,
                           (uz * math.cos(a) + vz * math.sin(a)) * ro)
            depth = (z / ro + 1) / 2
            dots.append([px, py, z, _o(o, "ghostR", 0.9) * rs, 0.72, _o(o, "ghostA", 0.5) * (0.4 + 0.6 * depth)])
        for m in range(int(particles)):
            a = t * speed + (m / particles) * 2 * math.pi + h2 * 6
            px, py, z = pt((ux * math.cos(a) + vx * math.sin(a)) * ro, (uy * math.cos(a) + vy * math.sin(a)) * ro,
                           (uz * math.cos(a) + vz * math.sin(a)) * ro)
            depth = (z / ro + 1) / 2
            dots.append([px, py, z, (_o(o, "partR", 1.2) + _o(o, "partRDepth", 1.6) * depth) * rs, 0.3 - 0.22 * depth, 1.0])
    return finalize(dots, [], o.get("rMin"))


# ---------------------------------------------------------------------------------------------------- braid (weaving)
def frame_braid(size, t, o):
    cx = cy = size / 2
    R = (size / 2) * 0.76
    pt = makeProj(t * 0.4, 0.3, cx, cy, 1)
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    dots = []
    ghostN = int(_o(o, "ghostN", 150))
    for i in range(ghostN):
        d = fibDir(i, ghostN)
        px, py, z = pt(d[0] * R, d[1] * R, d[2] * R)
        depth = (z / R + 1) / 2
        dots.append([px, py, z, 0.8 * rs, 0.78, 0.1 + 0.22 * depth])
    strandN, turns = int(_o(o, "strandN", 52)), _o(o, "turns", 3)
    for s in range(3):
        phase = (s / 3) * 2 * math.pi
        for i in range(strandN):
            u = (frac(i / strandN + t * 0.045) * 2 - 1) * 0.96
            surf = math.sqrt(max(0.0, 1 - u * u))
            endFade = min(1.0, (1 - abs(u)) / 0.1)
            a = u * math.pi * turns + phase
            weave = 1 + 0.075 * math.sin(u * math.pi * turns * 2 + phase * 2 + t * 0.8)
            rr = surf * R * weave
            px, py, zr = pt(math.cos(a) * rr, u * R * weave, math.sin(a) * rr)
            depth = (zr / R + 1) / 2
            dots.append([px, py, zr, (_o(o, "rBase", 1.2) + _o(o, "rDepth", 1.8) * depth) * rs, 0.55 - 0.45 * depth,
                         endFade * (0.45 + 0.55 * depth)])
    return finalize(dots, [], o.get("rMin"))


# ---------------------------------------------------------------------------------------------------- ribbon / ring
def frame_ribbon(size, t, o):
    cx = cy = size / 2
    R = (size / 2) * 0.78
    spin = _o(o, "spin", 1)
    camTilt = 0.3
    pt = makeProj(t * 0.1 * spin, camTilt, cx, cy, 1)
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    dots = []
    ghostN = int(_o(o, "ghostN", 150))
    for i in range(ghostN):
        d = fibDir(i, ghostN)
        px, py, z = pt(d[0] * R, d[1] * R, d[2] * R)
        depth = (z / R + 1) / 2
        dots.append([px, py, z, 0.8 * rs, 0.78, 0.1 + 0.22 * depth])
    faceOn = bool(o.get("faceOn"))
    ya = t * 0.24 * spin
    ta = -camTilt if faceOn else 0.55 + 0.3 * math.sin(t * 0.18) * spin
    ux, uy, uz = math.cos(ya), 0.0, math.sin(ya)
    vx, vy, vz = -uz * math.sin(ta), math.cos(ta), ux * math.sin(ta)
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    wobMul = _o(o, "wobMul", 1)
    wobAmp = 0.23 * wobMul
    baseR = R / (1 + 0.85 * wobAmp) if faceOn else R
    lanes = max(1, jround(_o(o, "lanes", 5) * _o(o, "bandMul", 1)))
    segs = int(_o(o, "segs", 88))
    for w in range(lanes):
        laneOff = (w - (lanes - 1) / 2) * 0.075
        edge = abs(w - (lanes - 1) / 2) / max(1, (lanes - 1) / 2)
        for k in range(segs):
            a = (k / segs) * 2 * math.pi
            wob = (0.16 * math.sin(a * 3 - t * 1.7 + w * 0.22) + 0.07 * math.sin(a * 5 + t * 1.1)) * wobMul
            radial = 1 + wob if faceOn else 1
            off = laneOff if faceOn else laneOff + wob
            x = ux * math.cos(a) + vx * math.sin(a) + nx * off
            y = uy * math.cos(a) + vy * math.sin(a) + ny * off
            z = uz * math.cos(a) + vz * math.sin(a) + nz * off
            ln = math.sqrt(x * x + y * y + z * z)
            rr = baseR * radial
            px, py, zr = pt((x / ln) * rr, (y / ln) * rr, (z / ln) * rr)
            depth = (zr / R + 1) / 2
            dots.append([px, py, zr, (_o(o, "rBase", 1.1) + _o(o, "rDepth", 1.7) * depth) * (1 - 0.25 * edge) * rs,
                         0.52 - 0.44 * depth + 0.18 * edge, 0.4 + 0.6 * depth])
    return finalize(dots, [], o.get("rMin"))


# ---------------------------------------------------------------------------------------------------- lattice modes
def _solve_cycle(time, count, slotDur, rest):
    cyc = 2 * count * slotDur + rest
    tc = math.fmod(time, cyc)
    amount = [0.0] * count
    active = -1
    if tc < 2 * count * slotDur:
        slot = math.floor(tc / slotDur)
        p = (tc - slot * slotDur) / slotDur
        cl = min(1.0, p / 0.7)
        ep = 1 - (1 - cl) ** 3
        if slot < count:
            for i in range(slot):
                amount[i] = 1.0
            amount[slot] = ep
            active = slot
        else:
            u = 2 * count - 1 - slot
            for i in range(u):
                amount[i] = 1.0
            amount[u] = 1 - ep
            active = u
    return amount, active


def _make_moves(count):
    moves = []
    for i in range(count):
        axis = min(2, math.floor(hashD(i, 2.3) * 3))
        lo = -1.0 + 0.5 * min(3, math.floor(hashD(i, 5.9) * 4))
        dr = 1 if hashD(i, 7.7) < 0.5 else -1
        moves.append((axis, lo, lo + 0.5, (dr * math.pi) / 2))
    return moves


def _apply_moves(p3, moves, amount, active):
    x, y, z = p3
    in_active = False
    for i, (axis, lo, hi, ang) in enumerate(moves):
        if amount[i] <= 0:
            continue
        coord = x if axis == 0 else (y if axis == 1 else z)
        if coord < lo or coord >= hi:
            continue
        if i == active:
            in_active = True
        a = ang * amount[i]
        ca, sa = math.cos(a), math.sin(a)
        if axis == 0:
            y, z = y * ca - z * sa, y * sa + z * ca
        elif axis == 1:
            x, z = x * ca + z * sa, -x * sa + z * ca
        else:
            x, y = x * ca - y * sa, x * sa + y * ca
    return x, y, z, in_active


def frame_globe(size, t, o):
    spin = 0.5
    cx = cy = size / 2
    radius = (size / 2) * 0.82
    tilt = 0.4 + 0.06 * math.sin(t * 0.35)
    pt = makeProj(t * spin, tilt, cx, cy, radius)
    scan = t * (spin + (1.7 - spin) * _o(o, "scanMul", 1))
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    dimBase = _o(o, "dimBase", 1)
    dots = []
    latRings, lonDensity = int(_o(o, "latRings", 17)), _o(o, "lonDensity", 44)
    for li in range(latRings + 1):
        lat = -math.pi / 2 + (li / latRings) * math.pi
        cosLat, sinLat = math.cos(lat), math.sin(lat)
        lonCount = max(1, jround(abs(cosLat) * lonDensity))
        for lj in range(lonCount):
            lon = (lj / lonCount) * 2 * math.pi
            px, py, z = pt(cosLat * math.cos(lon), sinLat, cosLat * math.sin(lon))
            depth = (z + 1) / 2
            d = angleDelta(lon + t * spin, scan)
            boost = math.exp(-(d * d) / 0.18) * max(0.0, z)
            dots.append([px, py, z, (_o(o, "rBase", 0.6) + _o(o, "rDepth", 1.7) * depth + _o(o, "rBoost", 1) * boost) * rs,
                         _o(o, "inkFar", 0.62) - _o(o, "inkSpan", 0.54) * depth, dimBase + (1 - dimBase) * min(1.0, boost)])
    return finalize(dots, [], o.get("rMin"))


def frame_rubik(size, t, o):
    cx = cy = size / 2
    R = (size / 2) * 0.82
    pt = makeProj(t * 0.55, 0.35 + 0.1 * math.sin(t * 0.9), cx, cy, R)
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    moveCount = int(_o(o, "moveCount", 14))
    moves = _make_moves(moveCount)
    amount, active = _solve_cycle(t, moveCount, 0.42, 1.2)
    dots = []
    latRings, lonDensity = int(_o(o, "latRings", 15)), _o(o, "lonDensity", 40)
    for li in range(latRings + 1):
        lat = -math.pi / 2 + (li / latRings) * math.pi
        cosLat, sinLat = math.cos(lat), math.sin(lat)
        lonCount = max(1, jround(abs(cosLat) * lonDensity))
        for lj in range(lonCount):
            lon = (lj / lonCount) * 2 * math.pi
            x, y, z, act = _apply_moves((cosLat * math.cos(lon), sinLat, cosLat * math.sin(lon)), moves, amount, active)
            px, py, zr = pt(x, y, z)
            depth = (zr + 1) / 2
            dots.append([px, py, zr, (_o(o, "rBase", 0.6) + _o(o, "rDepth", 1.7) * depth + (_o(o, "rActive", 0.3) if act else 0)) * rs,
                         _o(o, "inkFar", 0.62) - _o(o, "inkSpan", 0.54) * depth - (0.14 if act else 0), 1.0])
    return finalize(dots, [], o.get("rMin"))


def frame_wave(size, t, o):
    cx = cy = size / 2
    R = (size / 2) * 0.874
    pt = makeProj(t * 0.18, 0.38, cx, cy, 1)
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    dots = []
    rings, lonDensity = int(_o(o, "rings", 15)), _o(o, "lonDensity", 40)
    for ri in range(rings + 1):
        lat = -math.pi / 2 + (ri / rings) * math.pi
        cosLat, sinLat = math.cos(lat), math.sin(lat)
        w = 0.62 * math.sin(t * 2.1 - ri * 0.52) + 0.38 * math.sin(t * 1.27 + ri * 0.83)
        rr = R * (0.88 + 0.105 * w)
        lonCount = max(1, jround(abs(cosLat) * lonDensity))
        for lj in range(lonCount):
            lon = (lj / lonCount) * 2 * math.pi
            px, py, z = pt(cosLat * math.cos(lon) * rr, sinLat * rr, cosLat * math.sin(lon) * rr)
            depth = (z / R + 1) / 2
            crest = max(0.0, w)
            dots.append([px, py, z, (_o(o, "rBase", 0.6) + _o(o, "rDepth", 1.7) * depth) * (1 + 0.4 * crest) * rs,
                         0.66 - 0.56 * depth - 0.1 * crest, 1.0])
    return finalize(dots, [], o.get("rMin"))


# ---------------------------------------------------------------------------------------------------- web (connecting)
def frame_web(size, t, o):
    cx = cy = size / 2
    R = (size / 2) * 0.8 * _o(o, "spread", 1)
    pt = makeProj(t * 0.12, 0.32, cx, cy, R)
    rs = radiusScale(size, _o(o, "rsPow", 0.6))
    nodeN, thr = int(_o(o, "nodeN", 30)), _o(o, "thr", 0.72)
    nodeR, nodeRDepth = _o(o, "nodeR", 1.4), _o(o, "nodeRDepth", 1.8)
    nodes = []
    for i in range(nodeN):
        d = fibDir(i, nodeN)
        x = d[0] + 0.3 * (vnoise(i * 0.31 + 9, t * 0.24) - 0.5) * 2
        y = d[1] + 0.3 * (vnoise(i * 0.53 + 27, t * 0.21) - 0.5) * 2
        z = d[2] + 0.3 * (vnoise(i * 0.77 + 55, t * 0.27) - 0.5) * 2
        ln = math.sqrt(x * x + y * y + z * z)
        nodes.append((x / ln, y / ln, z / ln))
    lines, dots = [], []
    for i in range(nodeN):
        for j in range(i + 1, nodeN):
            dx, dy, dz = nodes[i][0] - nodes[j][0], nodes[i][1] - nodes[j][1], nodes[i][2] - nodes[j][2]
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)
            if dist >= thr:
                continue
            x1, y1, z1 = pt(*nodes[i])
            x2, y2, z2 = pt(*nodes[j])
            depth = ((z1 + z2) / 2 + 1) / 2
            lines.append([x1, y1, x2, y2, 0.42, (1 - dist / thr) * (0.3 + 0.55 * depth), max(0.6, _o(o, "lineW", 0.8) * rs)])
    for i in range(nodeN):
        px, py, z = pt(*nodes[i])
        depth = (z + 1) / 2
        pulse = 1 + 0.25 * math.sin(t * 1.4 + i * 2.7)
        dots.append([px, py, z, (nodeR + nodeRDepth * depth) * pulse * rs, 0.55 - 0.45 * depth, 1.0])
    for s in range(int(_o(o, "signals", 5))):
        seg = math.floor(t * 0.55 + s * 7.31)
        a = math.floor(hashD(seg, s * 3.1 + 1.7) * nodeN)
        b = math.floor(hashD(seg, s * 5.7 + 4.2) * nodeN)
        if a == b:
            continue
        f = frac(t * 0.55 + s * 7.31)
        x, y, z = lerp(nodes[a][0], nodes[b][0], f), lerp(nodes[a][1], nodes[b][1], f), lerp(nodes[a][2], nodes[b][2], f)
        ln = max(1e-6, math.sqrt(x * x + y * y + z * z))
        px, py, zr = pt(x / ln, y / ln, z / ln)
        depth = (zr + 1) / 2
        dots.append([px, py, zr, (nodeR * 1.5 + nodeRDepth * depth) * rs, 0.05, 0.5 + 0.5 * depth])
    return finalize(dots, lines, o.get("rMin"))


# ---------------------------------------------------------------------------------------------------- morph (shaping)
def _smoothE(x):
    return x * x * (3 - 2 * x)


def _poly_path(verts):
    V = len(verts)
    L = []
    total = 0.0
    for i in range(V):
        a, b = verts[i], verts[(i + 1) % V]
        ln = math.hypot(b[0] - a[0], b[1] - a[1])
        L.append(ln)
        total += ln

    def path(f):
        target = f * total
        i = 0
        while target > L[i] and i < V - 1:
            target -= L[i]
            i += 1
        a, b = verts[i], verts[(i + 1) % V]
        ff = min(1.0, target / L[i]) if L[i] else 0.0
        return (a[0] + (b[0] - a[0]) * ff, a[1] + (b[1] - a[1]) * ff)
    return path


def _circle(f):
    a = -math.pi / 2 + f * 2 * math.pi
    return (math.cos(a) * 0.24, math.sin(a) * 0.24)


_CYCLE = [_circle, _poly_path([(0.0, -0.26), (0.24, 0.16), (-0.24, 0.16)]),
          _poly_path([(0, -0.2), (0.2, -0.2), (0.2, 0.2), (-0.2, 0.2), (-0.2, -0.2)])]
_HOLD, _MORPH = 1.4, 0.9
_SEG = _HOLD + _MORPH


def frame_morph(size, t, o):
    K = len(_CYCLE)
    tc = math.fmod(t, _SEG * K)
    k = math.floor(tc / _SEG)
    local = tc - k * _SEG
    m = _smoothE((local - _HOLD) / _MORPH) if local > _HOLD else 0.0
    sprd = _o(o, "spread", 1)
    pA, pB = _CYCLE[k], _CYCLE[(k + 1) % K]
    M = 160
    pts = []
    for i in range(M):
        f = i / M
        a, b = pA(f), pB(f)
        pts.append(((a[0] + (b[0] - a[0]) * m) * sprd, (a[1] + (b[1] - a[1]) * m) * sprd))
    L = []
    total = 0.0
    for i in range(M):
        a, b = pts[i], pts[(i + 1) % M]
        ln = math.hypot(b[0] - a[0], b[1] - a[1])
        L.append(ln)
        total += ln
    n = max(6, jround(34 * _o(o, "iconD", 1)))
    re = _o(o, "rDot", 0.021) * 1.35 * sprd
    pulse = 1 + 0.02 * math.sin(local * 3.1)
    dots = []
    c2 = size / 2
    seg, acc = 0, 0.0
    for k2 in range(n):
        target = (k2 / n) * total
        while acc + L[seg] < target and seg < M - 1:
            acc += L[seg]
            seg += 1
        a, b = pts[seg], pts[(seg + 1) % M]
        f = min(1.0, (target - acc) / L[seg]) if L[seg] else 0.0
        x = (a[0] + (b[0] - a[0]) * f) * pulse
        y = (a[1] + (b[1] - a[1]) * f) * pulse
        dots.append([c2 + x * size, c2 + y * size, 0.0, max(0.35, re * size), 0.1, 1.0])
    return finalize(dots, [], o.get("rMin"))


MODE_FRAMES = {"orbits": frame_orbits, "globe": frame_globe, "rubik": frame_rubik, "wave": frame_wave, "web": frame_web,
               "braid": frame_braid, "ribbon": frame_ribbon, "ring": frame_ribbon, "morph": frame_morph}

# ---------------------------------------------------------------------------------------------------- profiles / presets
_COUNT_PAIRS = (("latRings", "lonDensity"), ("rings", "lonDensity"), ("lanes", "segs"))
_COUNT_KEYS = ("orbitN", "ghostN", "nodeN", "strandN", "signals")
_RADIUS_KEYS = ("rBase", "rDepth", "rActive", "rDot", "ghostR", "partR", "partRDepth", "nodeR", "nodeRDepth")


def scale_counts(opts: dict, scale: float) -> dict:
    out = dict(opts)
    done = set()
    rt = math.sqrt(scale)
    for a, b in _COUNT_PAIRS:
        va, vb = out.get(a), out.get(b)
        if va is not None and vb is not None and a not in done and b not in done:
            out[a] = max(2, jround(va * rt))
            out[b] = max(2, jround(vb * rt))
            done.update((a, b))
    for k in _COUNT_KEYS:
        v = out.get(k)
        if v is not None and v != 0 and k not in done:
            out[k] = max(1, jround(v * scale))
    if out.get("iconD") is not None:
        out["iconD"] = max(0.02, out["iconD"] * scale)
    return out


def scale_radii(opts: dict, scale: float) -> dict:
    out = dict(opts)
    for k in _RADIUS_KEYS:
        if out.get(k) is not None:
            out[k] = out[k] * scale
    out["rSizeMul"] = (out.get("rSizeMul") or 1) * scale
    return out


BASE_PROFILES = {
    "globe": dict(latRings=17, lonDensity=44, rBase=0.6, rDepth=1.7, rBoost=1.0, inkFar=0.62, inkSpan=0.54, rsPow=0.6, rMin=0.3),
    "orbits": dict(orbitN=12, ghostN=40, ghostR=0.9, ghostA=0.5, particles=3, partR=1.2, partRDepth=1.6, rsPow=0.6, rMin=0.3),
    "rubik": dict(latRings=15, lonDensity=40, moveCount=14, rBase=0.6, rDepth=1.7, rActive=0.3, inkFar=0.62, inkSpan=0.54,
                  rsPow=0.6, rMin=0.3),
    "wave": dict(rings=15, lonDensity=40, rBase=0.6, rDepth=1.7, rsPow=0.6, rMin=0.3),
    "web": dict(nodeN=30, thr=0.72, signals=5, nodeR=1.4, nodeRDepth=1.8, lineW=0.8, rsPow=0.6, rMin=0.3),
    "braid": dict(strandN=52, turns=3.0, ghostN=150, rBase=1.2, rDepth=1.8, rsPow=0.6, rMin=0.3),
    "ribbon": dict(lanes=5, segs=88, ghostN=150, rBase=1.1, rDepth=1.7, rsPow=0.6, rMin=0.3),
    "ring": dict(lanes=5, segs=88, ghostN=0, faceOn=1, rBase=1.1, rDepth=1.7, rsPow=0.6, rMin=0.3),
    "morph": dict(rDot=0.021, iconD=1, rMin=0.25),
}
STATE_TO_MODE = {"working": "orbits", "searching": "globe", "solving": "rubik", "listening": "wave", "connecting": "web",
                 "weaving": "braid", "composing": "ribbon", "breathing": "ring", "shaping": "morph"}
PRESETS = {
    "orbits": {64: dict(speed=1.885, count=1, size=1), 20: dict(speed=3.9, count=0.238, size=2.4)},
    "globe": {64: dict(speed=2.015, count=0.42, size=1.15, extra=dict(scanMul=4.08, dimBase=0.45)),
              20: dict(speed=2.665, count=0.105, size=1.75, extra=dict(scanMul=4.335, dimBase=0.45))},
    "rubik": {64: dict(speed=1.82, count=0.35, size=1.05), 20: dict(speed=1.95, count=0.088, size=1.9)},
    "wave": {64: dict(speed=4.388, count=0.341, size=1), 20: dict(speed=3.998, count=0.105, size=1.6)},
    "web": {64: dict(speed=3.315, count=1.35, size=0.95), 20: dict(speed=6.63, count=0.25, size=1.52)},
    "braid": {64: dict(speed=1.625, count=0.5, size=1), 20: dict(speed=2.75, count=0.1125, size=1.36)},
    "ribbon": {64: dict(speed=2.34, count=0.25, size=0.85, extra=dict(spin=0, bandMul=3.9, wobMul=1)),
               20: dict(speed=3.12, count=0.051, size=1.073, extra=dict(spin=0, bandMul=4.94, wobMul=1))},
    "ring": {64: dict(speed=3.24, count=0.25, size=0.956, extra=dict(spin=0, bandMul=3.627, wobMul=0.368)),
             20: dict(speed=3.78, count=0.028, size=1.622, extra=dict(spin=0, bandMul=3.968, wobMul=0.565))},
    "morph": {64: dict(speed=2.405, count=0.702, size=0.395, extra=dict(spread=1.45)),
              20: dict(speed=2.08, count=0.53, size=1.011, extra=dict(spread=1.45))},
}


@dataclass(frozen=True)
class Resolved:
    mode: str
    speed: float
    opts: dict


_cache: dict[tuple[str, int], Resolved] = {}


def resolve(state: str, size: int) -> Resolved:
    """A (state, size) pair → its mode, baked speed and fully scaled options (cached)."""
    key = (state, size)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    mode = STATE_TO_MODE[state]
    preset = PRESETS[mode][size]
    opts = dict(BASE_PROFILES[mode])
    if preset["count"] != 1:
        opts = scale_counts(opts, preset["count"])
    if preset["size"] != 1:
        opts = scale_radii(opts, preset["size"])
    if preset.get("extra"):
        opts.update(preset["extra"])
    r = Resolved(mode, preset["speed"], opts)
    _cache[key] = r
    return r


def frame(state: str, size: int, t: float):
    """The finished frame of ``state`` at ``size`` (64 or 20) and time ``t`` (already multiplied by the speed)."""
    r = resolve(state, size)
    return MODE_FRAMES[r.mode](size, t, r.opts)
