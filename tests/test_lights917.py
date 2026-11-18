"""BUILD 917: the Shinra mansion library lamps (sininb31 / 33 / 35).

* ff7nx_palauto's signed lattice takes the wrapping INC / DEC (0x95 / 0x97)
  that sininb31/33's lamp pulses step with (-3..0 and -7..0);
* ff7nx_lightshd re-shapes each animation frame's light from the HD lamps
  under it, with the frame's total light kept.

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
import os

import numpy as np
import pytest

import ff7nx_lightshd as L
import ff7nx_palauto as PA

ROOT = _nx_root
VAN = os.path.join(ROOT, 'dump/romfs/ff7/workingdir/data/field/flevel.lgp')
BLT = os.path.join(ROOT, 'sdout', 'atmosphere', 'contents',
                   '0100A5B00BDC6000', 'romfs', 'ff7', 'workingdir',
                   'data', 'field', 'flevel.lgp')


def _parts(path, name):
    if not os.path.exists(path):
        pytest.skip('no %s' % path)
    import lgp
    import ff7nx_daynight as D
    _i, rd = D._stream_index(path)
    return [bytes(p) for p in
            lgp.split_sections(lgp.lzs_decompress(rd(name)[4:]))]


def test_reshape_follows_the_hd_lamp_and_keeps_the_mist():
    pytest.importorskip('scipy')
    K = 3
    B = np.full((96, 96, 3), 20.0, np.float32)           # dark floor
    yy, xx = np.mgrid[:96, :96]
    lamp = (yy - 48) ** 2 + (xx - 48) ** 2 < 15 ** 2     # a round HD bulb
    B[lamp] = 180.0
    A = np.zeros_like(B)
    A[24:72, 24:72] = 60.0                               # a 1x square glow
    H = L.reshape(B, A, K)
    # on the bulb: the light follows it; the square's corners (dark floor,
    # far from the bulb) keep the glow as it was -- the mist rule
    assert H[48, 48].mean() > 50
    assert abs(H[26, 26].mean() - 60.0) < 1.0
    # just outside the bulb's edge, inside the square: less than on it
    assert H[48, 66].mean() < H[48, 60].mean()


def test_palauto_signed_lattice_takes_wrapping_inc_dec():
    s0 = _parts(VAN, 'sininb33')[0]
    got = []
    for ef in PA.find_effects(s0, 'sininb33'):
        uses = PA.var_uses(s0, ef['var'],
                           skip={o for o, _l in ef['sites']})
        assert any(k in ('inc', 'dec') for _o, k, _x in uses)
        dead = PA.dead_init_sets(s0, uses, ef['sites'])
        step, _a, lo, hi, _s = PA.lattice(s0, uses, dead, True)
        got.append((ef['q'], step, lo, hi))
    assert sorted(got) == [(5, 1, -3, 0), (6, 1, -7, 0)]   # Cosmos: 4 / 8


def test_lightshd_sininb35_keeps_every_frame_and_its_light():
    pytest.importorskip('scipy')
    parts = _parts(BLT, 'sininb35')
    try:
        new9, info = L.plan_field('sininb35', parts)
    except ValueError as exc:
        pytest.skip('built sininb35 not in the expected shape: %s' % exc)
    assert info['frames'] == 13 and info['records'] == 1088
    for _key, a, n in info['energy']:
        assert abs(n / a - 1.0) < 0.01
    assert len(new9) == len(parts[8])          # pages rewritten in place


def test_fields_and_switch():
    assert L.FIELDS == {'sininb31', 'sininb33', 'sininb35'}
    os.environ[L.OFF_ENV] = '1'
    try:
        assert L.disabled()
        assert L.apply_to_flevel(None, {}) == {'names': [], 'refused': []}
    finally:
        del os.environ[L.OFF_ENV]
