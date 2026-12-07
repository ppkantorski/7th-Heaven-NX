#!/usr/bin/env python3
"""ff7nx_finesmooth.py -- the field's smooth (cosine) moves in every-frame
steps instead of 128 per move: OFST model offsets and SCR2DC camera pans.

BUILD 924. `life` (Cloud and Tifa falling into the Lifestream), hardware
2026-12-06: "tifa and cloud when they are falling are moving at very low fps
steps, and the camera jitters a bit instead of smoothly progressing".

WHAT THE ENGINE DOES
====================
The smooth interpolator x86 0x6430F2 (ARM +0x9DC340) eases from `start` to
`end` over `frames`:

    angle = ((step << 12) / frames) / 32 + 128         a BYTE: 128 values
    value = start + ((cos[angle] + 4096) * (end - start)) >> 13

so whatever the move's length, its value changes only 128 times. MEASURED on
the capture: `tifa` s3 / `cloud` s3 run OFST type 2 (smooth) by (0, 122,
-2100) over 480 frames (960 at 60 FPS): the offset holds for ~7.5 frames and
then jumps ~16 units -- the models ride the camera pan up by 3 px a frame for
7 frames and snap back ~24 px (640-wide measure) on the 8th. The camera pan
(`black` s3, SCR2DC to y -333 over 260 frames) is the same function; its
integer lags the curve by up to a few units, which ff7nx_subcam's sub-unit
shift has to make up every frame.

WHAT THIS DOES
==============
One cave wraps the call: it reads the four guest arguments, calls the REAL
function (every guest side effect -- stack, registers, the return helper --
exactly as before), and then, strictly between the first and the last frame,
replaces the result (guest eax) with the same curve evaluated every frame:

    value = start + trunc((end - start) * (1 - cos(pi * step / frames)) / 2)

which is what the byte table samples, truncated toward zero as the >> 13 is.
The first and last frames keep the game's own value, so every move starts and
ends exactly where it did. Applied to:

  * OFST's three smooth calls in field_update_models_positions (x86 0x634789
    / 0x6347ED / 0x634851 -> offsets +0x40/+0x48/+0x50), and
  * the smooth calls of field_update_scripted_bg_movement (SCR2DC), through
    ff7nx_subcam's capture cave where it is installed -- its float and the
    integer then agree to under a unit.

The other users (SHAKE's easing, facing turns) are untouched.

SEVENTH_NX_FINE_SMOOTH=0 leaves the game stock.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import math
import os
import struct

import a64 as A
import ff7nx_audio_cave as AC

ENV = 'SEVENTH_NX_FINE_SMOOTH'
VERSION = 'finesmooth-924'

TRANSLATE = 0x10FC3A0
CTX_PTR = 0x12CE2B0
SMOOTH_ARM = 0x9DC340              # x86 0x6430F2
# field_update_models_positions: OFST type 2, x / y / z. Each is `bl smooth`
# with the result then stored to [w26 + 0xE / 0x16 / 0x1E] (model +0x40 /
# +0x48 / +0x50); `check_sites` proves both before anything is patched.
OFST_SITES = ((0x9D765C, 0x0E), (0x9D77B8, 0x16), (0x9D7914, 0x1E))
# field_update_scripted_bg_movement (x86 0x643D22)
SCROLL_LO, SCROLL_HI = 0x9F7DB0, 0x9F8790
SPAN = 0x80000


def enabled(env=None):
    env = os.environ if env is None else env
    return env.get(ENV, '1').strip().lower() not in ('0', 'off', 'no', 'false')


def _f(v):
    return struct.unpack('<I', struct.pack('<f', v))[0]


def _w(img, va):
    return struct.unpack_from('<I', img, va)[0]


def scvtf_s(rd, rn):                       # SCVTF Sd, Wn
    return 0x1E220000 | (rn << 5) | rd


def fcvtzs_w(rd, rn):                      # FCVTZS Wd, Sn
    return 0x1E380000 | (rn << 5) | rd


def fmadd_s(rd, rn, rm, ra):               # Sd = Sa + Sn * Sm
    return 0x1F000000 | (rm << 16) | (ra << 10) | (rn << 5) | rd


LE, GE = 0xD, 0xA


def _fconst(e, sd, value, tmp=13):
    v = _f(value)
    e(A.movz(tmp, v & 0xFFFF))
    if v >> 16:
        e(A.movk_hi(tmp, v >> 16))
    e(A.fmov_s_from_w(sd, tmp))


def fine_cave(addr):
    """The wrapper, laid out at addr(i). Entered by `bl` from a call site
    (x30 = site + 4) with the guest return slot already pushed (the guest's
    four arguments at esp + 4). x19..x24 are saved; everything else is
    caller-saved at a call site."""
    a = AC.Asm(addr(0), addr)
    e = a.emit
    e(A.stp64_pre(29, 30, 31, -0x40))
    e(A.stp64_off(19, 20, 31, 0x10))
    e(A.stp64_off(21, 22, 31, 0x20))
    e(A.stp64_off(23, 24, 31, 0x30))
    e(A.adrp(19, a.pc(), CTX_PTR & ~0xFFF))
    e(A.ldr64(19, 19, CTX_PTR & 0xFFF))
    e(A.ldr(0, 19, 0x10))                            # guest esp (return slot)
    e(A.add_imm(0, 0, 4))
    e(A.bl(a.pc(), TRANSLATE))
    e(A.ldr(20, 0, 0))                               # start
    e(A.ldr(21, 0, 4))                               # end
    e(A.ldr(22, 0, 8))                               # frames
    e(A.ldr(23, 0, 12))                              # step
    e(A.bl(a.pc(), SMOOTH_ARM))                      # the real one, untouched
    e(A.cmp_imm(22, 0))
    a.bcond('out', LE)
    e(A.cmp_imm(23, 0))
    a.bcond('out', LE)
    e(A.cmp_reg(23, 22))
    a.bcond('out', GE)                               # last frame: the game's
    e(scvtf_s(0, 23))
    e(scvtf_s(1, 22))
    e(A.fdiv_s(3, 0, 1))                             # t = step / frames
    # w = sin^2(t * pi / 2) = (1 - cos(pi t)) / 2
    _fconst(e, 4, math.pi / 2)
    e(A.fmul_s(4, 3, 4))                             # x
    e(A.fmul_s(5, 4, 4))                             # x^2
    _fconst(e, 6, 1.0 / 362880)
    _fconst(e, 7, -1.0 / 5040)
    e(fmadd_s(6, 6, 5, 7))
    _fconst(e, 7, 1.0 / 120)
    e(fmadd_s(6, 6, 5, 7))
    _fconst(e, 7, -1.0 / 6)
    e(fmadd_s(6, 6, 5, 7))
    _fconst(e, 7, 1.0)
    e(fmadd_s(6, 6, 5, 7))
    e(A.fmul_s(6, 6, 4))                             # sin x
    e(A.fmul_s(3, 6, 6))                             # w
    e(A.sub_reg(9, 21, 20))                          # d = end - start
    e(scvtf_s(1, 9))
    e(A.fmul_s(1, 1, 3))
    e(fcvtzs_w(9, 1))                                # trunc toward zero
    e(A.add_reg(9, 9, 20))
    e(A.str_(9, 19, 0))                              # guest eax
    a.label('out')
    e(A.ldp64_off(23, 24, 31, 0x30))
    e(A.ldp64_off(21, 22, 31, 0x20))
    e(A.ldp64_off(19, 20, 31, 0x10))
    e(A.ldp64_post(29, 30, 31, 0x40))
    e(A.ret())
    return a.resolve()


def model(start, end, frames, step):
    """What the cave returns, in Python (tests)."""
    if frames <= 0 or step <= 0 or step >= frames:
        return game(start, end, frames, step)
    import numpy as np
    f32 = np.float32
    t = f32(step) / f32(frames)
    x = f32(t * f32(math.pi / 2))
    x2 = f32(x * x)
    p = f32(1.0 / 362880)
    for c in (-1.0 / 5040, 1.0 / 120, -1.0 / 6, 1.0):
        p = f32(f32(p * x2) + f32(c))
    s = f32(p * x)
    w = f32(s * s)
    v = f32(f32(end - start) * w)
    return int(start + int(v))


def game(start, end, frames, step):
    """x86 0x6430F2 in Python (byte angle, the cos table approximated by
    round(4096 cos)), for comparison."""
    q = int((step << 12) / frames) if frames else 0
    ang = ((q + ((q >> 31) & 31)) >> 5) + 128
    c = int(round(4096 * math.cos(2 * math.pi * (ang & 0xFF) / 256)))
    prod = (c + 4096) * (end - start)
    return start + int(prod / 8192)


def check_sites(img):
    bad = []
    for site, store in OFST_SITES:
        if _w(img, site) != A.bl(site, SMOOTH_ARM):
            bad.append('+0x%X is %08X, not bl smooth' % (site, _w(img, site)))
            continue
        # after the call: ... add w0, w9, #store ; bl translate ; str w24,[x0]
        ok = False
        for k in range(1, 16):
            w = _w(img, site + 4 * k)
            if w == A.add_imm(0, 9, store):
                ok = True
                break
        if not ok:
            bad.append('+0x%X: no store to w26+0x%X after it' % (site, store))
    if _w(img, SMOOTH_ARM) != 0xA9BE4FF4:          # stp x20, x19, [sp,#-0x20]!
        bad.append('smooth interpolator entry is %08X' % _w(img, SMOOTH_ARM))
    return bad


def scroll_sites(img):
    """Every `bl smooth` inside 0x643D22, direct or in ff7nx_subcam's capture
    cave (reached through the capture stubs at the call sites)."""
    out = set()
    for va in range(SCROLL_LO, SCROLL_HI, 4):
        w = _w(img, va)
        if w == A.bl(va, SMOOTH_ARM):
            out.add(va)
            continue
        if (w >> 26) == 0x25:                      # bl somewhere: a stub?
            tgt = va + 4 * (((w & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)
            if not 0 <= tgt < len(img) - 16:
                continue
            # subcam stub: movz w9 ; movz w10 ; b common
            s2 = _w(img, tgt + 8)
            if (s2 >> 26) != 0x05:
                continue
            common = tgt + 8 + 4 * (((s2 & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)
            for k in range(0, 120):
                cva = common + 4 * k
                if cva + 4 > len(img):
                    break
                if _w(img, cva) == A.bl(cva, SMOOTH_ARM):
                    out.add(cva)
    return sorted(out)


def apply_to_nso(src, dest, log=lambda *_: None):
    import nxmap
    import ff7nx_cave
    import cave_space
    blob = open(src, 'rb').read()
    segs, raw = AC.segments(blob)
    text = bytearray(raw[0])
    m = nxmap.Main(src)
    bad = check_sites(m.img)
    if bad:
        raise ValueError('finesmooth: ' + '; '.join(bad))
    scroll = scroll_sites(m.img)
    pool = ff7nx_cave.HolePool(
        text, starts=set(m.arm_starts),
        named=cave_space.named_targets(m.img[cave_space.RODATA:]))
    probe = fine_cave(lambda i: 4 * i)
    runs = pool.take(len(probe), span=SPAN)
    addrs = ff7nx_cave.slots(runs, len(probe))
    words = fine_cave(lambda i: addrs[i])
    placed = ff7nx_cave.link(runs, words)
    for va, word in placed.items():
        if struct.unpack_from('<I', text, va)[0] != 0:
            raise ValueError('finesmooth: padding at +0x%X is not zero' % va)
        struct.pack_into('<I', text, va, word)
    entry = addrs[0]
    sites = [s for s, _ in OFST_SITES] + scroll
    for s in sites:
        struct.pack_into('<I', text, s, A.bl(s, entry))
    raw[0] = bytes(text)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(dest, 'wb') as f:
        f.write(AC.pack(blob, raw, 0))
    log('  fine smooth moves: OFST + SCR2DC cosine eases every frame; cave '
        '+0x%X (%d words, %d hole(s)), %d call(s) (%s=0 disables)'
        % (entry, len(words), len(runs), len(sites), ENV))
    return {'entry': entry, 'sites': sites, 'words': len(words)}
