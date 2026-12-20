"""BUILD 756: user settings vs locked developer settings.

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
import os
import shutil
import struct
import tempfile
import unittest

import ff7nx_dockres as D

ROOT = nxpaths.ROOT
MAIN = os.path.join(ROOT, 'dump', 'exefs', 'main')
SDK = os.path.join(ROOT, 'dump', 'exefs', 'sdk')
need_dump = unittest.skipUnless(os.path.isfile(MAIN) and os.path.isfile(SDK),
                                'no dump/exefs/main + sdk')


def _dis(img, a, n=80):
    """Follow a laid-out cave (runs joined by plain `b`) to its br / ret."""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    out = []
    for _ in range(n):
        i = next(cs.disasm(img[a:a + 4], a))
        text = ('%s %s' % (i.mnemonic, i.op_str)).strip()
        if i.mnemonic == 'b':
            t = int(i.op_str.strip('#'), 16)
            if t == 0x11524E0:
                out.append('b CreateLayer@plt')
                return out
            a = t
            continue
        out.append(text)
        if i.mnemonic in ('br', 'ret'):
            return out
        a += 4
    return out


def _target(img, va):
    w = struct.unpack_from('<I', img, va)[0]
    imm = w & 0x3FFFFFF
    if imm & 0x2000000:
        imm -= 0x4000000
    return va + 4 * imm


class Modes(unittest.TestCase):
    def test_env(self):
        self.assertIsNone(D.mode({}))
        self.assertIsNone(D.mode({D.ENV: 'off'}))
        self.assertEqual(D.mode({D.ENV: '1080'}), (1920, 1080))
        self.assertEqual(D.mode({D.ENV: '900p'}), (1600, 900))
        self.assertEqual(D.mode({D.ENV: 'always'}), (1920, 1080))
        self.assertTrue(D.always({D.ENV: 'always'}))
        self.assertFalse(D.always({D.ENV: '1080'}))

    def test_factor_keeps_the_scene_target(self):
        """fcvtzs(logical * (1080 / H)) for logical = H*16/9 and H*4/3."""
        import numpy as np
        for h, wide, narrow in ((720, 1920, 1440), (900, 1920, 1440),
                                (1080, 1920, 1440)):
            f = np.float32(1080.0) / np.float32(h)
            self.assertEqual(int(np.float32(h * 16 // 9) * f), wide)
            self.assertEqual(int(np.float32(h * 4 // 3) * f), narrow)
            self.assertEqual(int(np.float32(h) * f), 1080)
        self.assertEqual(np.float32(1080.0) / np.float32(720), np.float32(1.5))

    def test_never_invalidates_an_archive(self):
        import build
        self.assertIn(D.ENV, build.ARCHIVE_NEUTRAL_ENV)


@need_dump
class Patch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.out = os.path.join(cls.tmp, 'main')
        cls.ok = D.apply_to_nso(MAIN, cls.out, SDK, (1920, 1080))
        import nxmap
        cls.img = nxmap.Main(cls.out).img

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_anchor_is_a_load_time_slot(self):
        """BUILD 761b: GetOperationMode's PLT slot did not hold the function
        on hardware (docked boot jumped into nothing); longjmp's GLOB_DAT
        slot is written by rtld at load."""
        import nxmap
        slot, delta, first8, name = D.sdk_target(
            bytes(nxmap.Main(MAIN).img), SDK)
        self.assertEqual((name, slot), ('longjmp', 0x12CEC40))
        self.assertEqual(delta, 0x3ADDF0 - 0x4B90C4)
        self.assertEqual(first8, 0xA9014FF4D100C3FF)   # sub sp; stp x20,x19

    def test_layer_cave(self):
        self.assertTrue(self.ok)
        got = _dis(self.img, _target(self.img, D.LAYER_SITE))
        self.assertEqual(got[:9], [
            'stp x29, x30, [sp, #-0x20]!', 'mov x29, sp',
            'stp x0, x1, [sp, #0x10]', 'bl #0x1151800', 'bl #0x1151830',
            'cmp w0, #1', 'ldp x0, x1, [sp, #0x10]',
            'ldp x29, x30, [sp], #0x20', got[8]])
        self.assertTrue(got[8].startswith('b.ne '))
        self.assertEqual(_dis(self.img, int(got[8].split('#')[1], 16)),
                         ['b CreateLayer@plt'])
        # BUILD 926: the rest of the cave is run, not read -- see Switch2
        self.assertEqual(got[9:11], ['adrp x16, #0x12ce000',
                                     'ldr x16, [x16, #0xc40]'])

    def test_getters_and_factor(self):
        self.assertEqual(_dis(self.img, _target(self.img, D.GET_W)), [
            'adrp x0, #0x3feb000', 'ldr w0, [x0, #0x730]', _dis(
                self.img, _target(self.img, D.GET_W))[2], 'mov w0, #0x500',
            'ret'])
        self.assertEqual(_dis(self.img, _target(self.img, D.GET_H))[:2], [
            'adrp x0, #0x3feb000', 'ldr w0, [x0, #0x734]'])
        self.assertEqual(_dis(self.img, _target(self.img, D.FACTOR_SITE)), [
            'ucvtf s1, w0', 'mov w16, #0x438', 'ucvtf s0, w16',
            'fdiv s0, s0, s1', 'ret'])

    def test_refuses_a_module_it_already_patched(self):
        self.assertFalse(D.apply_to_nso(self.out, self.out + '.2', SDK,
                                        (1920, 1080)))


@need_dump
class Always(unittest.TestCase):
    """BUILD 762: 1080p in every mode -- no operation-mode query."""
    def test_cave_has_no_mode_test(self):
        tmp = tempfile.mkdtemp()
        try:
            out = os.path.join(tmp, 'main')
            self.assertTrue(D.apply_to_nso(MAIN, out, SDK, (1920, 1080),
                                           every=True))
            import nxmap
            img = nxmap.Main(out).img
            got = _dis(img, _target(img, D.LAYER_SITE))
            self.assertEqual(got[:2], ['adrp x16, #0x12ce000',
                                       'ldr x16, [x16, #0xc40]'])
            self.assertFalse([x for x in got if x.startswith('bl ')])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Fault(Exception):
    """A read of an address nothing is mapped at: the game crashes."""


def _run(img, regs, mem, mode=1):
    """Run the layer cave. `mem` = {run-time address: 64-bit value}, reads
    of exefs/main's own slots included. -> ('stock' | target, regs)."""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    r = {'x%d' % i: 0xDEAD0000 + i for i in range(31)}
    r.update(regs, sp=0x7000000000)
    stack, flags, pc = {}, None, _target(img, D.LAYER_SITE)

    def val(x):
        x = x.strip()
        if x.startswith('#'):
            return int(x[1:], 0)
        if x in ('xzr', 'wzr'):
            return 0
        return r['x' + x[1:]] & 0xFFFFFFFF if x[0] == 'w' else r[x]

    def load(a, n):
        if a in stack:
            return stack[a]
        base = a & ~7
        if base not in mem:
            raise Fault(hex(a))
        return (mem[base] >> (8 * (a - base))) & ((1 << (8 * n)) - 1)
    for _ in range(300):
        i = next(cs.disasm(img[pc:pc + 4], pc))
        m, ops = i.mnemonic, i.op_str
        a = [x.strip() for x in ops.replace('[', '').replace(']', '')
             .replace('!', '').split(',')]
        nxt = pc + 4
        if m == 'b':
            nxt = val(a[0])
            if nxt == 0x11524E0:
                return 'stock', r
        elif m in ('b.eq', 'b.ne'):
            if flags == (m == 'b.eq'):
                nxt = val(a[0])
        elif m == 'br':
            return r[a[0]], r
        elif m == 'bl':
            r.update({'x%d' % k: 0xBAD0000 + k for k in range(18)})
            r['x0'] = mode
        elif m == 'stp':
            if len(a) == 4 and '!' in ops:
                r['sp'] += val(a[3])
                at = r['sp']
            else:
                at = r['sp'] + val(a[3])
            stack[at], stack[at + 8] = r[a[0]], r[a[1]]
        elif m == 'ldp':
            at = r['sp'] + (0 if '],' in ops else val(a[3]))
            r[a[0]], r[a[1]] = stack[at], stack[at + 8]
            if '],' in ops:
                r['sp'] += val(a[3])
        elif m in ('adrp', 'mov'):
            r['x' + a[0][1:]] = val(a[1]) if a[1] != 'sp' else r['sp']
        elif m == 'movk':
            sh = int(a[2].split('#')[1]) if len(a) > 2 else 0
            k = 'x' + a[0][1:]
            r[k] = (r[k] & ~(0xFFFF << sh)) | (val(a[1]) << sh)
        elif m == 'ldr':
            n = 8 if a[0][0] == 'x' else 4
            r['x' + a[0][1:]] = load(r[a[1]] + (val(a[2]) if len(a) > 2 else 0), n)
        elif m in ('add', 'sub'):
            v = val(a[2]) * (1 if m == 'add' else -1)
            r[a[0]] = (val(a[1]) + v) & (1 << 64) - 1
        elif m == 'cmp':
            flags = val(a[0]) == val(a[1])
        else:
            raise AssertionError('not emulated: %s %s' % (m, ops))
        pc = nxt
    raise AssertionError('did not end')


