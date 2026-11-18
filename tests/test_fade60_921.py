"""BUILD 921: scripted fades (FADE, NFADE) at their 30 fps pace at 60.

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

import struct  # noqa: E402

import pytest  # noqa: E402

import ff7nx_fade60 as F  # noqa: E402

DUMP = _nx_os.path.join(_nx_root, 'dump', 'romfs', 'ff7', 'workingdir', 'data',
                        'field', 'flevel.lgp')


def _field(name):
    import lgp
    if not _nx_os.path.exists(DUMP):
        pytest.skip('no dump')
    a = lgp.Archive(DUMP)
    return bytes(lgp.split_sections(a.decompressed(a.index[name]))[0])


def test_half_truncates_like_ffnx():
    assert [F._half(v) for v in (2, 3, 8, 9, 255, -5)] == [1, 1, 4, 4, 127, -2]


def test_zz4_closing_fade_takes_its_30fps_time():
    sec = _field('zz4')
    new, edits = F.plan_field(sec)
    assert len(new) == len(sec)
    assert new.count(bytes.fromhex('6b0000ffffff040600')) == 1
    assert bytes.fromhex('6b0000ffffff080600') not in new
    assert edits[('FADE', 8, 4)] >= 1


def test_only_speed_operands_change_and_speed_1_stays():
    sec = _field('zz4')
    new, _ = F.plan_field(sec)
    ops = dict(F._ops(sec))
    for i, (a, b) in enumerate(zip(sec, new)):
        if a == b:
            continue
        owner = [o for o in ops if o <= i < o + F.SIZE]
        assert owner, 'byte %d changed outside a fade' % i
        o = owner[0]
        assert (ops[o] == F.OP_FADE and i == o + 6) or \
            (ops[o] == F.OP_NFADE and i in (o + 7, o + 8))
    for o, op in ops.items():
        if op == F.OP_FADE and sec[o + 6] < 2:
            assert new[o + 6] == sec[o + 6]


def test_nfade_from_a_variable_is_left_alone():
    import echo_s_flevel as ES  # noqa: F401
    sec = _field('zz4')
    ops = [o for o, op in F._ops(sec) if op == F.OP_NFADE]
    if not ops:
        pytest.skip('zz4 has no NFADE')
    b = bytearray(sec)
    b[ops[0] + 2] |= 0x01
    new, _ = F.plan_field(bytes(b))
    assert new[ops[0] + 7:ops[0] + 9] == bytes(b[ops[0] + 7:ops[0] + 9])


def test_build_applies_it_only_in_a_60_fps_field_and_zz4_patch_is_retired():
    src = open(_nx_os.path.join(_nx_root, 'src', 'core', 'build.py')).read()
    i = src.index('ff7nx_fade60.apply_to_flevel(')
    assert 'if field_60() else None' in src[i:i + 300]
    assert 'ff7nx_zz4fade' not in src
