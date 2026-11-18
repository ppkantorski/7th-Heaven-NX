"""BUILD 918: mds6_1 -- the stakes' stepped sides straightened, and the
raised slab's left part given depth so a low-road shadow and foot go under it.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

import os as _nx_os, sys as _nx_sys  # BUILD 755: find src/ and put its modules on sys.path
_nx_root = _nx_os.path.dirname(_nx_os.path.abspath(__file__))
while not _nx_os.path.isfile(_nx_os.path.join(_nx_root, '7th_heaven_nx.py')) and _nx_root != _nx_os.path.dirname(_nx_root):
    _nx_root = _nx_os.path.dirname(_nx_root)
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)

import numpy as np
import pytest

import ff7nx_edgeaa as EA
import ff7nx_floordepth as FD


def _stepped_bar():
    """A light warm stake on a grey backdrop, its sides at 1:3 slope drawn on
    a 3-px grid (the 1997 grid at 3x): steps along both long edges."""
    H, W = 90, 90
    C = np.full((H, W, 3), (70.0, 68.0, 64.0), np.float32)
    wood = np.array((190.0, 160.0, 110.0), np.float32)
    ideal = np.zeros((H, W), np.float32)
    for y in range(H):
        cx = 25 + y / 3.0                      # the ideal centre line
        ideal[y] = cx
        lo = int(round((cx - 5) / 3.0)) * 3    # snapped to the 3-px grid
        C[y, lo:lo + 10] = wood
    return C, ideal


def _edge_err(C, ideal):
    lum = C @ np.array([0.3, 0.59, 0.11], np.float32)
    err = []
    for y in range(10, 80):
        row = lum[y]
        on = np.nonzero(row > 120)[0]
        if not len(on):
            continue
        err.append(abs(on[0] - (ideal[y, 0] - 5)))
    return float(np.mean(err)), float(np.max(err))


def test_straighten_takes_the_steps_out_of_a_slanted_side():
    pytest.importorskip('scipy')
    C, ideal = _stepped_bar()
    valid = np.ones(C.shape[:2], bool)
    out, ch = EA.straighten(C, valid, valid)
    assert ch.any()
    m0, x0 = _edge_err(C, ideal)
    m1, x1 = _edge_err(out, ideal)
    assert m1 < m0 and x1 <= x0
    # the stake keeps its width: the middle of the stake is untouched
    for y in range(20, 70):
        c = int(round(float(ideal[y, 0])))
        assert not ch[y, c]


def test_straighten_never_mixes_in_a_side_it_has_no_texels_for():
    pytest.importorskip('scipy')
    C, _ideal = _stepped_bar()
    valid = np.ones(C.shape[:2], bool)
    valid[:, 60:] = False                      # no backdrop past x 60
    out, ch = EA.straighten(C, valid, valid)
    lum = out @ np.array([0.3, 0.59, 0.11], np.float32)
    assert lum[valid].min() > 50               # nothing went black


def test_occluded_leg_points_leave_the_guard():
    pytest.importorskip('scipy')
    # camera at z -100 looking along +z (camera depth = z + 100), zoom 1;
    # a raised square (two triangles) at z 0 covering x, y in -50..50
    R = np.eye(3)
    o = np.array([0.0, 0.0, 100.0])
    tris = np.array([[[-50, -50, 0], [50, -50, 0], [50, 50, 0]],
                     [[-50, -50, 0], [50, 50, 0], [-50, 50, 0]]], float)
    depth = np.array([150.0, 60.0, 150.0])     # behind / in front / behind
    # screen coordinates are zoom * C / depth; zoom 100 puts the square at
    # +-50 on screen, the last point at 80 (off it, past OCC_REACH)
    sx = np.array([0.0, 0.0, 80.0])
    sy = np.zeros(3)
    lx, ly, ld = FD._drop_occluded_legs(
        R, o, 100.0, tris, [(-100, 100, -100, 100)], sx, sy, depth)
    kept = sorted(ld.tolist())
    assert kept == [60.0, 150.0]               # only the hidden one dropped


def test_mds6_1_config():
    cfg = FD.HOLE_FIELDS['mds6_1']
    assert cfg['box'] == (-96, 16, 72, 168)
    assert cfg['boxes'] == [(-48, 32, -72, 24)] and cfg['occluded_legs']
    for name in ('games_2', 'mds7pb_1'):
        assert 'boxes' not in FD.HOLE_FIELDS[name]
        assert not FD.HOLE_FIELDS[name].get('occluded_legs')
    assert EA.VERSION == 'edgeaa-918'