@need_dump
class Switch2(unittest.TestCase):
    """BUILD 926, issue 4. The cave run with each console's modules in place.
    Reading anything that is not mapped there raises Fault."""
    SDK_AT, COMPAT_AT = 0x5000000000, 0x6000000000

    @classmethod
    def setUpClass(cls):
        import nxmap
        cls.tmp = tempfile.mkdtemp()
        cls.img = {}
        for every in (False, True):
            out = os.path.join(cls.tmp, 'main%d' % every)
            assert D.apply_to_nso(MAIN, out, SDK, (1920, 1080), every=every)
            cls.img[every] = nxmap.Main(out).img
        main = bytes(nxmap.Main(MAIN).img)
        sdk = D._load_nso(SDK)
        cls.S = S = D.defined_symbols(sdk)
        g = D.glob_dat_slots(main)
        cls.a, cls.b = g['longjmp'][0], g['_ZNSt12length_errorD1Ev'][0]
        cls.odd = D._plt_got(main, D.imports(MAIN)[D.SYM_ODD])
        t = S[D.SYM_CREATE_WH]
        cls.sdk_code = {cls.SDK_AT + t: struct.unpack_from('<Q', sdk, t)[0]}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def go(self, mem, every=True, mode=1):
        where, r = _run(self.img[every], {'x0': 0x111, 'x1': 0x222}, mem, mode)
        self.assertEqual((r['x0'], r['x1'], r['sp']),
                         (0x111, 0x222, 0x7000000000))
        if where != 'stock':
            self.assertEqual((r['x2'], r['x3']), (1920, 1080))
        return where

    def switch1(self, odd):
        return dict(self.sdk_code, **{}) | {
            self.a: self.SDK_AT + self.S['longjmp'],
            self.b: self.SDK_AT + self.S['_ZNSt12length_errorD1Ev'],
            self.odd: odd}

    def switch2(self, word=D.COMPAT_WORD):
        f = self.COMPAT_AT + 0x25D9E0
        at = f + D.COMPAT_DELTA + D.COMPAT_OFF
        return {self.a: 0x6100001230, self.b: 0x6200004560, self.odd: f,
                at & ~7: word << (8 * (at & 7))}

    def test_switch_1_never_uses_the_lazy_slot(self):
        """761b: a PLT slot did not hold the function on Switch 1. Whatever
        is in this one, the result is the sdk's CreateLayer."""
        want = self.SDK_AT + self.S[D.SYM_CREATE_WH]
        for odd in (0, 0x1150E80, self.SDK_AT + self.S[D.SYM_ODD]):
            for every in (True, False):
                self.assertEqual(self.go(self.switch1(odd), every), want)
        self.assertEqual(self.go(self.switch1(0), False, mode=0), 'stock')

    def test_switch_2_gets_nncompats_overload(self):
        want = self.COMPAT_AT + 0x25D9E0 + D.COMPAT_DELTA
        self.assertEqual(self.go(self.switch2()), want)
        self.assertEqual(self.go(self.switch2(), False), want)
        self.assertEqual(self.go(self.switch2(), False, mode=0), 'stock')

    def test_another_switch_2_firmware_stays_at_720p(self):
        self.assertEqual(self.go(self.switch2(0xD503201F)), 'stock')

    def test_a_different_sdk_still_falls_back(self):
        mem = self.switch1(0)
        for k in self.sdk_code:
            mem[k] ^= 1
        self.assertEqual(self.go(mem), 'stock')

    def test_without_room_switch_1_keeps_1080p(self):
        import nxmap
        from ff7nx_cave import NoRoom
        real = D.build_patches
        logs = []

        def full(*a):
            if a[-1] is not None:
                raise NoRoom('full')
            return real(*a)
        D.build_patches = full
        try:
            out = os.path.join(self.tmp, 'full')
            self.assertTrue(D.apply_to_nso(MAIN, out, SDK, (1920, 1080),
                                           logs.append))
        finally:
            D.build_patches = real
        self.assertTrue([x for x in logs if 'Switch 1 only' in x])
        self.assertEqual(_run(nxmap.Main(out).img, {}, self.switch1(0))[0],
                         self.SDK_AT + self.S[D.SYM_CREATE_WH])

    def test_the_v118_cave_faulted_on_switch_2(self):
        """The model reproduces the report."""
        import nxmap
        real = D.build_patches
        D.build_patches = lambda *a: real(*a[:-1])           # no witness
        try:
            out = os.path.join(self.tmp, 'old')
            self.assertTrue(D.apply_to_nso(MAIN, out, SDK, (1920, 1080),
                                           every=True))
        finally:
            D.build_patches = real
        img = nxmap.Main(out).img
        with self.assertRaises(Fault):
            _run(img, {}, self.switch2())
        self.assertEqual(_run(img, {}, self.switch1(0))[0],
                         self.SDK_AT + self.S[D.SYM_CREATE_WH])


if __name__ == '__main__':
    unittest.main()
