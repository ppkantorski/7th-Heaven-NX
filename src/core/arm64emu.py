#!/usr/bin/env python3
"""
arm64emu.py -- a tiny ARM64 interpreter, just wide enough to execute the
dispatcher caves.

The point is to run the ACTUAL ENCODED WORDS rather than an idealised model of
them, so an encoding mistake shows up as a wrong result and not as a passing
test. Any instruction outside the supported subset raises, which also serves as
a check that the emitters never emit anything unexpected.

The translator call at 0x10FC3A0 is intercepted. On return it deliberately
fills every caller-saved register with garbage, which is what makes this a real
test of the AAPCS argument the caves rest on: if a cave depended on x1-x18 or
x30 surviving the call, it would fail here.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

import struct

TRANSLATE = 0x10FC3A0
M64 = (1 << 64) - 1
M32 = 0xFFFFFFFF
GARBAGE = 0xDEADBEEFCAFEF00D


class Udf(Exception):
    """`udf #0` executed -- a deliberate trap (ff7nx_frameprobe's dump)."""


class Unsupported(Exception):
    pass


PAGE = 0x1000


class Mem:
    """
    Sparse page-backed memory over a 64-bit address space. Untouched bytes read
    as zero. Paged rather than per-byte because the differential test executes
    the caves tens of thousands of times and a dict-per-byte made that too slow
    to run as part of the normal check.
    """

    __slots__ = ('pages',)

    def __init__(self):
        self.pages = {}

    def _page(self, addr):
        p = addr // PAGE
        pg = self.pages.get(p)
        if pg is None:
            pg = self.pages[p] = bytearray(PAGE)
        return pg, addr - p * PAGE

    def read(self, addr, n):
        pg, o = self._page(addr)
        if o + n <= PAGE:
            return bytes(pg[o:o + n])
        return b''.join(self.read(addr + i, 1) for i in range(n))

    def write(self, addr, data):
        n = len(data)
        pg, o = self._page(addr)
        if o + n <= PAGE:
            pg[o:o + n] = data
            return
        for i, v in enumerate(data):
            p2, o2 = self._page(addr + i)
            p2[o2] = v

    def u(self, addr, n):
        return int.from_bytes(self.read(addr, n), 'little')

    def setu(self, addr, val, n):
        self.write(addr, (val & ((1 << (8 * n)) - 1)).to_bytes(n, 'little'))


def s64(v):
    v &= 0xFFFFFFFFFFFFFFFF
    return v - (1 << 64) if v & (1 << 63) else v


def s32(v):
    v &= M32
    return v - (1 << 32) if v & 0x80000000 else v


def s16(v):
    v &= 0xFFFF
    return v - (1 << 16) if v & 0x8000 else v


def s8(v):
    v &= 0xFF
    return v - (1 << 8) if v & 0x80 else v


class Cpu:
    def __init__(self, mem, host_base=0x700000000, native=None, paged=False):
        self.x = [0] * 32
        # S/D register file, raw 32-bit patterns. NOT `self.v` -- that is the
        # overflow flag, and the collision silently broke the flag word.
        self.fp = [0] * 32
        self.mem = mem
        self.n = self.z = self.c = self.v = 0
        self.host_base = host_base
        # See guest_to_host(). Off by default so the existing suites, which
        # were all written against the flat model and only ever translate a
        # complete effective address, keep working unchanged.
        self.paged = paged
        # {address: callable(cpu)} for calls this interpreter does not
        # execute but a cave legitimately makes -- the Switch port's native
        # dispatcher, for one. The callback stands in for the real thing and
        # is free to touch registers and memory exactly as it would.
        self.native = dict(native or {})
        self.translate_calls = 0
        # ff7nx_frameprobe: the hardware counter and the TLS base. Each
        # `mrs cntpct_el0` returns `cntpct` and then advances it by
        # `cntpct_step`, so a test controls every reading.
        self.cntpct = 0
        self.cntpct_step = 0
        self.tls = 0
        self.sp = 0
        self.executed = 0
        self._block_lo = self._block_hi = None
        self._code = None

    # ---- register access; x31 reads as zero, writes are discarded --------
    def get(self, r, w=False):
        v = self.sp if r == 31 else self.x[r]
        return v & M32 if w else v & M64

    def set(self, r, val, w=False):
        if r == 31:
            return
        self.x[r] = (val & M32) if w else (val & M64)

    def get_sp(self):
        return self.sp

    def _setflags32(self, a, b, res, sub):
        self.n = 1 if res & 0x80000000 else 0
        self.z = 1 if (res & M32) == 0 else 0
        if sub:
            self.c = 1 if (a & M32) >= (b & M32) else 0
            self.v = 1 if (s32(a) - s32(b)) != s32(res) else 0
        else:
            self.c = 1 if (a & M32) + (b & M32) > M32 else 0
            self.v = 1 if (s32(a) + s32(b)) != s32(res) else 0

    def cond(self, c):
        n, z, cc, v = self.n, self.z, self.c, self.v
        base = {0: z, 1: not z, 2: cc, 3: not cc, 4: n, 5: not n,
                6: v, 7: not v, 8: cc and not z, 9: not (cc and not z),
                10: n == v, 11: n != v, 12: not z and n == v,
                13: z or n != v, 14: True, 15: True}[c]
        return bool(base)

    # ------------------------------------------------------------------ run
    def run(self, base, words, max_steps=100000, stop_at=None, start_pc=None,
            code=None):
        """
        Execute `words` placed at `base`. Returns the address branched to once
        control leaves the block (that is how the cave's exit is observed).

        `start_pc`, if given, is where execution actually begins (must still
        lie within [base, base+4*len(words))); it defaults to `base`. This
        exists for testing a real multi-cave layout where one shared
        subroutine sits at a lower address than the site under test: the
        whole region has to be one contiguous `words` array (bl/adrp/b are
        all PC-relative against real addresses), but execution starts at the
        site's own entry point, not at the start of the array.

        `code`, if given, replaces both: a {address: word} map for a cave that
        is NOT contiguous -- one chained through reclaimed alignment padding.
        Execution then follows the real addresses, `b`s between runs and all,
        and leaves when the pc lands on an address the map does not hold. This
        is the only way to test such a cave honestly: the addresses ARE the
        thing under test, since every branch, adrp and label in it resolved
        against them.
        """
        # Convenience for callers validating emitted padding caves: accepting
        # the address->word map in `words` keeps the long-standing call shape
        # while still executing every real bridge address.
        if code is None and isinstance(words, dict):
            code = words
        if code is not None:
            pc = base if start_pc is None else start_pc
            if pc not in code:
                raise Unsupported('entry 0x%X is not in the code map' % pc)
            self._block_lo = min(code)
            self._block_hi = max(code) + 4
            self._code = code
            for _ in range(max_steps):
                if pc not in code:
                    return pc
                if stop_at is not None and pc == stop_at:
                    return pc
                self.executed += 1
                nxt = self.step(code[pc], pc)
                pc = nxt if nxt is not None else pc + 4
            raise Unsupported('did not terminate')
        lo, hi = base, base + 4 * len(words)
        self._block_lo, self._block_hi = lo, hi
        self._code = None
        pc = base if start_pc is None else start_pc
        if not (lo <= pc < hi):
            raise Unsupported('start_pc 0x%X is outside the block [0x%X, 0x%X)'
                              % (pc, lo, hi))
        for _ in range(max_steps):
            if not (lo <= pc < hi):
                return pc
            if stop_at is not None and pc == stop_at:
                return pc
            w = words[(pc - lo) // 4]
            self.executed += 1
            nxt = self.step(w, pc)
            pc = nxt if nxt is not None else pc + 4
        raise Unsupported('did not terminate')

    def step(self, w, pc):
        g, s = self.get, self.set

        rd = w & 0x1F
        rn = (w >> 5) & 0x1F
        rm = (w >> 16) & 0x1F

        if w == 0x00000000:                                   # udf #0
            raise Udf('udf at 0x%X' % pc)
        if w == 0xD40004C1:                                   # svc #0x26 (Break)
            raise Udf('svcBreak at 0x%X' % pc)
        if (w & 0xFFFFFFE0) == 0xD53BE020:                    # mrs Xt,cntpct_el0
            self.set(rd, self.cntpct)
            self.cntpct += self.cntpct_step
            return None
        if (w & 0xFFFFFFE0) == 0xD53BD060:                    # mrs Xt,tpidrro_el0
            self.set(rd, self.tls)
            return None
        if (w & 0xFFE00C00) == 0xDA800400:                    # csneg Xd,Xn,Xm,c
            cond = (w >> 12) & 0xF
            vn = 0 if rn == 31 else self.x[rn]
            vm = 0 if rm == 31 else self.x[rm]
            self.set(rd, vn if self.cond(cond) else (-vm) & M64)
            return None
        if (w & 0xFFFFFC00) == 0x9E670000:                    # fmov Dd, Xn
            self.fp[rd] = (0 if rn == 31 else self.x[rn]) & M64
            return None
        if (w & 0xFFFFFC00) == 0x9E790000:                    # fcvtzu Xd, Dn
            v = struct.unpack('<d', struct.pack('<Q', self.fp[rn] & M64))[0]
            if v != v or v <= 0:
                r = 0
            else:
                r = min((1 << 64) - 1, int(v)) if v != float('inf') \
                    else (1 << 64) - 1
            self.set(rd, r & M64)
            return None
        if (w & 0xFFFFFC00) == 0x9E780000:                    # fcvtzs Xd, Dn
            v = struct.unpack('<d', struct.pack('<Q', self.fp[rn] & M64))[0]
            if v != v:
                r = 0
            else:
                r = max(-(1 << 63), min((1 << 63) - 1, int(v)))
            self.set(rd, r & M64)
            return None
        if (w & 0xFFE00C00) == 0xFC000C00:                    # str Dt,[Xn,#i]!
            imm = (w >> 12) & 0x1FF
            if imm & 0x100:
                imm -= 0x200
            addr = ((self.sp if rn == 31 else self.x[rn]) + imm) & M64
            self.mem.setu(addr, self.fp[rd] & M64, 8)
            if rn == 31:
                self.sp = addr
            else:
                self.x[rn] = addr
            return None
        if (w & 0xFFC00000) == 0xA8800000:                    # stp Xa,Xb,[Xn],#i
            imm = (w >> 15) & 0x7F
            if imm & 0x40:
                imm -= 0x80
            rt2 = (w >> 10) & 0x1F
            addr = self.sp if rn == 31 else self.x[rn]
            self.mem.setu(addr, 0 if rd == 31 else self.x[rd], 8)
            self.mem.setu(addr + 8, 0 if rt2 == 31 else self.x[rt2], 8)
            if rn == 31:
                self.sp = (addr + imm * 8) & M64
            else:
                self.x[rn] = (addr + imm * 8) & M64
            return None
        if (w & 0xFFFFFFE0) == 0xD53B4200:                    # mrs Xt,nzcv
            self.set(rd, (self.n << 31) | (self.z << 30) |
                     (self.c << 29) | (self.v << 28))
            return None
        if (w & 0xFFFFFFE0) == 0xD51B4200:                    # msr nzcv,Xt
            value = self.get(rd)
            self.n = (value >> 31) & 1
            self.z = (value >> 30) & 1
            self.c = (value >> 29) & 1
            self.v = (value >> 28) & 1
            return None

        # In the DATA-PROCESSING register forms below, register 31 is the
        # ZERO register, not SP. `self.get` maps 31 to SP because every form
        # this interpreter previously decoded was an addressing one, where it
        # is. Reading `wzr` as the stack pointer turns `mov wN, wM` (encoded
        # as `orr wN, wzr, wM`) into garbage, so these handlers -- and only
        # these -- use a zero-aware read.
        def gz(r, wide=True):
            return 0 if r == 31 else self.get(r, wide)

        if w == 0xD503201F:                                  # nop
            return None

        # ---- the handful of forms the 360-degree movement cave needs.
        # Each is decoded exactly, not approximated: an FP load moves a raw
        # 32-bit pattern, `fsub` is real IEEE single arithmetic done through
        # struct, and `fcvtzs` truncates toward zero exactly as the hardware
        # does. test_analog_cave.py checks all three against Python floats.
        if (w & 0xFFC00000) == 0xBD400000:                    # ldr St,[Xn,#i]
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 4)
            self.fp[rd] = self.mem.u(a, 4)
            return None
        if (w & 0xFFC00000) == 0xBD000000:                    # str St,[Xn,#i]
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 4)
            self.mem.setu(a, self.fp[rd], 4)
            return None
        if (w & 0xFFFFFC00) == 0x1E21C000:                    # fsqrt Sd,Sn
            # BUILD 561 (ff7nx_coaster aim). IEEE single sqrt, correctly
            # rounded: Python's double sqrt of a float32 value rounded back to
            # float32 is exact for this (a double carries > 2*24+2 bits).
            import math
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            r = math.sqrt(x) if x >= 0 else float('nan')
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', r))[0]
            return None
        if (w & 0xFFE01FE0) == 0x1E201000:                    # fmov Sd,#imm
            # The 8-bit immediate expands as ARM defines it:
            #   a : ~b : Replicate(b,5) : c : d : e : f : g : h : Zeros(19)
            # Only 256 values exist; a64.fmov_s_imm builds them the same way
            # and test_voice_gain.py checks that encoder against capstone.
            imm8 = (w >> 13) & 0xFF
            sign, b = (imm8 >> 7) & 1, (imm8 >> 6) & 1
            self.fp[rd] = ((sign << 31) | ((b ^ 1) << 30)
                           | ((0x1F if b else 0) << 25)
                           | ((imm8 & 0x3F) << 19))
            return None
        if (w & 0xFFC00000) == 0xFD000000:                    # str Dt,[Xn,#i]
            # BUILD 847 (ff7nx_fieldpace booster): the frame counter double.
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 8)
            self.mem.setu(a, self.fp[rd] & M64, 8)
            return None
        if (w & 0xFFC00000) == 0xFD400000:                    # ldr Dt,[Xn,#i]
            # BUILD 611 (ff7nx_pointers): the x87 stack slot, a double.
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 8)
            self.fp[rd] = self.mem.u(a, 8)
            return None
        if (w & 0xFFFFFC00) == 0x1E624000:                    # fcvt Sd,Dn
            x = struct.unpack('<d', struct.pack('<Q', self.fp[rn] & M64))[0]
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x))[0]
            return None
        if (w & 0xFFFFFC00) == 0x1E240000:                    # fcvtas Wd,Sn
            # BUILD 613: round to nearest, ties AWAY from zero (C round()).
            import math
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn] & M32))[0]
            if math.isnan(x):
                v = 0
            else:
                v = int(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)
                v = max(-(1 << 31), min((1 << 31) - 1, v))
            return s(rd, v & M32, True)
        if (w & 0xFFFFFC00) == 0x1E380000:                    # fcvtzs Wd,Sn
            import math
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn] & M32))[0]
            if math.isnan(x):
                v = 0
            else:
                v = max(-(1 << 31), min((1 << 31) - 1, int(x)))
            return s(rd, v & M32, True)
        if (w & 0xFFFFFC00) == 0x1E220000:                    # scvtf Sd,Wn
            # BUILD 610 (ff7nx_campos). Signed; exact in a double, then one
            # rounding to single, as the hardware does.
            x = float(s32(g(rn, True)))
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x))[0]
            return None
        if (w & 0xFFFF0000) == 0x1E020000 and (w >> 10) & 0x3F >= 32:
            # scvtf Sd, Wn, #fbits  (fixed point; scale = 64 - fbits)
            fbits = 64 - ((w >> 10) & 0x3F)
            x = float(s32(g(rn, True))) / (1 << fbits)
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x))[0]
            return None
        if (w & 0xFFFFFC00) == 0x1E230000:                    # ucvtf Sd,Wn
            x = float(g(rn, True))
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E200800:                    # fmul Sd,Sn,Sm
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            y = struct.unpack('<f', struct.pack('<I', self.fp[rm]))[0]
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x * y))[0]
            return None
        if (w & 0xFFE08000) == 0x1F000000:                    # fmadd Sd,Sn,Sm,Sa
            # BUILD 924. Fused: the f32 x f32 product is exact in f64.
            ra = (w >> 10) & 0x1F
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            y = struct.unpack('<f', struct.pack('<I', self.fp[rm]))[0]
            z = struct.unpack('<f', struct.pack('<I', self.fp[ra]))[0]
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x * y + z))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E202800:                    # fadd Sd,Sn,Sm
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            y = struct.unpack('<f', struct.pack('<I', self.fp[rm]))[0]
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x + y))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E203800:                    # fsub Sd,Sn,Sm
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            y = struct.unpack('<f', struct.pack('<I', self.fp[rm]))[0]
            self.fp[rd] = struct.unpack('<I', struct.pack('<f', x - y))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E201800:                    # fdiv Sd,Sn,Sm
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            y = struct.unpack('<f', struct.pack('<I', self.fp[rm]))[0]
            self.fp[rd] = struct.unpack(
                '<I', struct.pack('<f', 0.0 if y == 0 else x / y))[0]
            return None
        if (w & 0xFF800000) == 0xD2800000:                    # movz Xd,#i,lsl #hw
            hw = (w >> 21) & 3
            self.set(rd, ((w >> 5) & 0xFFFF) << (16 * hw))
            return None
        if (w & 0xFF800000) == 0xF2800000:                    # movk Xd,#i,lsl #hw
            hw = (w >> 21) & 3
            m = 0xFFFF << (16 * hw)
            self.set(rd, (self.x[rd] & ~m & M64) | (((w >> 5) & 0xFFFF)
                                                     << (16 * hw)))
            return None
        if (w & 0xFFE0FC00) == 0x1E602000:                    # fcmp Dn,Dm
            x = struct.unpack('<d', struct.pack('<Q', self.fp[rn] & M64))[0]
            y = struct.unpack('<d', struct.pack('<Q', self.fp[rm] & M64))[0]
            if x != x or y != y:
                self.n, self.z, self.c, self.v = 0, 0, 1, 1
            else:
                self.n = int(x < y)
                self.z = int(x == y)
                self.c = int(x >= y)
                self.v = 0
            return None
        if (w & 0xFFE0FC00) == 0x1E202000:                    # fcmp Sn,Sm
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            y = struct.unpack('<f', struct.pack('<I', self.fp[rm]))[0]
            if x != x or y != y:       # unordered: N=0,Z=0,C=1,V=1
                self.n, self.z, self.c, self.v = 0, 0, 1, 1
            else:
                self.n = int(x < y)
                self.z = int(x == y)
                self.c = int(x >= y)
                self.v = 0
            return None
        if (w & 0xFFE00C00) == 0x1E200C00:                    # fcsel Sd,Sn,Sm,c
            cond = (w >> 12) & 0xF
            self.fp[rd] = self.fp[rn] if self.cond(cond) else self.fp[rm]
            return None
        if (w & 0xFFFFFC00) == 0x1E260000:                    # fmov Wd,Sn
            return s(rd, self.fp[rn], True)
        if (w & 0xFFFFFC00) == 0x1E270000:                    # fmov Sd,Wn
            # Wn 31 is wzr (BUILD 739: `fmov s0, wzr` is the ambient gain 0)
            self.fp[rd] = 0 if rn == 31 else g(rn, True)
            return None
        # ---- double precision -------------------------------------------
        # The recompiler keeps the x87 stack in doubles, so the reciprocal
        # caves work in D registers rather than S.
        if (w & 0xFFFFFC00) == 0x1E630000:                    # ucvtf Dd,Wn
            self.fp[rd] = struct.unpack(
                '<Q', struct.pack('<d', float(g(rn, True))))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E602800:                    # fadd Dd,Dn,Dm
            x = struct.unpack('<d', struct.pack('<Q', self.fp[rn] & M64))[0]
            y = struct.unpack('<d', struct.pack('<Q', self.fp[rm] & M64))[0]
            self.fp[rd] = struct.unpack('<Q', struct.pack('<d', x + y))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E603800:                    # fsub Dd,Dn,Dm
            x = struct.unpack('<d', struct.pack('<Q', self.fp[rn] & M64))[0]
            y = struct.unpack('<d', struct.pack('<Q', self.fp[rm] & M64))[0]
            self.fp[rd] = struct.unpack('<Q', struct.pack('<d', x - y))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E600800:                    # fmul Dd,Dn,Dm
            x = struct.unpack('<d', struct.pack('<Q', self.fp[rn]))[0]
            y = struct.unpack('<d', struct.pack('<Q', self.fp[rm]))[0]
            self.fp[rd] = struct.unpack('<Q', struct.pack('<d', x * y))[0]
            return None
        if (w & 0xFFE0FC00) == 0x1E601800:                    # fdiv Dd,Dn,Dm
            x = struct.unpack('<d', struct.pack('<Q', self.fp[rn]))[0]
            y = struct.unpack('<d', struct.pack('<Q', self.fp[rm]))[0]
            self.fp[rd] = struct.unpack(
                '<Q', struct.pack('<d', 0.0 if y == 0 else x / y))[0]
            return None
        if (w & 0xFFFF0000) == 0x1E180000:                    # fcvtzs Wd,Sn,#f
            fbits = 64 - ((w >> 10) & 0x3F)
            x = struct.unpack('<f', struct.pack('<I', self.fp[rn]))[0]
            v = x * (1 << fbits)
            v = int(v) if v >= 0 else -int(-v)                # toward zero
            v = max(-0x80000000, min(0x7FFFFFFF, v))
            return s(rd, v, True)
        if (w & 0xFFE0FC00) == 0x1AC00C00:                    # sdiv Wd,Wn,Wm
            n_, d_ = s32(gz(rn)), s32(gz(rm))
            if d_ == 0:
                return s(rd, 0, True)
            q = abs(n_) // abs(d_)
            return s(rd, q if (n_ < 0) == (d_ < 0) else -q, True)
        if (w & 0xFFE0FC00) == 0x4A000000:                    # eor Wd,Wn,Wm
            return s(rd, gz(rn) ^ gz(rm), True)
        if (w & 0xFFE0FC00) == 0x2A000000:                    # orr Wd,Wn,Wm
            return s(rd, gz(rn) | gz(rm), True)
        if (w & 0xFFE0FC00) == 0xAA000000:                    # orr Xd,Xn,Xm
            a = 0 if rn == 31 else g(rn)
            b = 0 if rm == 31 else g(rm)
            return self._wr64(rd, a | b)
        if (w & 0xFFE0FC00) == 0x4B000000:                    # sub Wd,Wn,Wm
            return s(rd, gz(rn) - gz(rm), True)
        # 0xFFC00000, not 0xFF800000: bit 22 is the `lsl #12` flag, and a
        # looser mask silently swallowed `sub Wd,Wn,#imm,lsl #12` and applied
        # the immediate unshifted -- which turned (x-4096) into (x-1) in the
        # limit-aura cave and nowhere else.
        if (w & 0xFFC00000) == 0x51000000:                    # sub Wd,Wn,#imm
            return s(rd, gz(rn) - ((w >> 10) & 0xFFF), True)
        if (w & 0xFFE00000) == 0x0B000000:                    # add Wd,Wn,Wm,lsl
            sh = (w >> 10) & 0x3F
            return s(rd, gz(rn) + ((gz(rm) << sh) & M32), True)
        if (w & 0xFFE00C00) == 0xB8400000:                    # ldur Wt,[Xn,#i]
            imm9 = (w >> 12) & 0x1FF
            if imm9 & 0x100:
                imm9 -= 0x200
            return s(rd, self.mem.u(self._rd64(rn) + imm9, 4), True)
        if (w & 0xFFE00C00) == 0xF8400000:                    # ldur Xt,[Xn,#i]
            imm9 = (w >> 12) & 0x1FF
            if imm9 & 0x100:
                imm9 -= 0x200
            return s(rd, self.mem.u(self._rd64(rn) + imm9, 8))
        if (w & 0x7F800000) == 0x12800000:                    # movn Wd/Xd,#i,lsl #hw
            # BUILD 813: `mov x0, #-1`
            hw = (w >> 21) & 3
            v = ~(((w >> 5) & 0xFFFF) << (16 * hw))
            if (w >> 31) & 1:
                return s(rd, v & M64)
            return s(rd, v & M32, True)
        if (w & 0xFFA00C00) == 0x38200800:                    # ldrb/strb Wt,[Xn,Rm,ext]
            # BUILD 813 (fmtcache's path scan and copy): the byte forms, LSL #0
            opt = (w >> 13) & 7
            off = self.x[rm]
            if opt == 2:
                off &= M32
            elif opt == 6:
                off = s32(off)
            elif opt not in (3, 7):
                raise Unsupported('ldrb/strb extend %d at 0x%X' % (opt, pc))
            a = (self._rd64(rn) + off) & M64
            if (w >> 22) & 1:
                return s(rd, self.mem.u(a, 1), True)
            self.mem.setu(a, g(rd, True) & 0xFF, 1)
            return None
        if (w & 0xFFE00C00) == 0xF8600800:                    # ldr Xt,[Xn,Rm,ext]
            opt, sh = (w >> 13) & 7, 3 if (w >> 12) & 1 else 0
            off = self.x[rm]
            if opt == 2:
                off &= M32
            elif opt == 6:
                off = s32(off)
            elif opt not in (3, 7):
                raise Unsupported('ldr extend %d at 0x%X' % (opt, pc))
            return s(rd, self.mem.u((self._rd64(rn) + (off << sh)) & M64, 8))
        if (w & 0xFFE00C00) == 0x78C00000:                    # ldursh Wt
            imm9 = (w >> 12) & 0x1FF
            if imm9 & 0x100:
                imm9 -= 0x200
            return s(rd, s16(self.mem.u(self._rd64(rn) + imm9, 2)), True)
        if (w & 0xFFE00C00) == 0x78000000:                    # sturh Wt
            imm9 = (w >> 12) & 0x1FF
            if imm9 & 0x100:
                imm9 -= 0x200
            self.mem.setu(self._rd64(rn) + imm9, g(rd, True), 2)
            return None
        if (w & 0xFFC00000) == 0xA9000000:                    # stp Xa,Xb,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 8
            # data registers: 31 is xzr, not sp (BUILD 747 -- the throttle
            # post cave's `stp xzr, xzr, [x17, #...]` clears the record)
            rt2 = (w >> 10) & 0x1F
            self.mem.setu(a, 0 if rd == 31 else g(rd), 8)
            self.mem.setu(a + 8, 0 if rt2 == 31 else g(rt2), 8)
            return None
        if (w & 0xFFC00000) == 0x6D000000:                    # stp Da,Db,[Xn,#i]
            # BUILD 842 (the limiter sleep saves d0..d7 around its call)
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 8
            rt2 = (w >> 10) & 0x1F
            self.mem.setu(a, self.fp[rd] & M64, 8)
            self.mem.setu(a + 8, self.fp[rt2] & M64, 8)
            return None
        if (w & 0xFFC00000) == 0x6D400000:                    # ldp Da,Db,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 8
            rt2 = (w >> 10) & 0x1F
            self.fp[rd] = self.mem.u(a, 8)
            self.fp[rt2] = self.mem.u(a + 8, 8)
            return None
        if (w & 0xFFC00000) == 0xAD000000:                    # stp Qa,Qb,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 16
            rt2 = (w >> 10) & 0x1F
            # The interpreter models the low S lane of each vector register;
            # preserve that lane at the architecturally correct Q addresses.
            self.mem.setu(a, self.fp[rd], 4)
            self.mem.setu(a + 16, self.fp[rt2], 4)
            return None
        if (w & 0xFFC00000) == 0xAD400000:                    # ldp Qa,Qb,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 16
            rt2 = (w >> 10) & 0x1F
            self.fp[rd] = self.mem.u(a, 4)
            self.fp[rt2] = self.mem.u(a + 16, 4)
            return None
        if (w & 0xFFC00000) == 0xA9400000:                    # ldp Xa,Xb,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 8
            # BUILD 923: data registers: 31 is xzr, not sp (the smooth
            # wrapper's epilogue `ldp x23, xzr, [sp, #0x30]` discards one)
            rt2 = (w >> 10) & 0x1F
            if rd != 31:
                self._wr64(rd, self.mem.u(a, 8))
            if rt2 != 31:
                self._wr64(rt2, self.mem.u(a + 8, 8))
            return None
        if (w & 0xFFC00000) == 0x29400000:                    # ldp Wa,Wb,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 4
            s(rd, self.mem.u(a, 4), True)
            s((w >> 10) & 0x1F, self.mem.u(a + 4, 4), True)
            return None
        if (w & 0xFFC00000) == 0x29000000:                    # stp Wa,Wb,[Xn,#i]
            imm7 = (w >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            a = self._rd64(rn) + imm7 * 4
            # data registers: 31 is wzr, not sp (BUILD 565 -- the condor
            # cull's `stp w8, wzr, [x22, #4]` zeroes edx)
            rt2 = (w >> 10) & 0x1F
            self.mem.setu(a, 0 if rd == 31 else g(rd, True), 4)
            self.mem.setu(a + 4, 0 if rt2 == 31 else g(rt2, True), 4)
            return None
        if (w & 0xFFE00C00) == 0x1A800000:                    # csel Wd,Wn,Wm,c
            return s(rd, gz(rn) if self.cond((w >> 12) & 0xF) else gz(rm), True)
        if (w & 0xFFE00C00) == 0x1A800400:                    # csinc Wd,Wn,Wm,c
            # if cond then Wd = Wn else Wd = Wm + 1.
            #
            # ADDED FOR THE DEPTH-2 BLEND LADDER (FINDINGS-194). The stock
            # module already uses this at +0x10DC41C to pick blend 4 or 1 from
            # one compare -- `csinc w4, w25, wzr, ls` -- so any emulation of
            # `field_load_textures` needs it, and without it the verification
            # of a patch AT that site cannot run at all.
            #
            # It is a separate arm from `csel` rather than a widened mask
            # because they differ in exactly one bit (10) and merging them
            # would silently make every csinc behave as a csel.
            return s(rd,
                     gz(rn) if self.cond((w >> 12) & 0xF)
                     else (gz(rm) + 1) & M32, True)
        if (w & 0xFF000000) == 0xB4000000:                    # cbz Xt
            if g(rd) == 0:
                off = (w >> 5) & 0x7FFFF
                if off & 0x40000:
                    off -= 0x80000
                return pc + off * 4
            return None

        # ---- loads / stores, 32-bit unsigned-offset immediate ------------
        if (w & 0xFFC00000) == 0xB9400000:                    # ldr Wt,[Xn,#i]
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 4)
            return s(rd, self.mem.u(a, 4), True)
        if (w & 0xFFC00000) == 0xB9000000:                    # str Wt,[Xn,#i]
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 4)
            self.mem.setu(a, gz(rd, True), 4)
            return None
        if (w & 0xFFC00000) == 0xF9400000:                    # ldr Xt,[Xn,#i]
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 8)
            return s(rd, self.mem.u(a, 8))
        if (w & 0xFFC00000) == 0xF9000000:                    # str Xt,[Xn,#i]
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 8)
            self.mem.setu(a, gz(rd, False), 8)
            return None
        if (w & 0xFFC00000) == 0x79400000:                    # ldrh
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 2)
            return s(rd, self.mem.u(a, 2), True)
        if (w & 0xFFC00000) == 0x79000000:                    # strh
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 2)
            self.mem.setu(a, gz(rd, True), 2)
            return None
        if (w & 0xFFC00000) == 0x79C00000:                    # ldrsh -> Wt
            a = self._addr(rn, ((w >> 10) & 0xFFF) * 2)
            return s(rd, s16(self.mem.u(a, 2)), True)
        if (w & 0xFFE00C00) == 0x38400400:                    # ldrb Wt,[Xn],#imm
            imm9 = (w >> 12) & 0x1FF
            step = imm9 - 512 if imm9 & 0x100 else imm9
            a = self._addr(rn, 0)
            v = self.mem.u(a, 1)
            self.set(rn, (self.get(rn) + step) & M64)
            return s(rd, v, True)
        if (w & 0xFFE00C00) == 0x38000400:                    # strb Wt,[Xn],#imm
            imm9 = (w >> 12) & 0x1FF
            step = imm9 - 512 if imm9 & 0x100 else imm9
            a = self._addr(rn, 0)
            self.mem.setu(a, gz(rd, True), 1)
            self.set(rn, (self.get(rn) + step) & M64)
            return None
        if (w & 0xFFE00C00) == 0x38400000:                    # ldurb
            imm9 = (w >> 12) & 0x1FF
            a = self._addr(rn, imm9 - 512 if imm9 & 0x100 else imm9)
            return s(rd, self.mem.u(a, 1), True)
        if (w & 0xFFE00C00) == 0x38000000:                    # sturb
            imm9 = (w >> 12) & 0x1FF
            a = self._addr(rn, imm9 - 512 if imm9 & 0x100 else imm9)
            self.mem.setu(a, gz(rd, True), 1)
            return None
        if (w & 0xFFE00C00) == 0xB8400000:                    # ldur Wt
            imm9 = (w >> 12) & 0x1FF
            a = self._addr(rn, imm9 - 512 if imm9 & 0x100 else imm9)
            return s(rd, self.mem.u(a, 4), True)
        if (w & 0xFFE00C00) == 0xB8000000:                    # stur Wt
            imm9 = (w >> 12) & 0x1FF
            a = self._addr(rn, imm9 - 512 if imm9 & 0x100 else imm9)
            self.mem.setu(a, gz(rd, True) & 0xFFFFFFFF, 4)
            return None
        if (w & 0xFFC00000) == 0x39400000:                    # ldrb
            a = self._addr(rn, (w >> 10) & 0xFFF)
            return s(rd, self.mem.u(a, 1), True)
        if (w & 0xFFC00000) == 0x39000000:                    # strb
            a = self._addr(rn, (w >> 10) & 0xFFF)
            self.mem.setu(a, gz(rd, True), 1)
            return None
        if (w & 0xFFC00000) == 0x39C00000:                    # ldrsb -> Wt
            a = self._addr(rn, (w >> 10) & 0xFFF)
            return s(rd, s8(self.mem.u(a, 1)), True)

        # ---- 32-bit LDR, post-indexed. The throttle registration cave walks
        # its exclusion table with this; the base register is written back even
        # on the iteration that exits, which is exactly the kind of detail that
        # is worth executing rather than reasoning about.
        if (w & 0xFFE00C00) == 0xB8400400:                    # ldr Wt,[Xn],#i
            imm9 = (w >> 12) & 0x1FF
            if imm9 & 0x100:
                imm9 -= 0x200
            a = self._rd64(rn)
            s(rd, self.mem.u(a, 4), True)
            self._wr64(rn, a + imm9)
            return None

        # ---- 64-bit LDR, post-indexed. The same form one register wider.
        # `battle_draw_call_42908C` ends `ldr x23, [sp], #0x40` and the
        # day/night cave that puts the tint back after a battle UI draw
        # displaces exactly that word, so it has to be executable here or the
        # cave is only ever read rather than run.
        if (w & 0xFFE00C00) == 0xF8400400:                    # ldr Xt,[Xn],#i
            imm9 = (w >> 12) & 0x1FF
            if imm9 & 0x100:
                imm9 -= 0x200
            a = self._rd64(rn)
            self._wr64(rd, self.mem.u(a, 8))
            self._wr64(rn, a + imm9)
            return None

        # ---- add / sub immediate ----------------------------------------
        imm12 = (w >> 10) & 0xFFF
        sh = (w >> 22) & 1
        if sh:
            imm12 <<= 12
        if (w & 0x7F800000) in (0x11000000, 0x11800000) and not (w & 0x80000000):
            return s(rd, (g(rn, True) + imm12) & M32, True)   # add Wd,Wn,#i
        if (w & 0xFF800000) in (0x51000000, 0x51800000):      # sub Wd,Wn,#i
            return s(rd, (g(rn, True) - imm12) & M32, True)
        if (w & 0xFF800000) in (0x91000000, 0x91800000):      # add Xd,Xn,#i
            return self._wr64(rd, self._rd64(rn) + imm12)
        if (w & 0xFF800000) in (0xD1000000, 0xD1800000):
            return self._wr64(rd, self._rd64(rn) - imm12)     # sub Xd,Xn,#i
        if (w & 0xFF800000) in (0x71000000, 0x71800000):      # subs Wd,Wn,#i
            a, b = g(rn, True), imm12
            res = (a - b) & M32
            self._setflags32(a, b, res, True)
            s(rd, res, True)
            return None
        if (w & 0xFF800000) in (0xF1000000, 0xF1800000):      # subs Xd,Xn,#i
            # THE 64-BIT `cmp Xn, #imm`, which the module uses to bound the
            # page slot -- `cmp x23, #0x18` at +0x10DC3E0 and `cmp x23, #0xe`
            # at +0x10DC418, i.e. the whole depth-1 blend ladder. Only the
            # register form (0xEB) was here, so any attempt to emulate that
            # ladder stopped on the first instruction.
            #
            # `imm12` above already folds the sh bit, so this needs no shift
            # of its own -- same as the 0xD1 sub arm four lines up.
            a, b = self.get(rn), imm12
            res = (a - b) & M64
            self._setflags64(a, b, res, True)
            s(rd, res)
            return None
        if (w & 0xFF800000) in (0x31000000, 0x31800000):      # adds Wd,Wn,#i
            a, b = g(rn, True), imm12
            res = (a + b) & M32
            self._setflags32(a, b, res, False)
            s(rd, res, True)
            return None

        # ---- add / subs shifted register --------------------------------
        if (w & 0xFF200000) == 0x0B000000:                    # add Wd,Wn,Wm,sh
            amt = (w >> 10) & 0x3F
            typ = (w >> 22) & 3
            # LSR is not decoration here: the wrapper's midpoint uses
            # `add Wm, Wm, Wm, LSR #31` to add one when the delta is negative,
            # which is what makes the halving truncate toward zero the way
            # FFNx's C division does rather than toward minus infinity.
            v = g(rm, True)
            if typ == 0:
                v = (v << amt) & M32
            elif typ == 1:
                v = v >> amt
            elif typ == 2:
                v = (s32(v) >> amt) & M32
            else:
                raise Unsupported('add shift type %d at 0x%X' % (typ, pc))
            return s(rd, (g(rn, True) + v) & M32, True)
        if (w & 0xFF200000) == 0x6B000000:                    # subs Wd,Wn,Wm,sh
            amt = (w >> 10) & 0x3F
            a, b = g(rn, True), (g(rm, True) << amt) & M32
            res = (a - b) & M32
            self._setflags32(a, b, res, True)
            s(rd, res, True)
            return None
        if (w & 0xFFE00C10) == 0x7A400000:                    # ccmp Wn,Wm,#f,c
            cond = (w >> 12) & 0xF
            nzcv = w & 0xF
            if self.cond(cond):
                a, b = self.get(rn, True), self.get(rm, True)
                self._setflags32(a, b, (a - b) & M32, True)
            else:
                self.n = (nzcv >> 3) & 1
                self.z = (nzcv >> 2) & 1
                self.c = (nzcv >> 1) & 1
                self.v = nzcv & 1
            return None
        if (w & 0xFFE00C10) == 0x7A400800:                    # ccmp Wn,#i,#f,c
            cond = (w >> 12) & 0xF
            nzcv = w & 0xF
            if self.cond(cond):
                a, b = self.get(rn, True), (w >> 16) & 0x1F
                self._setflags32(a, b, (a - b) & M32, True)
            else:
                self.n = (nzcv >> 3) & 1
                self.z = (nzcv >> 2) & 1
                self.c = (nzcv >> 1) & 1
                self.v = nzcv & 1
            return None
        if (w & 0xFF200000) == 0x8B000000:                    # add Xd,Xn,Xm,sh
            amt = (w >> 10) & 0x3F
            typ = (w >> 22) & 3
            v = self.get(rm) & M64
            if typ == 0:
                v = (v << amt) & M64
            elif typ == 1:
                v = v >> amt
            elif typ == 2:
                v = (s64(v) >> amt) & M64
            else:
                raise Unsupported('add shift type %d at 0x%X' % (typ, pc))
            return self._wr64(rd, self._rd64(rn) + v)
        if (w & 0xFFE0FFE0) == 0x2A0003E0:                    # mov Wd,Wm
            return s(rd, g(rm, True), True)
        if (w & 0xFFE0FC00) == 0x1B007C00:                    # mul Wd,Wn,Wm
            return s(rd, (g(rn, True) * g(rm, True)) & M32, True)
        if (w & 0xFFE08000) == 0x9B200000:                    # smaddl Xd,Wn,Wm,Xa
            # SMULL when Xa = XZR. The operands are SIGNED 32-bit; the
            # accumulator and the result are 64-bit. ff7nx_fbresample's
            # projective remap folds the row term with this, and its column
            # coefficient is negative, so the sign extension is load-bearing.
            ra = (w >> 10) & 31
            return s(rd, (s32(g(rn, True)) * s32(g(rm, True))
                          + s64(gz(ra, False))) & M64, False)
        if (w & 0xFFE08000) == 0x9B208000:                    # smsubl Xd,Wn,Wm,Xa
            # BUILD 610b (ff7nx_campos walk height): Xa - Wn*Wm, signed.
            ra = (w >> 10) & 31
            return s(rd, (s64(gz(ra, False)) - s32(g(rn, True))
                          * s32(g(rm, True))) & M64, False)
        if (w & 0xFFE08000) == 0x9B008000:                    # msub Xd,Xn,Xm,Xa
            ra = (w >> 10) & 31
            return s(rd, (gz(ra, False) - gz(rn, False) * gz(rm, False))
                     & M64, False)
        if (w & 0xFFE08000) == 0x9B000000:                    # madd Xd,Xn,Xm,Xa
            ra = (w >> 10) & 31
            # NOTE gz(r, wide=True) forwards to get(r, w=True), and that `w`
            # means W REGISTER -- i.e. 32-bit. The default is the NARROW half.
            # Every 64-bit read here passes False explicitly.
            return s(rd, (gz(rn, False) * gz(rm, False)
                          + gz(ra, False)) & M64, False)
        if (w & 0xFFFFFC00) == 0x93407C00:                    # sxtw Xd, Wn
            v = gz(rn, True) & M32
            return s(rd, (v - (1 << 32)) & M64 if v & 0x80000000 else v, False)
        if (w & 0xFFE08000) == 0x1B000000:                    # madd Wd,Wn,Wm,Wa
            ra = (w >> 10) & 31
            return s(rd, (gz(rn, True) * gz(rm, True)
                          + gz(ra, True)) & M32, True)
        if (w & 0xFFE08000) == 0x1B008000:                    # msub Wd,Wn,Wm,Wa
            ra = (w >> 10) & 31
            return s(rd, (gz(ra, True) - gz(rn, True) * gz(rm, True)) & M32,
                     True)
        if (w & 0xFFE0FC00) == 0x9AC00C00:                    # sdiv Xd,Xn,Xm
            # ARM: division by zero yields zero, and INT64_MIN / -1 saturates
            # to INT64_MIN. Truncation is toward ZERO, not floor -- the sign
            # of the column numerator changes across the texel grid, so the
            # two differ and it matters.
            d = s64(gz(rm, False))
            if d == 0:
                return s(rd, 0, False)
            n = s64(gz(rn, False))
            q = abs(n) // abs(d)
            if (n < 0) != (d < 0):
                q = -q
            return s(rd, q & M64, False)
        if (w & 0xFFE0FC00) == 0x8B20C000:                    # add Xd,Xn,Wm,SXTW
            return s(rd, (gz(rn, False) + s32(g(rm, True))) & M64, False)
        if (w & 0xFFE08000) == 0x9BA00000:                    # umaddl Xd,Wn,Wm,Xa
            ra = (w >> 10) & 31                               # UMULL when Xa=XZR
            return s(rd, (g(rn, True) * g(rm, True) + gz(ra, False)) & M64,
                     False)
        if (w & 0xFFE0FC00) == 0xCB000000:                    # sub Xd,Xn,Xm
            return s(rd, (gz(rn, False) - gz(rm, False)) & M64, False)
        if (w & 0xFF200000) == 0xCB000000:                    # sub Xd,Xn,Xm,sh
            amt = (w >> 10) & 0x3F
            typ = (w >> 22) & 3
            v = gz(rm, False) & M64
            if typ == 0:
                v = (v << amt) & M64
            elif typ == 1:
                v = v >> amt
            elif typ == 2:
                v = (s64(v) >> amt) & M64
            else:
                raise Unsupported('sub shift type %d at 0x%X' % (typ, pc))
            return s(rd, (gz(rn, False) - v) & M64, False)
        if (w & 0xFFE0FC00) == 0x1AC02400:                    # lsr Wd,Wn,Wm
            return s(rd, (g(rn, True) >> (g(rm, True) & 31)) & M32, True)
        if (w & 0x9F000000) == 0x10000000:                    # adr Xd,label
            imm = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
            if imm & (1 << 20):
                imm -= 1 << 21
            return s(rd, (pc + imm) & M64, False)
        if (w & 0xFFFFFC00) == 0x5AC00800:                    # rev Wd,Wn
            v = g(rn, True)
            return s(rd, ((v & 0xFF) << 24) | ((v & 0xFF00) << 8)
                     | ((v >> 8) & 0xFF00) | ((v >> 24) & 0xFF), True)
        if (w & 0xFFE08000) == 0x13800000:                    # extr Wd,Wn,Wm,#lsb
            lsb = (w >> 10) & 0x3F
            hi = g(rn, True)                                  # the HIGH half
            lo = g(rm, True)                                  # the LOW half
            v = ((hi << 32) | lo) >> lsb if lsb else lo
            return s(rd, v & M32, True)
        if (w & 0xFFE0FC00) == 0x1AC00800:                    # udiv Wd,Wn,Wm
            # ARM defines division by zero as producing zero, not a trap.
            # Modelling that exactly matters: a cave that divides by an
            # unvalidated scale would silently write 0 on hardware and the
            # emulator has to show the same thing rather than raise.
            d = g(rm, True)
            return s(rd, 0 if d == 0 else (g(rn, True) // d) & M32, True)

        # ---- shifted-register SUB and AND -------------------------------
        # The recompiler open-codes x86 flag computations with these, so any
        # test that executes a translated compare needs them.
        if (w & 0xFF200000) == 0x4B000000:                    # sub Wd,Wn,Wm,sh
            amt = (w >> 10) & 0x3F
            if (w >> 22) & 3:
                raise Unsupported('sub shift type at 0x%X' % pc)
            return s(rd, (g(rn, True) - ((g(rm, True) << amt) & M32)) & M32,
                     True)
        if (w & 0xFF200000) == 0x2A000000 and ((w >> 10) & 0x3F) != 0:
            # orr Wd,Wn,Wm,LSL #sh -- the SHIFTED form only. Unshifted ORR is
            # `mov Wd,Wm` and is decoded further down; splitting on the shift
            # amount keeps that alias exactly where it was rather than
            # rerouting it through here. The wrapper uses this to pack the
            # phase bit into the tick word: `orr Wd, Wtick, Wphase, LSL #30`.
            amt = (w >> 10) & 0x3F
            if (w >> 22) & 3:
                raise Unsupported('orr shift type at 0x%X' % pc)
            a = 0 if rn == 31 else g(rn, True)
            b = 0 if rm == 31 else g(rm, True)
            return s(rd, a | ((b << amt) & M32), True)
        if (w & 0xFF200000) == 0x0A000000:                    # and Wd,Wn,Wm,sh
            amt = (w >> 10) & 0x3F
            if (w >> 22) & 3:
                raise Unsupported('and shift type at 0x%X' % pc)
            return s(rd, g(rn, True) & ((g(rm, True) << amt) & M32), True)
        if (w & 0xFF200000) == 0x4A000000 and ((w >> 10) & 0x3F) != 0:
            # eor Wd,Wn,Wm,LSL #sh -- shifted form only, so the unshifted
            # `eor Wd,Wn,Wm` decoded above keeps its own arm. The translated
            # signed compares reconstruct the x86 overflow flag with
            # `eor Wd, Wa, Whigh, lsl #16`, which is the whole reason the
            # meteor's left bound could not be corrected by its value alone.
            amt = (w >> 10) & 0x3F
            if (w >> 22) & 3:
                raise Unsupported('eor shift type at 0x%X' % pc)
            a = 0 if rn == 31 else g(rn, True)
            b = 0 if rm == 31 else g(rm, True)
            return s(rd, (a ^ ((b << amt) & M32)) & M32, True)

        # ---- logical immediate: AND / ORR Wd, Wn, #mask -----------------
        # Register 31 is the ZERO register for these, not SP -- `mov Wd,#imm`
        # is `orr Wd, WZR, #imm`, and reading SP there would silently produce a
        # garbage constant instead of the immediate.
        if (w & 0xFF800000) == 0x12000000:
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            mask = self._decode_bitmask(immr, imms)
            src = 0 if rn == 31 else g(rn, True)
            return s(rd, src & mask, True)
        if (w & 0xFF800000) == 0x52000000:                    # eor Wd,Wn,#mask
            # The wrapper flips the phase bit with `eor Wd, Wn, #1`. Encoded
            # as a logical immediate, so it needs the same bitmask decode as
            # AND/ORR rather than a special case for the constant 1.
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            mask = self._decode_bitmask(immr, imms)
            src = 0 if rn == 31 else g(rn, True)
            return s(rd, src ^ mask, True)
        if (w & 0xFF800000) == 0x32000000:
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            mask = self._decode_bitmask(immr, imms)
            src = 0 if rn == 31 else g(rn, True)
            return s(rd, src | mask, True)
        if (w & 0xFF000000) == 0xB2000000:                    # orr Xd,Xn,#mask
            from ff7nx_resolve import decode_bitmask
            mask = decode_bitmask(1, (w >> 22) & 1, (w >> 16) & 0x3F,
                                  (w >> 10) & 0x3F)
            if mask is None:
                raise Unsupported('reserved logical immediate at 0x%X' % pc)
            src = 0 if rn == 31 else g(rn)
            return s(rd, src | mask)

        # ---- bitfield moves: LSL / ASR ----------------------------------
        if (w & 0xFFC00000) == 0x53000000:                    # UBFM, 32-bit
            # The general form, not just the lsl/lsr aliases. `ubfx` shows up
            # in the boss-death wobble patch (`ubfx w8,w19,#2,#1`), and the
            # special-cased version raised Unsupported on it -- which would
            # have made a real patch untestable rather than wrong.
            #   imms >= immr :  (Wn >> immr) & mask(imms - immr + 1)   [ubfx/lsr]
            #   imms <  immr :  (Wn & mask(imms + 1)) << (32 - immr)   [lsl/ubfiz]
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            v = g(rn, True)
            if imms >= immr:
                width = imms - immr + 1
                return s(rd, (v >> immr) & ((1 << width) - 1), True)
            return s(rd, ((v & ((1 << (imms + 1)) - 1)) << (32 - immr)) & M32,
                     True)
        if (w & 0xFFC00000) == 0xD3400000:                    # UBFM, 64-bit
            # Same general form, X registers. `lsr Xd, Xn, #sh` is UBFM with
            # imms = 63, which is how a 32x32 -> 64 reciprocal multiply takes
            # its high half (ff7nx_fbcapture's cave).
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            v = gz(rn, False)
            if imms >= immr:
                width = imms - immr + 1
                return s(rd, (v >> immr) & ((1 << width) - 1), False)
            return s(rd, ((v & ((1 << (imms + 1)) - 1)) << (64 - immr)) & M64,
                     False)
        if (w & 0xFFC00000) == 0x13000000:                    # SBFM, 32-bit
            # The general form, not only the `asr` alias (imms == 31). The
            # recompiler also emits `sxth`/`sxtb` here -- sbfm Wd,Wn,#0,#15
            # and #0,#7 -- to widen the guest's 16- and 8-bit values, and the
            # world-map block loops are written in shorts.
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            v = g(rn, True)
            if imms >= immr:
                width = imms - immr + 1
                f = (v >> immr) & ((1 << width) - 1)
            else:                                             # sbfiz
                width = imms + 1
                f = (v & ((1 << width) - 1)) << (32 - immr)
                width += 32 - immr
            if f & (1 << (width - 1)):                        # sign extend
                f -= 1 << width
            return s(rd, f & M32, True)
        if (w & 0xFFC00000) == 0x33000000:                    # BFM, 32-bit
            # The 32-bit twin of the BFM arm further down. The recompiler
            # emits it constantly: every x86 dword load of a guest address is
            # `ldrh lo / ldrh hi / bfi lo, hi, #16, #16`, and the meteor and
            # terrain comparisons are built on exactly that pair, so a suite
            # that could not execute it could not test them at all.
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            src, dst = g(rn, True), g(rd, True)
            if imms >= immr:                                  # bfxil
                width = imms - immr + 1
                m = (1 << width) - 1
                return s(rd, (dst & ~m) | ((src >> immr) & m), True)
            width = imms + 1                                  # bfi
            lsb = 32 - immr
            m = ((1 << width) - 1) << lsb
            return s(rd, (dst & ~m & M32)
                     | (((src & ((1 << width) - 1)) << lsb) & M32), True)

        # ---- moves -------------------------------------------------------
        if (w & 0xFF800000) == 0x12800000:                    # movn Wd,#i{,lsl}
            # How every negative widescreen constant in ff7nx_widescreen.py is
            # materialised, so leaving it out meant no suite could execute one.
            hw = (w >> 21) & 3
            if hw > 1:
                raise Unsupported('movn hw=%d at 0x%X' % (hw, pc))
            return s(rd, (~(((w >> 5) & 0xFFFF) << (16 * hw))) & M32, True)
        if (w & 0xFFE00000) == 0x52800000:                    # movz Wd,#i
            return s(rd, (w >> 5) & 0xFFFF, True)
        if (w & 0xFFE00000) == 0x52A00000:                    # movz Wd,#i,lsl16
            return s(rd, ((w >> 5) & 0xFFFF) << 16, True)
        if (w & 0xFFE00000) == 0x72800000:                    # movk Wd,#i
            return s(rd, (g(rd, True) & 0xFFFF0000) | ((w >> 5) & 0xFFFF), True)
        if (w & 0xFFE00000) == 0x72A00000:                    # movk Wd,#i,lsl16
            return s(rd, (g(rd, True) & 0xFFFF) | (((w >> 5) & 0xFFFF) << 16),
                     True)
        if (w & 0x9F000000) == 0x90000000:                    # adrp Xd,label
            imm = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
            if imm & 0x100000:
                imm -= 0x200000
            return self._wr64(rd, ((pc & ~0xFFF) + imm * 0x1000) & M64)
        if (w & 0x9F000000) == 0x10000000:                    # adr Xd,label
            imm = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
            if imm & 0x100000:
                imm -= 0x200000
            return self._wr64(rd, (pc + imm) & M64)

        # ---- branches ----------------------------------------------------
        if (w & 0xFC000000) == 0x14000000:                    # b
            imm = w & 0x3FFFFFF
            if imm & 0x2000000:
                imm -= 0x4000000
            return pc + imm * 4
        if (w & 0xFFC00000) == 0xA9800000:                    # stp pre-index
            imm = (w >> 15) & 0x7F
            if imm & 0x40:
                imm -= 0x80
            rt2 = (w >> 10) & 0x1F
            addr = (self.sp if rn == 31 else self.x[rn]) + imm * 8
            self.mem.setu(addr, 0 if rd == 31 else self.x[rd] & 0xFFFFFFFFFFFFFFFF, 8)
            self.mem.setu(addr + 8, 0 if rt2 == 31 else self.x[rt2] & 0xFFFFFFFFFFFFFFFF, 8)
            if rn == 31:
                self.sp = addr
            else:
                self.x[rn] = addr
            return None
        if (w & 0xFFE00C00) == 0xF8000C00:                    # str Xt,[Xn,#i]!
            # The single-register pre-index form. `ff7nx_facial`'s KAWAI hook
            # displaces one (`str x25, [sp, #-0x50]!`) and has to replay it,
            # so the interpreter has to execute it rather than refuse it.
            imm = (w >> 12) & 0x1FF
            if imm & 0x100:
                imm -= 0x200
            addr = ((self.sp if rn == 31 else self.x[rn]) + imm) & M64
            self.mem.setu(addr, self.x[rd] & M64, 8)
            if rn == 31:
                self.sp = addr
            else:
                self.x[rn] = addr
            return None
        if (w & 0xFFE0FC00) == 0x38604800:                    # ldrb Wt,[Xn,Wm,UXTW]
            # The byte-indexed table form `ff7nx_audio_cave.ldrb_uxtw` emits;
            # `ff7nx_daynight` indexes its outdoor bitmap with it.
            rm = (w >> 16) & 0x1F
            return s(rd, self.mem.u((self._rd64(rn) + (self.x[rm] & M32))
                                    & M64, 1), True)
        if (w & 0xFFE0FC00) == 0xB8605800:                    # ldr Wt,[Xn,Wm,UXTW #2]
            # `ff7nx_audio_cave.ldr_uxtw_scaled`: the ambient lookup's u32
            # block-pointer table. BUILD 523 is the first test to run a
            # lookup that actually FINDS a loop, which is how this surfaced.
            rm = (w >> 16) & 0x1F
            addr = (self._rd64(rn) + ((self.x[rm] & M32) << 2)) & M64
            return s(rd, self.mem.u(addr, 4), True)
        if (w & 0xFFE0FC00) == 0x78605800:                    # ldrh Wt,[Xn,Wm,UXTW #1]
            # `ff7nx_audio_cave.ldrh_uxtw_scaled`: the ambient OGG-id pool.
            rm = (w >> 16) & 0x1F
            addr = (self._rd64(rn) + ((self.x[rm] & M32) << 1)) & M64
            return s(rd, self.mem.u(addr, 2), True)
        if (w & 0xFFE0FC00) == 0xB8607800:                    # ldr Wt,[Xn,Xm,LSL#2]
            # Replays the stock uniform-buffer selector displaced by the
            # day/night transport hook.
            rm = (w >> 16) & 0x1F
            addr = (self._rd64(rn) + ((self.x[rm] & M64) << 2)) & M64
            return s(rd, self.mem.u(addr, 4), True)
        if (w & 0xFFE0FC00) == 0x2A200000:                    # orn Wd,Wn,Wm
            # `mvn Wd, Wm` is `orn Wd, WZR, Wm`. `ff7nx_daynight` keeps its
            # tint complemented in BSS so that an all-zero BSS reads as white,
            # and this is what un-complements it on the way out.
            # zero-aware on Rn: `mvn Wd, Wm` is `orn Wd, WZR, Wm`, and
            # reading wzr as the stack pointer would turn it into garbage.
            rm = (w >> 16) & 0x1F
            src = 0 if rn == 31 else g(rn, True)
            return s(rd, (src | (~g(rm, True) & M32)) & M32, True)
        if (w & 0xFFE0FC00) == 0x0A200000:                    # bic Wd,Wn,Wm
            rm = (w >> 16) & 0x1F
            return s(rd, g(rn, True) & (~g(rm, True) & M32), True)
        if (w & 0xFFE0FC00) == 0x1AC02000:                    # lslv Wd,Wn,Wm
            rm = (w >> 16) & 0x1F
            return s(rd, (g(rn, True) << (g(rm, True) & 31)) & M32, True)
        if (w & 0xFFE0FC00) == 0x1AC02400:                    # lsrv Wd,Wn,Wm
            rm = (w >> 16) & 0x1F
            return s(rd, (g(rn, True) >> (g(rm, True) & 31)) & M32, True)
        if (w & 0xFFE0FC00) == 0x8B204000:                    # add Xd,Xn,Wm,UXTW
            # The descriptor-index form `ff7nx_audio_cave.add_x_uxtw` emits.
            rm = (w >> 16) & 0x1F
            return self._wr64(rd, (self._rd64(rn) + (self.x[rm] & M32)) & M64)
        if (w & 0xFFC00000) == 0xA8C00000:                    # ldp post-index
            imm = (w >> 15) & 0x7F
            if imm & 0x40:
                imm -= 0x80
            rt2 = (w >> 10) & 0x1F
            addr = self.sp if rn == 31 else self.x[rn]
            self.x[rd] = self.mem.u(addr, 8)
            self.x[rt2] = self.mem.u(addr + 8, 8)
            if rn == 31:
                self.sp = addr + imm * 8
            else:
                self.x[rn] = addr + imm * 8
            return None
        if (w & 0xFFFFFC1F) == 0xD63F0000:                    # blr (native)
            tgt = self.x[(w >> 5) & 0x1F]
            if tgt in self.native:
                self.x[30] = pc + 4
                self.native[tgt](self)
                return None
            raise Unsupported('blr to 0x%X: only modelled native calls'
                              % tgt)
        if (w & 0xFFFFFC1F) == 0xD65F0000:                    # ret
            return self.x[(w >> 5) & 0x1F]
        if (w & 0xFC000000) == 0x94000000:                    # bl
            imm = w & 0x3FFFFFF
            if imm & 0x2000000:
                imm -= 0x4000000
            tgt = pc + imm * 4
            if tgt in self.native:
                self.x[30] = pc + 4
                self.native[tgt](self)
                return None
            if tgt == TRANSLATE:
                self._do_translate(pc)
                return None
            in_block = (tgt in self._code if self._code is not None
                        else (self._block_lo is not None
                              and self._block_lo <= tgt < self._block_hi))
            if in_block:
                # A real intra-block call -- e.g. a per-site stub calling a
                # shared subroutine placed later in the same cave. Link and
                # jump; the callee's own `ret` reads x30 back out, same as
                # real hardware. Nothing outside the currently executing
                # block can be reached this way, so a bl to a stray/wrong
                # address still falls through to the raise below exactly as
                # it always has.
                self.x[30] = pc + 4
                return tgt
            raise Unsupported('bl to 0x%X, only the translator, modelled '
                              'native calls, and intra-block calls are '
                              'handled' % tgt)
        if (w & 0xFF000000) == 0x54000000:                    # b.cond
            imm = (w >> 5) & 0x7FFFF
            if imm & 0x40000:
                imm -= 0x80000
            return pc + imm * 4 if self.cond(w & 0xF) else None
        if (w & 0x7F000000) == 0x34000000:                    # cbz
            imm = (w >> 5) & 0x7FFFF
            if imm & 0x40000:
                imm -= 0x80000
            return pc + imm * 4 if self.get(rd, True) == 0 else None
        if (w & 0x7F000000) == 0x35000000:                    # cbnz
            imm = (w >> 5) & 0x7FFFF
            if imm & 0x40000:
                imm -= 0x80000
            return pc + imm * 4 if self.get(rd, True) != 0 else None
        if (w & 0x7E000000) == 0x36000000:                    # tbz / tbnz
            bit = ((w >> 26) & 0x20) | ((w >> 19) & 0x1F)
            imm = (w >> 5) & 0x3FFF
            if imm & 0x2000:
                imm -= 0x4000
            wide = bool(w & 0x80000000)
            v = self.get(rd) if wide else self.get(rd, True)
            set_ = (v >> bit) & 1
            taken = set_ if (w & 0x01000000) else not set_
            return pc + imm * 4 if taken else None
        # ---- 64-bit compare / select / bitfield ---------------------------
        # Added for ff7nx_uiclip, whose cave has to compare two PACKED 64-bit
        # rect words and rewrite only their low halves. Every form below is
        # 64-bit; the 32-bit equivalents already live further up and are left
        # exactly as they were. Flags are computed by _setflags64, which is
        # _setflags32 widened -- it is a separate function rather than a
        # parameter so that nothing already passing can change behaviour.
        if (w & 0xFF200000) == 0xEB000000:                    # subs Xd,Xn,Xm,sh
            amt = (w >> 10) & 0x3F
            typ = (w >> 22) & 3
            if typ != 0:
                raise Unsupported('subs64 shift type %d at 0x%X' % (typ, pc))
            # Register 31 is XZR here, NOT SP -- `cmp Xn, xzr` is
            # `subs xzr, Xn, xzr`, and reading SP for either operand (or
            # WRITING SP for the discarded destination) silently changes the
            # answer. This mis-modelled every 64-bit clamp built on `cmp Xn,
            # xzr` / `csel Xd, xzr, Xn, cond` until build 280 caught it.
            a, b = gz(rn, False), (gz(rm, False) << amt) & M64
            res = (a - b) & M64
            self._setflags64(a, b, res, True)
            if rd != 31:
                s(rd, res)
            return None
        if (w & 0xFFE00C10) == 0xFA400000:                    # ccmp Xn,Xm,#f,c
            # If the condition holds, do the compare; otherwise ADOPT the
            # immediate as the flags outright. That second half is the whole
            # point of the instruction and the reason the cave needs no
            # branch: a failed first compare installs nzcv=0, which clears Z.
            cond = (w >> 12) & 0xF
            nzcv = w & 0xF
            if self.cond(cond):
                a, b = self.get(rn), self.get(rm)
                self._setflags64(a, b, (a - b) & M64, True)
            else:
                self.n = (nzcv >> 3) & 1
                self.z = (nzcv >> 2) & 1
                self.c = (nzcv >> 1) & 1
                self.v = nzcv & 1
            return None
        if (w & 0xFFE00C00) == 0x9A800000:                    # csel Xd,Xn,Xm,c
            cond = (w >> 12) & 0xF          # r31 is XZR in CSEL, not SP
            return s(rd, gz(rn, False) if self.cond(cond)
                     else gz(rm, False))
        if (w & 0xFFC00000) == 0xB3400000:                    # BFM, 64-bit
            # BFI and BFXIL are the same encoding; which one you get is
            # decided by imms vs immr, NOT by the mnemonic capstone prints.
            # (capstone renders the cave's word as `bfxil`; it is the
            # imms >= immr arm, and it is what `bfi Xd,Xn,#0,#32` assembles
            # to.) Bits of Xd outside the inserted field are PRESERVED --
            # that preservation is exactly what carries y through untouched.
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            src, dst = self.get(rn), self.get(rd)
            if imms >= immr:
                width = imms - immr + 1
                m = (1 << width) - 1
                return s(rd, (dst & ~m) | ((src >> immr) & m))
            width = imms + 1
            lsb = 64 - immr
            m = ((1 << width) - 1) << lsb
            return s(rd, (dst & ~m & M64) | (((src & ((1 << width) - 1))
                                             << lsb) & M64))
        raise Unsupported('unsupported instruction %08X at 0x%X' % (w, pc))

    def _setflags64(self, a, b, res, sub):
        self.n = 1 if res & 0x8000000000000000 else 0
        self.z = 1 if (res & M64) == 0 else 0
        sa = a - (1 << 64) if a & 0x8000000000000000 else a
        sb = b - (1 << 64) if b & 0x8000000000000000 else b
        sr = res - (1 << 64) if res & 0x8000000000000000 else res
        if sub:
            self.c = 1 if (a & M64) >= (b & M64) else 0
            self.v = 1 if (sa - sb) != sr else 0
        else:
            self.c = 1 if (a & M64) + (b & M64) > M64 else 0
            self.v = 1 if (sa + sb) != sr else 0

    # ---- helpers ---------------------------------------------------------
    def _addr(self, rn, off):
        return ((self.sp if rn == 31 else self.x[rn]) + off) & M64

    def _rd64(self, rn):
        return (self.sp if rn == 31 else self.x[rn]) & M64

    def _wr64(self, rd, val):
        if rd == 31:
            self.sp = val & M64
        else:
            self.x[rd] = val & M64
        return None

    def guest_to_host(self, va):
        """
        Guest VA -> host address.

        The real translator (0x10FC3A0) is a PAGE TABLE:

            lsr w9, w0, #0xc             ; guest page number
            ldr x8, [x8, w9, uxtw #3]    ; host base of THAT page
            and w9, w0, #0xfff
            add x9, x8, x9

        so consecutive guest pages are NOT consecutive host pages, and
        `translate(p) + n` is the address of `p + n` only while n stays inside
        the same 4 KB page. `paged=True` models that; the mapping is a bit
        reversal of the page number, which is a bijection -- distinct guest
        pages can never alias -- and which puts neighbouring pages far apart,
        so any cave that indexes off a translated pointer reads somewhere it
        obviously should not rather than getting away with it.

        The flat default is what every suite before the 360-movement one was
        written against. It is safe for a cave that only ever translates a
        finished effective address, and it is exactly the assumption that hid
        a real bug in the first version of the analog cave, so a new cave that
        touches guest memory should be tested with paged=True.
        """
        if not self.paged:
            return self.host_base + va
        p = (va >> 12) & 0xFFFFF
        q = int('{:020b}'.format(p)[::-1], 2)
        return self.host_base + q * PAGE + (va & 0xFFF)

    def _do_translate(self, pc):
        """
        Model of the recompiler's guest->host address translation, plus the
        AAPCS reality that x0-x18 and x30 may come back holding anything.
        """
        guest = self.x[0] & M32
        self.translate_calls += 1
        for r in list(range(1, 19)) + [30]:
            self.x[r] = GARBAGE
        self.x[0] = self.guest_to_host(guest)
        # Flags are also unspecified across a call.
        self.n = self.z = self.c = self.v = 1

    @staticmethod
    def _decode_bitmask(immr, imms):
        """
        Logical-immediate decode. Deliberately delegates to the project's
        existing decoder, which test_bitmask.py already checks against capstone
        over all 11,328 legal encodings. Writing a second implementation here
        would just create a second thing that can be wrong -- and the first
        hand-rolled version of that decoder was wrong on 87% of encodings while
        looking entirely plausible.
        """
        from ff7nx_resolve import decode_bitmask
        v = decode_bitmask(0, 0, immr, imms)
        if v is None:
            raise Unsupported('reserved logical immediate immr=%d imms=%d'
                              % (immr, imms))
        return v & M32
