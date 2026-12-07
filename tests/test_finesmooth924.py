"""BUILD 924: ff7nx_finesmooth -- OFST / SCR2DC cosine eases every frame.

`life` (falling into the Lifestream): OFST type 2 by (0, 122, -2100) over 960
frames at 60 FPS. The stock interpolator's byte angle holds each value for
~7.5 frames and then jumps ~16 units. Runs the cave's real words in arm64emu
with the stock function modelled natively.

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
import struct

import a64 as A
import arm64emu as E
import ff7nx_finesmooth as F

HOST = 0x700000000
CAVE = 0x1200000
CTX = 0x60000000
ESP = 0x7F00
SITE = F.OFST_SITES[2][0]


def call(start, end, frames, step):
    words = F.fine_cave(lambda i: CAVE + 4 * i)
    code = {CAVE + 4 * i: w for i, w in enumerate(words)}
    code[SITE] = A.bl(SITE, CAVE)
    mem = E.Mem()
    mem.write(F.CTX_PTR, struct.pack('<Q', CTX))
    mem.write(CTX + 0x10, struct.pack('<I', ESP))          # return slot
    mem.write(HOST + ESP + 4, struct.pack('<iiii', start, end, frames, step))
    seen = []

    def stock(cpu):
        seen.append(1)
        mem.write(CTX, struct.pack('<i', F.game(start, end, frames, step)))
        esp = struct.unpack('<I', mem.read(CTX + 0x10, 4))[0]
        mem.write(CTX + 0x10, struct.pack('<I', esp + 4))  # callee pops
        for r in range(0, 19):
            cpu.x[r] = E.GARBAGE
    cpu = E.Cpu(mem, native={F.SMOOTH_ARM: stock})
    cpu.sp = 0x7000000
    for q in range(31):
        cpu.x[q] = 0x1000 + q
    end_pc = cpu.run(SITE, code, start_pc=SITE)
    assert end_pc == SITE + 4 and seen == [1]
    assert all(cpu.x[q] == 0x1000 + q for q in range(19, 30))
    assert cpu.sp == 0x7000000
    assert struct.unpack('<I', mem.read(CTX + 0x10, 4))[0] == ESP + 4
    return struct.unpack('<i', mem.read(CTX, 4))[0]


def test_endpoints_are_the_games():
    for s, e in ((0, -2100), (0, 122), (37, -333), (5, 5)):
        assert call(s, e, 960, 0) == F.game(s, e, 960, 0)
        assert call(s, e, 960, 960) == F.game(s, e, 960, 960) == e
    assert call(10, 20, 0, 0) == F.game(10, 20, 0, 0)


def test_every_frame_moves_and_matches_the_model():
    vals = [call(0, -2100, 960, k) for k in range(0, 961, 7)]
    assert vals == [F.model(0, -2100, 960, k) for k in range(0, 961, 7)]
    assert all(b <= a for a, b in zip(vals, vals[1:]))        # monotone
    stock = [F.game(0, -2100, 960, k) for k in range(100, 140)]
    fine = [F.model(0, -2100, 960, k) for k in range(100, 140)]
    assert len(set(stock)) <= 7 and len(set(fine)) >= 30       # 128 vs every frame
    for k in range(0, 961, 13):                                # same curve
        assert abs(F.model(0, -2100, 960, k) - F.game(0, -2100, 960, k)) <= 30


def test_sites_are_the_ones_in_the_dump():
    import nxmap
    main = _nx_os.path.join(_nx_root, 'dump', 'exefs', 'main')
    if not _nx_os.path.exists(main):
        return
    img = nxmap.Main(main).img
    assert F.check_sites(img) == []
    assert F.scroll_sites(img) == [0x9F842C, 0x9F8608, 0x9F86C4]
