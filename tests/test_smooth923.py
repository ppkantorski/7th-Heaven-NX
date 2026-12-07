"""BUILD 923: the smooth scripted-movement wrapper (ff7nx_smooth) replays a
cached position only while the model is still where the wrapper left it.

mtnvl3 (the Lifestream's Mt. Nibel bridge) never ended because model 11 was
walking on mtnvl2's last tick: the tick counter runs on across the field
change, mtnvl3's first tick counted as the replay half of the pair, and the
wrapper wrote his mtnvl2 position over his new XYZI start (probe 923 read
him at (8446, -2655) on triangle 35). Runs the wrapper's real words in
arm64emu.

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
import struct
import a64 as A
import arm64emu as E
import ff7nx_smooth as SW

HOST = 0x700000000
CAVE = 0x1200000
SCRATCH = 0x2000000
TICK = 0x2100000
CTX = 0x60000000                 # host block for the guest registers (x25)
ESP = 0x7F00
SITE = SW.MOVE_HOOK
MODEL = 11


def g32(mem, va):
    return struct.unpack('<i', mem.read(HOST + va, 4))[0]


def s32(mem, va, v):
    mem.write(HOST + va, struct.pack('<i', v))


def pos_va(k):
    return SW.EV_BASE + MODEL * SW.EV_STRIDE + SW.POS_OFF + 4 * k


def setup():
    words, entries = SW.build(lambda i: CAVE + 4 * i, SCRATCH, TICK)
    code = {CAVE + 4 * i: w for i, w in enumerate(words)}
    code[SITE] = A.bl(SITE, CAVE + 4 * entries['move'])
    mem = E.Mem()
    mem.write(CTX + SW.GUEST_ESP, struct.pack('<I', ESP))
    mem.write(HOST + ESP, struct.pack("<H", MODEL))   # [esp+4] once the slot is reserved
    return mem, code


def tick(mem, code, now, step=(64 << 12, -32 << 12)):
    """One frame: the movement call site. The stock step (native) moves the
    model by `step` and returns eax = 1. Returns True if it was called."""
    mem.write(TICK, struct.pack('<I', now))
    called = []

    def native(cpu):
        called.append(1)
        for k, d in enumerate(step):
            s32(mem, pos_va(k), g32(mem, pos_va(k)) + d)
        mem.write(CTX + SW.GUEST_EAX, struct.pack('<I', 1))
        esp = struct.unpack('<I', mem.read(CTX + 0x10, 4))[0]
        mem.write(CTX + 0x10, struct.pack('<I', esp + 4))   # callee pops its slot
        for r in range(0, 19):
            cpu.x[r] = E.GARBAGE
    cpu = E.Cpu(mem, native={SW.MOVE_TGT: native})
    cpu.sp = 0x7000000
    for q in range(31):
        cpu.x[q] = 0x1000 + q
    cpu.x[SW.GUEST_REGS] = CTX
    mem.write(CTX + 0x10, struct.pack('<I', ESP - 4))     # caller reserved the slot
    end = cpu.run(SITE, code, start_pc=SITE)
    assert end == SITE + 4
    assert all(cpu.x[q] == 0x1000 + q for q in range(19, 30) if q != SW.GUEST_REGS)
    assert cpu.x[SW.GUEST_REGS] == CTX and cpu.sp == 0x7000000
    return bool(called)


def place(mem, x, y, z=254):
    for k, v in enumerate((x << 12, y << 12, z << 12)):
        s32(mem, pos_va(k), v)


def pos(mem):
    return tuple(g32(mem, pos_va(k)) >> 12 for k in range(3))


def test_a_normal_pair_still_replays():
    mem, code = setup()
    place(mem, 1000, 1000)
    assert tick(mem, code, 10) is True              # real call: midpoint shown
    assert pos(mem)[:2] == (1032, 984)
    assert tick(mem, code, 11) is False             # replay: the final position
    assert pos(mem)[:2] == (1064, 968)
    assert tick(mem, code, 12) is True              # and real again
    assert pos(mem)[:2] == (1096, 952)


def test_a_model_moved_between_the_frames_is_a_real_call():
    """mtnvl2's last tick, then the field change and XYZI, then mtnvl3's
    first tick: the stale pair must not be replayed."""
    mem, code = setup()
    place(mem, 8400, -2630)                         # mtnvl2, mid-walk
    assert tick(mem, code, 500) is True             # its last real call
    place(mem, 4363, -1835)                         # mtnvl3: XYZI
    assert tick(mem, code, 501) is True             # NOT a replay
    assert pos(mem)[:2] == (4363 + 32, -1835 - 16)  # stepped from the new start


def test_height_alone_does_not_cancel_a_replay():
    mem, code = setup()
    place(mem, 1000, 1000, 250)
    assert tick(mem, code, 20) is True
    s32(mem, pos_va(2), (251 << 12) + 77)           # 610b refines z between frames
    assert tick(mem, code, 21) is False


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok', name)
