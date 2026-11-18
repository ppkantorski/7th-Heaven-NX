"""BUILD 917: a line opened on a second window plays at once on slot B.

tin_1: the middle manager talks on window 1 and Tifa's "Barret!!" opens on
window 0; zz4: Vincent's "Lucrecia!!" on window 1 and Lucrecia's "Stay
back!" on window 2. With one player the second line waited behind the first
(tin_1) or was superseded before it could play (zz4). These drive the real
field service cave in the emulator, with two native players.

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
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arm64emu as EM
import ff7nx_voice as V
import test_voice_execution as TV

BSS, DECODER, hostile, laid_out = TV.BSS, TV.DECODER, TV.hostile, TV.laid_out

PLAYERS = (0x720000000, 0x721000000, 0x722000000, 0x723000000)
TV_PLAYERS = PLAYERS
B = BSS + V.VOICE_B_OFF


class SecondSlot(unittest.TestCase):
    cpu = TV.Execution.cpu

    STAGED = ('tin_1/47', 'tin_1/48', 'zz4/6', 'zz4/7', 'zz4/9')

    def _service(self, auto=False, delay=0, second=True, **kw):
        mem = EM.Mem()
        st = {'creates': [], 'left': {}, 'free': list(PLAYERS),
              'deleted': [], 'stopped': set()}

        def key_at(base):
            return bytes(mem.read(base + V.VOICE_KEY_OFF, 32)).split(
                b'\0')[0].decode('latin-1')

        def path_format(cpu):
            # the preflight formats from X3 = bss + VOICE_KEY_OFF
            st['path'] = bytes(mem.read(cpu.x[3], 32)).split(
                b'\0')[0].decode()
            hostile()(cpu)

        def opened(cpu):
            hostile(DECODER if st['path'] in self.STAGED else 0)(cpu)

        def malloc(cpu):
            hostile(st['free'].pop(0))(cpu)

        def ctor(cpu):
            p = cpu.x[0]
            mem.setu(p + 0x60, DECODER, 8)
            mem.setu(DECODER, 48000, 4)
            mem.setu(DECODER + 4, 48000, 4)
            mem.setu(p + 0x98, 0, 4)
            mem.setu(p + 0x08, p + 0x200, 8)
            mem.setu(p + 0x200, p + 0x300, 8)
            mem.setu(p + 0x318, V.MESSAGE_PRE_TARGET, 8)
            mem.setu(p + 0x58, p + 0x400, 8)
            mem.setu(p + 0x400, p + 0x500, 8)
            name = bytes(mem.read(p + V.PLAYER_NAME_OFF, 32)).split(
                b'\0')[0].decode()
            st['creates'].append(name)
            st['left'][p] = 30
            hostile()(cpu)

        def delete(cpu):
            st['left'].pop(cpu.x[0], None)
            st['deleted'].append(cpu.x[0])
            hostile()(cpu)

        native = {a: hostile() for a in (
            V.OGG_WORKDIR, V.OGG_DECODER_DELETE,
            V.OGG_PLAY, V.OGG_VOLUME, V.MESSAGE_PRE_TARGET)}
        native[V.OGG_PATH_FORMAT] = path_format
        native[V.OGG_OPEN] = opened
        native[V.MALLOC] = malloc
        native[V.HOST_TICK_NOW] = hostile(1000)
        native[V.HOST_TICK_FREQUENCY] = hostile(19200000)
        native[V.OGG_CTOR] = ctor
        native[V.OGG_DELETE] = delete
        cpu = self.cpu(mem, native)
        entry, code = laid_out(
            lambda at, addr: V._build_field_clocked_voice_service(
                at, addr, BSS, duck_percent=100, auto_advance=auto,
                auto_delay_frames=delay, defer_foreign_play=True,
                second_slot=second, **kw), True)

        def tick():
            for p in list(st['left']):
                if mem.u(p + 0x98, 4) == 8:
                    st['stopped'].add(p)
                    mem.setu(p + 0x98, 1, 4)
                elif mem.u(p + 0x98, 4) == 0:
                    st['left'][p] -= 1
                    if st['left'][p] <= 0:
                        mem.setu(p + 0x98, 1, 4)
            cpu.run(entry, code)

        def publish(key, window, auto_ok=1):
            mem.write(BSS + V.VOICE_KEY_OFF,
                      key.encode() + b'\0' * (32 - len(key)))
            mem.setu(BSS + V.VOICE_PENDING_OWNER_OFF, window, 4)
            mem.setu(BSS + V.VOICE_PENDING_AUTO_OFF, auto_ok, 4)
            mem.setu(BSS + V.VOICE_PENDING_CMD_OFF, V.VOICE_CMD_PLAY, 4)

        return mem, tick, publish, st

    def test_tin_1_tifa_plays_while_the_manager_talks(self):
        mem, tick, publish, st = self._service()
        publish('tin_1/47', 1)
        tick()
        tick()
        publish('tin_1/48', 0)
        tick()
        self.assertEqual(st['creates'], ['tin_1/47', 'tin_1/48'])
        self.assertEqual(mem.u(BSS + V.VOICE_PLAYER_OFF, 8), PLAYERS[0])
        self.assertEqual(mem.u(B + V.VOICE_PLAYER_OFF, 8), PLAYERS[1])
        self.assertEqual(mem.u(B + V.VOICE_OWNER_OFF, 4), 0)
        self.assertEqual(mem.u(BSS + V.VOICE_PENDING_CMD_OFF, 4), 0)
        # both run to their ends; nothing is built twice
        for _ in range(60):
            tick()
        self.assertEqual(st['creates'], ['tin_1/47', 'tin_1/48'])
        self.assertEqual(mem.u(B + V.VOICE_PLAYER_OFF, 8), 0)

    def test_the_old_hold_is_one_switch_away(self):
        mem, tick, publish, st = self._service(second=False)
        publish('tin_1/47', 1)
        tick()
        publish('tin_1/48', 0)
        for _ in range(5):
            tick()
        self.assertEqual(st['creates'], ['tin_1/47'])        # held
        for _ in range(40):
            tick()
        self.assertEqual(st['creates'], ['tin_1/47', 'tin_1/48'])

    def test_zz4_stay_back_is_heard_before_her_next_line(self):
        mem, tick, publish, st = self._service()
        publish('zz4/6', 1)
        tick()
        publish('zz4/7', 2)
        tick()
        self.assertIn('zz4/7', st['creates'])
        # her next line on the same window while Vincent still talks ends
        # "Stay back!" first, then takes slot B
        publish('zz4/9', 2)
        tick()
        self.assertEqual(mem.u(B + V.VOICE_PENDING_CMD_OFF, 4),
                         V.VOICE_CMD_STOP)
        for _ in range(4):
            tick()
        self.assertEqual(st['creates'], ['zz4/6', 'zz4/7', 'zz4/9'])
        self.assertIn(PLAYERS[1], st['stopped'])

    def test_closing_b_window_cuts_it_without_a_press(self):
        mem, tick, publish, st = self._service(auto=True, delay=3)
        publish('tin_1/47', 1)
        tick()
        publish('tin_1/48', 0)
        tick()
        # the MESSAGE cave's close path for B's window
        mem.setu(B + V.VOICE_PENDING_CMD_OFF, V.VOICE_CMD_STOP, 4)
        for _ in range(4):
            tick()
        self.assertIn(PLAYERS[1], st['stopped'])
        self.assertEqual(mem.u(B + V.VOICE_PLAYER_OFF, 8), 0)
        self.assertEqual(mem.u(B + V.VOICE_B_WAIT_OFF, 4), 0)
        self.assertEqual(mem.u(BSS + V.VOICE_AUTO_OK_PENDING_OFF, 4), 0)

    def test_b_presses_ok_after_the_delay_when_it_ends_with_auto(self):
        mem, tick, publish, st = self._service(auto=True, delay=3)
        publish('tin_1/47', 1)
        tick()
        for _ in range(10):
            tick()
        publish('tin_1/48', 0)          # 20 frames left of the manager
        tick()
        st['left'][PLAYERS[1]] = 2       # Tifa's clip is short
        presses = []
        for _ in range(12):
            tick()
            presses.append(mem.u(BSS + V.VOICE_AUTO_OK_PENDING_OFF, 4))
            if presses[-1] == 1:
                # the input cave consumes the one-shot
                mem.setu(BSS + V.VOICE_AUTO_OK_PENDING_OFF, 0, 4)
        self.assertEqual(presses.count(1), 1)
        first = presses.index(1)
        self.assertGreaterEqual(first, 3)               # after the delay
        self.assertEqual(mem.u(BSS + V.VOICE_PLAYER_OFF, 8), PLAYERS[0])

    def test_zz4_the_first_slots_press_waits_for_slot_b(self):
        """BUILD 920: Vincent (first slot) ends first; his Auto press let his
        script fade out and map-jump, cutting Lucrecia's "Stay back!" (slot
        B). His press now waits until her player is gone."""
        mem, tick, publish, st = self._service(auto=True, delay=3)
        publish('zz4/6', 1)
        tick()
        publish('zz4/7', 2)
        tick()
        st['left'][TV_PLAYERS[0]] = 2          # Vincent ends now
        st['left'][TV_PLAYERS[1]] = 20         # Lucrecia goes on
        fired = []
        for i in range(40):
            tick()
            v = mem.u(BSS + V.VOICE_AUTO_OK_PENDING_OFF, 4)
            b_alive = mem.u(B + V.VOICE_PLAYER_OFF, 8) != 0
            if v == 1:                         # the input cave would press
                fired.append((i, b_alive))
                mem.setu(BSS + V.VOICE_AUTO_OK_PENDING_OFF, 0, 4)
        assert fired, 'no press at all'
        assert all(not alive for _i, alive in fired), fired
        assert len(fired) == 2                 # his, then hers

    def test_an_absent_clip_on_the_second_window_is_a_no_op(self):
        mem, tick, publish, st = self._service()
        publish('tin_1/47', 1)
        tick()
        publish('tin_1/99', 0)          # not staged
        tick()
        tick()
        self.assertEqual(st['creates'], ['tin_1/47'])
        self.assertEqual(mem.u(B + V.VOICE_PLAYER_OFF, 8), 0)
        self.assertEqual(mem.u(B + V.VOICE_PENDING_CMD_OFF, 4), 0)

    def test_world_and_battle_never_carry_it(self):
        def words(**kw):
            return V._build_field_clocked_voice_service(
                0x600000, lambda i: 0x600000 + i * 4, BSS, duck_percent=100,
                **kw)
        self.assertEqual(words(world_mode=True, second_slot=True),
                         words(world_mode=True))
        self.assertEqual(words(battle_mode=True, second_slot=True),
                         words(battle_mode=True))

    def test_message_cave_close_path_reaches_slot_b(self):
        base = V._build_message_command_cave(
            0x600000, lambda i: 0x600000 + i * 4, BSS)
        both = V._build_message_command_cave(
            0x600000, lambda i: 0x600000 + i * 4, BSS, second_slot=True)
        self.assertEqual(len(both) - len(base), 8)

    def test_block_sits_in_the_page_tail(self):
        self.assertEqual(V.VOICE_B_OFF, 0x2B0)
        self.assertLessEqual(V.VOICE_PAUSED_OFF + 4, V.VOICE_B_OFF)
        self.assertLessEqual(V.VOICE_B_OFF + V.VOICE_B_BYTES,
                             V.VOICE_PAGE_OFF + 0x100)


if __name__ == '__main__':
    unittest.main()
