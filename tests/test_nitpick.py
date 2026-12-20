"""BUILD 641: the Nitpick mod (ff7nx_nitpick).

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
import struct
import sys
from types import SimpleNamespace as NS

import pytest

HERE = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, HERE)

import ff7nx_nitpick as N        # noqa: E402
import a64 as A                  # noqa: E402

DUMP_MAIN = os.path.join(HERE, 'dump', 'exefs', 'main')
need_dump = pytest.mark.skipif(not os.path.isfile(DUMP_MAIN), reason='needs the game dump')
NIT = NS(manifest=NS(mod_id=N.MOD_ID, name='Nitpick'), filename='Nitpick.iro')
OTHER = NS(manifest=NS(mod_id='x', name='Other'), filename='o.iro')


def test_locked_and_effective():
    assert N.locked_option(NIT, 'NITPICK-TITLEMUSIC')
    assert N.locked_option(NIT, 'optic-blast')
    assert N.locked_option(NIT, 'NITPICK-TITLE') is None
    assert N.locked_option(OTHER, 'NITPICK-TITLEMUSIC') is None
    eff = N.effective({'NITPICK-TITLEMUSIC': 1, 'LIGHT-WORLD': 2, 'NITPICK-TITLE': 2})
    assert eff['NITPICK-TITLEMUSIC'] == 0 and eff['LIGHT-WORLD'] == 0
    assert eff['NITPICK-TITLE'] == 2 and eff['ffnx_aspect_ratio'] == 0


def test_carried_hext():
    assert N.carried_hext('/c/Nitpick/title_screen_midgar43/hext/start.txt')
    assert N.carried_hext('credits_vanilla\\credits\\hext\\02.txt')
    assert not N.carried_hext('/c/Nitpick/other/hext/x.txt')


def test_texture_jobs_later_folder_wins():
    plan = {'folders': ['avatar_red/red_fix_sywu_ui/', 'title_screen_midgar43/',
                        'pixelback/']}
    entries = ['avatar_red\\Red_Fix_SYWU_UI\\Menu\\red_00.dds',
               'pixelback\\menu\\red_00.dds',
               'title_screen_midgar43\\menu\\buster_00.dds',
               'title_screen_midgar43\\hext\\start.txt',
               'credits_hd\\credits\\cr\\ff7logo_a_00.dds']
    jobs = N.texture_jobs(plan, entries)
    assert jobs == {'menu_us.lgp': {'red.tex': 'pixelback\\menu\\red_00.dds',
                                    'buster.tex': 'title_screen_midgar43\\menu\\buster_00.dds'}}


@need_dump
def test_module_words():
    import ff7nx_audio_cave as AC
    import ff7nx_cave
    import nxmap
    text = AC.segments(open(DUMP_MAIN, 'rb').read())[1][0]
    pool = ff7nx_cave.HolePool(bytearray(text), starts=set(nxmap.Main(DUMP_MAIN).arm_starts))
    w = N.module_words(text, {'title': True, 'title_menu': True, 'credits': True}, pool)
    assert w[N.CREDITS_LOOP] == (A.sub_imm(9, 8, 6), A.sub_imm(9, 8, 1))
    for va, (reg, axis) in N.TITLE_READS.items():
        assert w[va][1] == A.movz(reg, N.TITLE_X if axis == 'x' else N.TITLE_Y + 2 * N.TITLE_ROW)
    for va in list(N.TITLE_QUAD) + list(N.CREDITS_QUAD):
        assert (w[va][1] >> 26) == 0b000101          # b cave
    assert N.module_words(text, {}, pool) == {}


def test_never_switches_other_mods_off():
    """BUILD 641b: log 393 -- Nitpick's background fixes turned Cosmos Limit
    Break's field art off through its compatibility rules."""
    assert N.ignores_rule(NIT, '0') and N.ignores_rule(NIT, 0)
    assert not N.ignores_rule(NIT, 3)                 # 60 FPS mode for Diamond 60FPS
    assert not N.ignores_rule(OTHER, 0)
    on = {k: 1 for k in N.BG_FIXES}
    assert all(N.effective(on, clb=True)[k] == 1 for k in N.BG_FIXES)   # 641c: kept
    assert N.locked_option(NIT, 'NITPICK-BGMD8_2', clb=True) is None


