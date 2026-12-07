"""BUILD 924: ff7nx_shakeedge pads the 16:9 edge columns of shaking fields."""
import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.abspath(__file__))
while not _nx_os.path.isfile(_nx_os.path.join(_nx_root, '7th_heaven_nx.py')) and _nx_root != _nx_os.path.dirname(_nx_root):
    _nx_root = _nx_os.path.dirname(_nx_root)
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)
import struct

import numpy as np
import pytest

import ff7nx_shakeedge as SE   # noqa: E402

BUILT = _nx_os.path.join(_nx_root, 'sdout', 'atmosphere', 'contents',
                         '0100A5B00BDC6000', 'romfs', 'ff7', 'workingdir',
                         'data', 'field', 'flevel.lgp')


def test_mirror_only_past_the_edge():
    blk = np.arange(48 * 48, dtype=np.uint16).reshape(48, 48) + 0x1000
    blk[:, 17:] = SE.NEAR_BLACK
    filler = blk == SE.NEAR_BLACK
    new, n = SE._mirror(blk, filler, 'r', 16)
    assert np.array_equal(new[:, :16], blk[:, :16])        # art untouched
    assert (new[:, 16:] != SE.NEAR_BLACK).all()
    assert np.array_equal(new[:, 16], blk[:, 15])          # mirrored
    assert np.array_equal(new[:, 17], blk[:, 14])


def test_real_art_is_not_mirrored_over():
    blk = np.full((48, 48), 0x2222, np.uint16)
    assert SE._mirror(blk, blk == SE.NEAR_BLACK, 'r', 16) is None


def _parts(name):
    import lgp
    if not _nx_os.path.exists(BUILT):
        pytest.skip('no built flevel.lgp')
    a = lgp.Archive(BUILT)
    return list(lgp.split_sections(a.decompressed(a.index[name])))


def test_itown2_edges_padded_and_nothing_inside_moves():
    import diag_common as DC
    parts = _parts('itown2')
    assert SE.shake_x(parts[0])
    new9, st = SE.plan(parts)
    assert new9 is not None and st['cells'] == 40
    old_p, _a, _b, px = DC.parse_pages(parts[8])
    new_p, _c, _d, _ = DC.parse_pages(new9)
    om = {p.slot: p for p in old_p if p}
    nm = {p.slot: p for p in new_p if p}
    sec9 = parts[8]
    surv = DC.survey(sec9)
    for layer, offs in DC.walk_layers(sec9, surv['back_start'],
                                      surv['tex_start']):
        for o in offs:
            x = struct.unpack_from('<h', sec9, o + 2)[0]
            if SE._side(x):
                continue
            slot = sec9[o + 32]
            p = om.get(slot)
            if p is None:
                continue
            grid = 8 if p.size_flag else 16
            u, v = struct.unpack_from('<II', sec9, o + 42)
            cx, cy = round(u / 1e7 * grid), round(v / 1e7 * grid)
            if p.depth == 1:
                a = np.frombuffer(p.data, np.uint8).reshape(256, 256)
                b = np.frombuffer(nm[slot].data, np.uint8).reshape(256, 256)
                st_ = 256 // grid
            else:
                a = np.frombuffer(p.data, '<u2').reshape(p.px, p.px)
                b = np.frombuffer(nm[slot].data, '<u2').reshape(p.px, p.px)
                st_ = p.px // grid
            sl = (slice(cy * st_, (cy + 1) * st_), slice(cx * st_, (cx + 1) * st_))
            assert np.array_equal(a[sl], b[sl]), (layer, x, slot)


def test_moving_camera_fields_are_left_alone():
    parts = _parts('itown_i')
    new9, why = SE.plan(parts)
    assert new9 is None and 'travel' in why
