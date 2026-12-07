"""BUILD 924: itown2's Ultima Weapon pan stays inside the art (ff7nx_scrvclip)."""
import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.abspath(__file__))
while not _nx_os.path.isfile(_nx_os.path.join(_nx_root, '7th_heaven_nx.py')) and _nx_root != _nx_os.path.dirname(_nx_root):
    _nx_root = _nx_os.path.dirname(_nx_root)
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install()
import struct

import pytest

import ff7nx_scrvclip as SV   # noqa: E402

FLEVEL = _nx_os.path.join(_nx_root, 'dump', 'romfs', 'ff7', 'workingdir',
                          'data', 'field', 'flevel.lgp')


def _parts(name):
    import lgp
    if not _nx_os.path.exists(FLEVEL):
        pytest.skip('no dump flevel.lgp')
    a = lgp.Archive(FLEVEL)
    return list(lgp.split_sections(a.decompressed(a.index[name])))


def test_itown2_weapon_pan_is_pulled_in():
    parts = _parts('itown2')
    edits = SV.plan(parts, 'itown2')
    assert [(e[1], e[2], e[3]) for e in edits] == [(50, 37, 'SCR2DC'),
                                                   (-40, -37, 'SCR2DC')]
    new, _ = SV.apply_to_parts(parts, 'itown2')
    for yat, _old, want, _op in edits:
        assert struct.unpack_from('<h', new[0], yat)[0] == want
    # only the two y operands moved
    diff = [i for i in range(len(parts[0])) if parts[0][i] != new[0][i]]
    assert diff and all(any(e[0] <= i < e[0] + 2 for e in edits) for i in diff)
    # the shaken view (amplitude 3) stays on the art at both ends
    top, bottom = SV.art_extent(parts[8])
    assert -37 - SV.HALF_UNCROP - 3 >= top
    assert 37 + SV.HALF_UNCROP + 3 <= bottom


def test_unnamed_field_keeps_the_general_rule():
    parts = _parts('itown2')
    assert SV.plan(parts) == []          # over-range pans are left authored
    assert SV.plan(parts, 'md1_1') == []


def test_missed_entry_is_reported(monkeypatch):
    monkeypatch.setitem(SV.MEASURED_OVERRANGE, 'itown2', [('SCR2DC', 51, 37)])
    parts = _parts('itown2')
    assert SV.plan(parts, 'itown2') == []
    line = SV.summarise({'fields': [], 'ops': 0, 'missed': ['itown2 SCR2DC y=51']})
    assert 'not found' in line