def test_ultima_world_skeleton_draws_its_neck(tmp_path):
    """BUILD 644c: Nitpick's dyb.hrc lists EEC1 twice and never EEC."""
    import ff7nx_nitpick as N
    hrc = tmp_path / 'dyb.hrc'
    hrc.write_bytes(b':HEADER_BLOCK 2\r\n:SKELETON ultima_sk\r\n:BONES 29\r\n\r\n'
                    b'head\r\nchest\r\n13.0314\r\n3 EEC1 EEC1 EEC2\r\n')
    rsd = tmp_path / 'eec.rsd'
    rsd.write_bytes(b'@RSD940102\r\n')
    files = {'dyb.hrc': (str(hrc), None), 'eec.rsd': (str(rsd), None)}
    out = N.fix_world_files(files, str(tmp_path / 'c'))
    data = open(out['dyb.hrc'][0], 'rb').read()
    assert b'3 EEC EEC1 EEC2\r\n' in data and b'EEC1 EEC1' not in data
    assert out['eec.rsd'] == files['eec.rsd']
    # any other skeleton is left alone
    other = tmp_path / 'x.hrc'
    other.write_bytes(b':SKELETON diaweap_sk\r\n3 EEC1 EEC1 EEC2\r\n')
    files['dyb.hrc'] = (str(other), None)
    assert N.fix_world_files(files, str(tmp_path / 'c'))['dyb.hrc'] == files['dyb.hrc']


# ---------------------------------------------------------------- BUILD 925
SYW = N.SYW_FIELD_ID
CLB = N.CLB_ID


def _man(clb_folders):
    """Nitpick's truck fix as 1.84 (SYW only) or 2.01 (SYW + CLB) declare it."""
    if not clb_folders:
        return NS(folders=[('field_map_truck\\Midgar5_Truck_Fix_SYW',
                            "(NITPICK-BGMD8_2 = 1 AND MOD(%s))" % SYW)], options=[],
                  folder_conditions={})
    return NS(folders=[
        ('field_map_truck\\Midgar5_Truck_Fix_SYW',
         '(NITPICK-BGMD8_2 = 1 AND MOD(%s) AND NOT(MOD(%s)))' % (SYW, CLB)),
        ('field_map_truck\\Midgar5_Truck_Fix_CLB',
         '(NITPICK-BGMD8_2 = 1 AND MOD(%s) AND NOT(MOD(%s)))' % (CLB, SYW))],
        options=[], folder_conditions={})


def _folders(man, active, clb):
    import iro
    keep = iro.ACTIVE_MOD_IDS
    try:
        iro.ACTIVE_MOD_IDS = set(active)
        eff = N.effective({'NITPICK-BGMD8_2': 1}, clb=clb, manifest=man)
        return [f.split('\\')[-1] for f in iro.active_folders(man, eff)]
    finally:
        iro.ACTIVE_MOD_IDS = keep


def test_925_background_fixes_survive_cosmos_on_2_01():
    """2.01 gates SYW pages on 'Cosmos off' and CLB pages on 'SYW off':
    counting SYW as present with Cosmos on switched both off."""
    assert N.has_clb_folders(_man(True)) and not N.has_clb_folders(_man(False))
    assert _folders(_man(True), {N.MOD_ID, CLB}, True) == ['Midgar5_Truck_Fix_CLB']
    assert _folders(_man(True), {N.MOD_ID}, False) == ['Midgar5_Truck_Fix_SYW']
    # 1.84: unchanged -- SYW's pages, with or without Cosmos
    assert _folders(_man(False), {N.MOD_ID, CLB}, True) == ['Midgar5_Truck_Fix_SYW']
    assert _folders(_man(False), {N.MOD_ID}, False) == ['Midgar5_Truck_Fix_SYW']


def test_925_sywu_fixes_need_their_mod():
    import iro
    keep = iro.ACTIVE_MOD_IDS
    spell, battle = N.SYWU_REQUIRES['SYWU-SPELL'][0], N.SYWU_REQUIRES['SYWU-BATTLE'][0]
    try:
        iro.ACTIVE_MOD_IDS = {N.MOD_ID, spell}
        eff = N.effective({'SYWU-SPELL': 1, 'SYWU-BATTLE': 1})
        assert eff['SYWU-SPELL'] == 1 and eff['SYWU-BATTLE'] == 0
        iro.ACTIVE_MOD_IDS = {N.MOD_ID, battle}
        eff = N.effective({'SYWU-SPELL': 1, 'SYWU-BATTLE': 1})
        assert eff['SYWU-SPELL'] == 0 and eff['SYWU-BATTLE'] == 1
    finally:
        iro.ACTIVE_MOD_IDS = keep
    assert N.locked_option(NIT, 'SYWU-BATTLE', active={N.MOD_ID})
    assert N.locked_value(NIT, 'SYWU-BATTLE', active={N.MOD_ID}) == 0
    assert N.locked_option(NIT, 'SYWU-SPELL', active={N.MOD_ID, spell}) is None
    assert N.locked_value(NIT, 'SYWU-SPELL', active={N.MOD_ID, spell}) is None
    # the caller does not know the mods: nothing extra is locked
    assert N.locked_option(NIT, 'SYWU-BATTLE') is None


