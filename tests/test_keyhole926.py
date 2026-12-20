"""BUILD 926: the Honey Bee Inn keyhole (onna_5) keeps its original pan."""
import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.dirname(_nx_os.path.abspath(__file__)))
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)

import ff7nx_ws as WS


def rng(l, r):
    return {'left': l, 'top': -192, 'right': r, 'bottom': 192}


def test_the_keyhole_gets_its_own_range_back():
    before = {'onna_5': rng(-400, 400), 'onna_52': rng(-320, 320)}
    now = {'onna_5': dict(rng(-266, 266), top=-180), 'onna_52': rng(-266, 266)}
    got = WS.mask_overrides(before, now, env={})
    assert got == {'onna_5': ((-266, 266), dict(rng(-400, 400), top=-180))}


def test_untouched_ranges_and_the_switch():
    b = {'onna_5': rng(-400, 400)}
    assert WS.mask_overrides(b, b, env={}) == {}
    assert WS.mask_overrides({}, {}, env={}) == {}
    assert WS.mask_overrides(b, {'onna_5': rng(-266, 266)},
                             env={WS.NO_MASK_RANGE_ENV: '1'}) == {}
