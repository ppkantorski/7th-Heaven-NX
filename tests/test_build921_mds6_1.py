"""BUILD 921: mds6_1, the slab's face strip next to the lower road hides
what stands behind the slab (face_boxes).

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

import numpy as np  # noqa: E402

import ff7nx_floordepth as FD  # noqa: E402


def _scene():
    """camera looking straight down z, one floor triangle at x 0..20"""
    R = np.eye(3)
    o = np.array([0.0, 0.0, 100.0])
    tris = np.array([[[0, 0, 0], [20, 0, 0], [0, 20, 0]]], float)
    return R, o, 100.0, tris          # screen = world at z 0


def test_face_mask_is_holes_inside_the_box_only():
    R, o, zoom, tris = _scene()
    cfg = {'face_boxes': [(-10, 30, -10, 30)]}
    gx = np.array([5.0, 25.0, 40.0])
    gy = np.array([5.0, 25.0, 40.0])
    m = FD._face_mask(cfg, R, o, zoom, tris, gx, gy)
    # on the triangle: walkmesh; off it inside the box: face; outside: no
    assert list(m) == [False, True, False]


def test_face_turns_kept_floor_holes_into_objects():
    R, o, zoom, tris = _scene()
    cfg = {'face_boxes': [(-10, 30, -10, 30)], 'plane': 0.0}
    gx = np.array([[5.0, 25.0]])
    gy = np.array([[5.0, 25.0]])
    cls = np.zeros((1, 2), int)
    hi = np.full((1, 2), np.inf)
    c2, h2 = FD._face(cfg, R, o, zoom, tris, gx, gy, cls, hi)
    assert c2[0, 0] == 0 and not np.isfinite(h2[0, 0])
    assert c2[0, 1] == 1 and np.isfinite(h2[0, 1])


def test_no_face_boxes_changes_nothing():
    R, o, zoom, tris = _scene()
    gx = np.array([[25.0]])
    gy = np.array([[25.0]])
    cls = np.zeros((1, 1), int)
    hi = np.full((1, 1), np.inf)
    c2, h2 = FD._face({}, R, o, zoom, tris, gx, gy, cls, hi)
    assert c2[0, 0] == 0 and not np.isfinite(h2[0, 0])


def test_mds6_1_config():
    cfg = FD.HOLE_FIELDS['mds6_1']
    assert cfg['face_boxes'] == [(-8, 4, -30, 12)]
    assert cfg['occluded_legs'] and cfg['leg_carve'] == 0.34
