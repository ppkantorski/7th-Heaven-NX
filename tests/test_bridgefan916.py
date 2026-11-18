"""BUILD 916: mtnvl3's bridge-foot MOVEs avoid the 8-triangle fan vertex.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.abspath(__file__))
while not _nx_os.path.isfile(_nx_os.path.join(_nx_root, '7th_heaven_nx.py')) and _nx_root != _nx_os.path.dirname(_nx_root):
    _nx_root = _nx_os.path.dirname(_nx_root)
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)

import math  # noqa: E402
import struct  # noqa: E402

import pytest  # noqa: E402

import ff7nx_bridgefan as BF  # noqa: E402

DUMP = _nx_os.path.join(_nx_root, 'dump', 'romfs', 'ff7', 'workingdir', 'data',
                        'field', 'flevel.lgp')
STEPS = [0.5, 0.75, 1, 1.5, 2, 3, 4, 5, 6, 8, 10, 12, 16]


def _field():
    import lgp
    if not _nx_os.path.exists(DUMP):
        pytest.skip('no dump')
    a = lgp.Archive(DUMP)
    return lgp.split_sections(a.decompressed(a.index['mtnvl3']))


def _mesh(w):
    n = struct.unpack_from('<I', w, 0)[0]
    tris = [[struct.unpack_from('<4h', w, 4 + i * 24 + j * 8)[:2]
             for j in range(3)] for i in range(n)]
    acc = [struct.unpack_from('<3h', w, 4 + n * 24 + i * 6) for i in range(n)]
    return tris, acc


def _walk(tris, acc, a, b, step):
    def inside(t, x, y):
        (ax, ay), (bx, by), (cx, cy) = tris[t]
        s = lambda px, py, qx, qy, rx, ry: (qx-px)*(ry-py)-(qy-py)*(rx-px)  # noqa
        d = (s(ax, ay, bx, by, x, y), s(bx, by, cx, cy, x, y),
             s(cx, cy, ax, ay, x, y))
        return not (min(d) < 0 < max(d))
    t = [i for i in range(len(tris)) if inside(i, *a)][0]
    x, y = map(float, a)
    for _ in range(100000):
        dx, dy = b[0] - x, b[1] - y
        d = math.hypot(dx, dy)
        if d <= step:
            return True
        nx, ny = x + dx / d * step, y + dy / d * step
        if not inside(t, nx, ny):
            nb = [k for k in acc[t] if k >= 0 and inside(k, nx, ny)]
            if not nb:
                return False
            t = nb[0]
        x, y = nx, ny
    return False


def test_patch_and_idempotent():
    sec = _field()
    out, n = BF.fix_sec1(sec[0])
    assert n == 4 and len(out) == len(sec[0])
    assert out.count(BF.NEW) == 4 and out.count(BF.OLD) == 0
    assert BF.fix_sec1(out)[1] == 0


def test_every_leg_walks_at_every_step():
    tris, acc = _mesh(_field()[4])
    foot = struct.unpack('<hh', BF.NEW[2:])
    old = struct.unpack('<hh', BF.OLD[2:])
    b1s, b1b = (4286, -1826), (3825, -1545)
    b2s, b2b, b2j = (4363, -1835), (3871, -1565), (3913, -1583)
    legs = [(b1s, foot), (foot, b1b), (b2s, foot), (foot, b2b),
            (b1b, foot), (foot, b2s), (b2j, foot)]
    for a, b in legs:
        assert all(_walk(tris, acc, a, b, s) for s in STEPS), (a, b)
    # and the vanilla point really is the problem
    assert not all(_walk(tris, acc, b2s, old, s) for s in STEPS)
