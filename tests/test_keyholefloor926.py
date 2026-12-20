"""BUILD 926: onna_5's invisible walker gets an open floor of his own."""
import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.dirname(_nx_os.path.abspath(__file__)))
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)

import struct  # noqa: E402

import pytest  # noqa: E402

import ff7nx_keyholefloor as K  # noqa: E402

DUMP = _nx_os.path.join(_nx_root, 'dump', 'romfs', 'ff7', 'workingdir', 'data',
                        'field', 'flevel.lgp')


@pytest.fixture(scope='module')
def archive():
    import lgp
    if not _nx_os.path.exists(DUMP):
        pytest.skip('no dump')
    return lgp.Archive(DUMP)


def _run(archive, payloads=None):
    import lgp
    payloads = {} if payloads is None else payloads
    st = K.apply_to_flevel(archive, payloads,
                           encode=lambda raw: b'\0' * 4 + lgp.lzs_compress(raw)
                           if hasattr(lgp, 'lzs_compress')
                           else archive.encode_field(raw))
    out = {n: lgp.split_sections(lgp.lzs_decompress(p[4:]))
           for n, p in payloads.items()}
    return st, payloads, out


def test_only_the_floor_the_radius_and_the_entries_change(archive):
    import lgp
    st, payloads, out = _run(archive)
    assert st == {'names': [K.DOOR, K.ROOM], 'refused': []}
    old = {n: lgp.split_sections(archive.decompressed(archive.index[n]))
           for n in out}
    changed = {(n, i) for n in out for i in range(9) if out[n][i] != old[n][i]}
    assert changed == {(K.ROOM, K.SCRIPT), (K.ROOM, K.MESH), (K.DOOR, K.SCRIPT)}
    a, b = old[K.ROOM][K.SCRIPT], out[K.ROOM][K.SCRIPT]
    assert [(x, y) for x, y in zip(a, b) if x != y] == [(0, K.RADIUS)]
    a, b = old[K.DOOR][K.SCRIPT], out[K.DOOR][K.SCRIPT]
    assert len(a) == len(b)
    want = []
    for was, (x, y), _d, n in K.ENTRIES:
        p, q = (struct.pack('<hhH', *at)
                for at in (was, (x, y, K.triangle_at(x, y))))
        want += [(i, j) for i, j in zip(p, q) if i != j] * n
    assert sorted((x, y) for x, y in zip(a, b) if x != y) == sorted(want)
    # the old triangles and their links are untouched
    m, w = old[K.ROOM][K.MESH], out[K.ROOM][K.MESH]
    cut = 4 + 24 * K.NTRI
    assert struct.unpack_from('<I', w)[0] == K.NTRI + 2
    assert w[4:cut] == m[4:cut] and w[cut + 48:-12] == m[cut:]
    assert len(w) == 4 + 30 * (K.NTRI + 2)
    # twice changes nothing more
    st2, _p, _o = _run(archive, payloads)
    assert st2 == {'names': [], 'refused': []}


def test_new_floor_is_well_formed():
    (t0, l0), (t1, l1) = K.pad()

    def edge(t, i):
        return {t[i], t[(i + 1) % 3]}
    i, j = l0.index(K.NTRI + 1), l1.index(K.NTRI)
    assert edge(t0, i) == edge(t1, j)
    assert sorted(l0)[:2] == sorted(l1)[:2] == [-1, -1]


def test_all_or_nothing(archive, monkeypatch):
    monkeypatch.setattr(K, 'ENTRIES', ((-289, 217, 15, 28, 3),))
    st, payloads, _out = _run(archive)
    assert payloads == {} and st['names'] == [] and len(st['refused']) == 1


def test_switch(archive, monkeypatch):
    monkeypatch.setenv(K.OFF_ENV, '1')
    assert _run(archive)[1] == {}


def _view(x, y, z):
    """Where onna_5's camera (section 2, zoom 614) sees the walker. The
    height added to his is section 8's 80."""
    z += 80
    d = (-10 * x + 4095 * y + 54 * z) / 4096 + 767
    return ((4095 * x + 9 * y) / 4096 * 614 / d,
            ((-x + 54 * y - 4096 * z) / 4096 + 170) * 614 / d)


def test_view_moves_up_and_down_as_fast_as_sideways():
    def z(y):
        return K.SLOPE * y + K.TILT
    for y in range(130, 240, 10):
        here = _view(0, y, z(y))
        side = _view(1, y, z(y))[0] - here[0]
        up = here[1] - _view(0, y + 1, z(y + 1))[1]
        # the walk step keeps the length of his stride along the slope
        assert 0.8 < up / side / (1 + K.SLOPE ** 2) ** .5 < 1
    # the floor reaches past the whole picture on every side
    for (x, y), sx in zip(K.QUAD, (-1, -1, 1, 1)):
        vx, vy = _view(x, y, z(y))
        assert sx * vx > 240 and abs(vy) > 72
    # and the view starts where the original game starts it
    for was, (x, y), _d, _n in K.ENTRIES:
        a, b = _view(was[0], was[1], 25), _view(x, y, z(y))
        assert abs(a[0] - b[0]) < 1 and abs(a[1] - b[1]) < 1


def test_the_view_makes_no_footsteps(archive):
    import ff7nx_fieldsteps_data as FD
    import ff7nx_stepsextra as SE
    wood = '[onna_5_159]\nsequential = [ 5000, 5001 ]\n'
    r = FD.parse_configs([wood, SE.config_text({})], DUMP)
    assert r == {('onna_5', None): (0,)}
    silent = FD._trailer({None: (FD.SILENT_BASE, 0)})
    assert silent[FD.HEADER.size] == 0xFF
