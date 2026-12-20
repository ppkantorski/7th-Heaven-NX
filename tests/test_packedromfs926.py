"""BUILD 926: the packed RomFS for Switch 2 / kaiHEN (ff7nx_packedromfs).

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
import random
import shutil
import struct
import subprocess

import pytest

import ff7nx_packedromfs as P

TID = '0100A5B00BDC6000'
REF = shutil.which('build_romfs') or next(
    (p for p in ('/opt/devkitpro/tools/bin/build_romfs',) if os.path.isfile(p)),
    None)


def put(root, rel, data=b''):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def image(folder):
    return b''.join(open(os.path.join(folder, n), 'rb').read()
                    for n in sorted(os.listdir(folder)))


def lookup(img, path):
    """Open a file as the console does: hash, bucket, chain."""
    h = struct.unpack_from('<10Q', img)
    u32 = lambda o: struct.unpack_from('<I', img, o)[0]          # noqa: E731

    def find(table_hash, hash_size, table, name_at, name_len_at, next_at,
             parent, name):
        at = u32(table_hash + 4 * (P._hash(parent, name) % (hash_size // 4)))
        while at != P.NONE:
            e = table + at
            n = u32(e + name_len_at)
            if u32(e) == parent and img[e + name_at:e + name_at + n] == name:
                return at
            at = u32(e + next_at)
        return None
    parent = 0
    *dirs, leaf = path.encode().split(b'/')
    for d in dirs:
        parent = find(h[1], h[2], h[3], 0x18, 0x14, 0x10, parent, d)
        if parent is None:
            return None
    at = find(h[5], h[6], h[7], 0x20, 0x1C, 0x18, parent, leaf)
    if at is None:
        return None
    off, size = struct.unpack_from('<2Q', img, h[7] + at + 8)
    return img[h[9] + off:h[9] + off + size]


def sample(root, n=400):
    rnd = random.Random(926)
    for i in range(n):
        d = '/'.join(rnd.choice(('ff7', 'data', 'a', 'Bb', 'lang-en', 'a.b'))
                     for _ in range(rnd.randrange(4)))
        put(root, (d + '/' if d else '') + 'F%d_%s.lgp' % (i, 'x' * (i % 7)),
            rnd.randbytes(rnd.choice((0, 1, 15, 16, 17, 900, 5000))))


def test_every_file_is_found_and_whole(tmp_path):
    src = tmp_path / 'src'
    sample(src)
    files = P._walk(str(src))
    P.write_image(files, str(tmp_path / 'bin'), part_size=4096 * 64)
    names = sorted(os.listdir(tmp_path / 'bin'))
    assert len(names) > 1 and names[0] == '00'
    assert all(os.path.getsize(tmp_path / 'bin' / n) == 4096 * 64
               for n in names[:-1])
    img = image(tmp_path / 'bin')
    for rel, p in files.items():
        assert lookup(img, rel) == open(p, 'rb').read()
    assert lookup(img, 'ff7/nothing') is None


@pytest.mark.skipif(REF is None, reason='needs devkitPro build_romfs')
def test_identical_to_build_romfs(tmp_path):
    src = tmp_path / 'src'
    sample(src)
    P.write_image(P._walk(str(src)), str(tmp_path / 'bin'))
    subprocess.run([REF, str(src), str(tmp_path / 'ref')], check=True,
                   stdout=subprocess.DEVNULL)
    assert image(tmp_path / 'bin') == (tmp_path / 'ref').read_bytes()


def test_part_size_grows_to_stay_within_the_limit(tmp_path):
    put(tmp_path / 's', 'a', bytes(100000))
    P.write_image(P._walk(str(tmp_path / 's')), str(tmp_path / 'bin'),
                  part_size=256)
    assert len(os.listdir(tmp_path / 'bin')) <= P.MAX_PARTS


def tree(tmp_path):
    d, s = tmp_path / 'dump' / 'romfs', tmp_path / 'sdout'
    t = s / 'atmosphere' / 'contents' / TID
    put(d, 'ff7/Data/Menu.lgp', b'stock')
    put(d, 'ff7/Data/keep.bin', b'keep')
    put(t, 'romfs/ff7/data/menu.LGP', b'modded')
    put(t, 'romfs/ff7/data/new/x.ogg', b'new')
    put(t, 'romfs/ff7/.DS_Store', b'junk')
    put(t, 'exefs/main', b'main')
    put(t, 'exefs/.DS_Store', b'junk')
    return d, s


def test_layout_and_letter_case(tmp_path):
    d, s = tree(tmp_path)
    before = P._walk(str(s))
    out = P.build(str(s), str(d), TID)
    top = os.path.join(out, 'kaihen', 'contents', TID)
    assert sorted(os.listdir(top)) == ['exefs', 'romfs.bin', 'romfs.replace']
    assert os.path.getsize(os.path.join(top, 'romfs.replace')) == 0
    assert os.listdir(os.path.join(top, 'exefs')) == ['main']
    img = image(os.path.join(top, 'romfs.bin'))
    assert lookup(img, 'ff7/Data/Menu.lgp') == b'modded'
    assert lookup(img, 'ff7/data/menu.LGP') is None
    assert lookup(img, 'ff7/Data/keep.bin') == b'keep'
    assert lookup(img, 'ff7/Data/new/x.ogg') == b'new'
    assert b'junk' not in img
    assert P._walk(str(s)) == before                      # sdout untouched
    assert P.build(str(s), str(d), TID) == out            # and again


def test_failures_leave_nothing_half_written(tmp_path, monkeypatch):
    d, s = tree(tmp_path)
    logs = []
    assert P.build(str(s), None, TID, logs.append) is None
    monkeypatch.setattr(P.shutil, 'disk_usage',
                        lambda _p: type('U', (), {'free': 10})())
    assert P.build(str(s), str(d), TID, logs.append) is None
    assert any('GB free' in x for x in logs)
    monkeypatch.undo()
    monkeypatch.setattr(P, 'write_image', lambda *a, **k: 1 / 0)
    assert P.build(str(s), str(d), TID, logs.append) is None
    assert sorted(os.listdir(tmp_path)) == ['dump', 'sdout']


def test_off_by_default():
    assert not P.enabled({})
    assert P.enabled({P.ENV: '1'})