def test_925_cloud_knee_fix_off_with_chibi():
    import iro
    chibi = N.CONFLICTS['CLOUD-KNEE-FIX'][0]
    keep = iro.ACTIVE_MOD_IDS
    try:
        iro.ACTIVE_MOD_IDS = {N.MOD_ID, chibi}
        assert N.effective({'CLOUD-KNEE-FIX': 1})['CLOUD-KNEE-FIX'] == 0
        iro.ACTIVE_MOD_IDS = {N.MOD_ID}
        assert N.effective({'CLOUD-KNEE-FIX': 1})['CLOUD-KNEE-FIX'] == 1
    finally:
        iro.ACTIVE_MOD_IDS = keep
    assert 'Chibi' in N.locked_option(NIT, 'CLOUD-KNEE-FIX', active={chibi})
    assert N.locked_option(NIT, 'CLOUD-KNEE-FIX', active=set()) is None


def test_925_spell_files_go_to_the_higher_priority_mod():
    import build
    syw, nit = NS(filename='syw.iro'), NS(filename='Nitpick.iro')
    files = [   # build order: later = higher priority
        ('FF7SYWU\\Base\\magic\\ff7\\data\\battle\\blue\\sflea\\flea_3_00.dds', 'a', syw),
        ('FF7SYWU\\Base\\magic\\ff7\\data\\battle\\blue\\sflea\\flea_4_00.dds', 'b', syw),
        ('battle_spell_fix\\Base\\magic\\ff7\\data\\battle\\blue\\sflea\\flea_4_00.dds', 'c', nit),
    ]
    out = build.spell_dds_by_priority(files)
    assert [f for _r, f, _m in out] == ['a', 'c']
    # the other order: SYW above Nitpick keeps SYW's
    out = build.spell_dds_by_priority([files[2], files[0], files[1]])
    assert sorted(f for _r, f, _m in out) == ['a', 'b']
    # one mod's own duplicates are never dropped against each other
    same = [('x\\magic\\a\\k_00.dds', '1', syw), ('y\\magic\\a\\k_00.dds', '2', syw)]
    assert len(build.spell_dds_by_priority(same)) == 2


def test_926_ultima_title_survives_the_psx_gate():
    """2.02: `ff7_psx_mode = 0 AND NITPICK-TITLE = 1`."""
    import iro
    st = N.effective({'NITPICK-TITLE': 1})
    assert iro.evaluate('(ff7_psx_mode = 0 AND NITPICK-TITLE = 1)', st)
    assert not iro.evaluate('(ff7_psx_mode = 1 AND NITPICK-TITLE = 1)', st)


def test_926_battle_backgrounds_need_syw_battle():
    syw = N.SYWU_REQUIRES['NITPICK-BATTLEBG'][0]
    assert N.locked_value(NIT, 'NITPICK-BATTLEBG', active={N.MOD_ID}) == 0
    assert N.locked_option(NIT, 'NITPICK-BATTLEBG', active={syw}) is None


def _anim(rows):
    import struct
    return (struct.pack('<3I', 1, len(rows), (len(rows[0]) - 6) // 3)
            + bytes(24) + b''.join(struct.pack('<%df' % len(r), *r) for r in rows))


def test_926_knee_fix_animations_at_60_fps(tmp_path):
    import struct
    rows = [[350, 0, 0, 350, 2, 0, 10, 0, 0], [10, 0, 0, 10, 4, 0, 350, 0, 0]]
    raw = _anim([[float(x) for x in r] for r in rows])
    out = N.double_frames(raw)
    assert N._anim_shape(out) == (3, 9)
    mid = struct.unpack_from('<9f', out, 36 + 36)
    assert mid[0] % 360 == 0 and mid[6] % 360 == 0       # the short way round
    assert mid[3:5] == (180.0, 3.0)                      # positions: plain
    knee = tmp_path / 'Field_Model_Cloud' / 'char.lgp'
    knee.mkdir(parents=True)
    (knee / 'a.a').write_bytes(raw)
    (knee / 'one.a').write_bytes(_anim([[0.0] * 9]))
    fps = tmp_path / 'fps.a'

    def run(frames, on=True):
        fps.write_bytes(_anim([[0.0] * 9] * frames))
        mod = NS(filename='f', manifest=NS(mod_id=N.FPS_MOD_ID),
                 files_for=lambda *a, **k: [('FieldAnimation/char/A.A', str(fps), '')])
        bucket = {'a.a': (str(knee / 'a.a'), NIT), 'one.a': (str(knee / 'one.a'), NIT)}
        return N.retime_knee_fix(bucket, [mod] if on else [], {},
                                 str(tmp_path / 'c')), bucket
    n, bucket = run(3)
    assert n == 1 and open(bucket['a.a'][0], 'rb').read() == out
    assert run(2)[0] == 0 and run(3, on=False)[0] == 0   # 30 FPS, or no mod
