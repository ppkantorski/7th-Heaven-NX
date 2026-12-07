"""BUILD 924: opaque margin art is never quantised to a 0x0000 (transparent)
palette entry (ff7nx_marginart.NO_KEY_FOR_OPAQUE)."""
import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.abspath(__file__))
while not _nx_os.path.isfile(_nx_os.path.join(_nx_root, '7th_heaven_nx.py')) and _nx_root != _nx_os.path.dirname(_nx_root):
    _nx_root = _nx_os.path.dirname(_nx_root)
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install()
import numpy as np

import ff7nx_marginart as MA   # noqa: E402


def _pal(entries):
    cols = np.full(256, 0x7FFF, np.uint16)      # unused entries: white
    cols[0] = 0
    for i, v in entries.items():
        cols[i] = v
    return cols


def _c565(r, g, b):
    return (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)


def test_exclude_none_is_the_old_result():
    cols = _pal({1: _c565(200, 200, 200), 2: _c565(60, 60, 60)})
    prgb = MA.palette_rgb(cols)
    cell = np.full((16, 16, 3), 10, np.uint8)
    a = MA.quantise(cell, prgb)
    b = MA.quantise(cell, prgb, exclude=None)
    assert np.array_equal(a, b)


def test_dark_art_never_lands_on_a_transparent_entry():
    # entry 15 is 0x0000 (transparent); 58 is the darkest opaque one
    cols = _pal({1: _c565(160, 200, 230), 15: 0, 58: _c565(57, 74, 66)})
    prgb = MA.palette_rgb(cols)
    km = MA.keyed_entries(cols)
    assert km[0] and km[15] and not km[58]
    cell = np.full((16, 16, 3), 6, np.uint8)
    assert (MA.quantise(cell, prgb) == 15).all()          # the old hole
    got = MA.quantise(cell, prgb, exclude=km)
    assert not km[got].any()


def test_requantise_picks_a_palette_that_has_the_dark():
    sky = _pal({1: _c565(160, 200, 230), 15: 0, 58: _c565(57, 74, 66)})
    dark = _pal({1: _c565(16, 16, 16), 2: _c565(8, 16, 8), 3: _c565(200, 200, 200)})
    prgbs = [MA.palette_rgb(dark), MA.palette_rgb(sky)]
    km = [MA.keyed_entries(dark), MA.keyed_entries(sky)]
    cell = np.full((16, 16, 3), 8, np.uint8)
    opq = np.ones((16, 16), bool)
    p, idx, err = MA.nokey_requantise(cell, opq, 1, prgbs, km)
    assert p == 0 and err < 10 and not km[0][idx].any()
    # the slot's own palette is kept when nothing beats it clearly
    cell2 = np.full((16, 16, 3), 57, np.uint8)
    p2, _i, _e = MA.nokey_requantise(cell2, opq, 1, prgbs, km)
    assert p2 == 1
