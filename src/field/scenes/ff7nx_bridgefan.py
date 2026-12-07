"""ff7nx_bridgefan.py -- mtnvl3 (the Lifestream's Mt. Nibel memory): the
second village boy no longer gets stuck at the foot of the bridge. BUILD 916.

REPORT (1.1.5, hardware): when Tifa nurses Cloud and the Lifestream begins,
the game stops in mtnvl3 with one boy (nible_boy) part-way onto the bridge,
at 1x and 3x alike.

THE SCENE (game moment 1178; identical to vanilla in every build): young
Tifa crosses the bridge; the two boys walk to the bridge foot (0x1057, -0x6A0)
and onto it; one hops; both turn and react; they walk back; young Cloud
follows Tifa; then the field jumps on. The director WAITS (REQEW) on the
second boy's walk out and on the first boy's walk back.

THE CAUSE: the walkmesh. Triangles 30, 31, 32, 34, 37, 38, 39 and 40 meet at
one vertex, (4215, -1715), right at the bridge foot: a fan of thin wedges.
The engine only lets a step enter a triangle that shares an EDGE with the
current one, so a step that passes close to that vertex can land in a wedge
that only touches it at the point, and is refused; the walker then retries
for ever. Measured on the real walkmesh (straight walks, step sizes 0.5..16):

    leg (target: the foot)          passes the fan at   refused at steps
    boy 2 out   start -> foot            4.5 units      4, 5, 6 ... 16
    boy 1 back  foot  -> boy 2 start     4.5 units      4, 5, 6 ... 16
    boy 2 back  foot  -> boy 2 start     4.5 units      4, 5, 6 ... 16
    boy 1 out   start -> foot           13.3 units      8, 14, 16

Which steps a game takes depends on speed and frame rate, so a walk that gets
by in one setup can catch in another (the 60 FPS field takes half steps). The
picture matches the first row: boy 1 arrived, boy 2 never left his start
(off-screen right), and the scene waits for him.

THE FIX: the four MOVEs to the foot go to (4169, -1718) instead, 26 units
along the slope. Every leg of both boys then clears the fan by 26-46 units
and is accepted at every step size tested. Nothing else changes: same
opcodes, same length, same scene.

SAFETY: the 6-byte MOVE must occur exactly four times in mtnvl3's section 1,
or the field is left alone. Idempotent. SEVENTH_NX_NO_BRIDGEFAN=1 disables.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import os

OFF_ENV = 'SEVENTH_NX_NO_BRIDGEFAN'
# BUILD 923: OFF by default. Its premise was wrong: the game's own walk step
# (x86 0x636C41, run in an emulator on mtnvl3's real walkmesh) takes both
# boys over the vanilla bridge-foot waypoint at every step size, with and
# without our walk-height and step patches, and the hang survived 916 on
# hardware (2026-12-06 video: the second boy stops mid-bridge, the first
# never walks). Kept only so SEVENTH_NX_BRIDGEFAN=1 can still reproduce 916.
ON_ENV = 'SEVENTH_NX_BRIDGEFAN'
FIELD = 'mtnvl3'
OLD = bytes.fromhex('a8 00 57 10 60 f9'.replace(' ', ''))   # MOVE (4183, -1696)
NEW = bytes.fromhex('a8 00 49 10 4a f9'.replace(' ', ''))   # MOVE (4169, -1718)
COUNT = 4


def disabled():
    if os.environ.get(OFF_ENV, '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return True
    return os.environ.get(ON_ENV, '').strip().lower() not in (
        '1', 'true', 'yes', 'on')


def fix_sec1(sec1):
    """(section 1, moves changed). Raises if the scene is not as expected."""
    if sec1.count(NEW) == COUNT and sec1.count(OLD) == 0:
        return sec1, 0                                   # already applied
    if sec1.count(OLD) != COUNT or sec1.count(NEW) != 0:
        raise ValueError('expected %d MOVEs to the bridge foot, found %d'
                         % (COUNT, sec1.count(OLD)))
    return sec1.replace(OLD, NEW), COUNT


def apply_to_flevel(archive, payloads, encode=None, log=lambda *_: None):
    import lgp
    st = {'names': [], 'refused': []}
    if disabled():
        return st
    entry = archive.index.get(FIELD)
    if entry is None or not archive.is_field(entry):
        return st
    encode = encode or archive.encode_field
    try:
        p = payloads.get(FIELD)
        raw = lgp.lzs_decompress(p[4:]) if p else archive.decompressed(entry)
        parts = list(lgp.split_sections(raw))
        import struct
        last = struct.unpack('<9I', raw[6:lgp.FIELD_HEADER_LEN])[-1]
        trailer = raw[last + 4 + len(parts[8]):]        # e.g. a CMFS trailer
        parts[0], n = fix_sec1(parts[0])
    except Exception as exc:                                   # noqa: BLE001
        st['refused'].append((FIELD, str(exc)[:120]))
        return st
    if n:
        payloads[FIELD] = encode(lgp.join_sections(parts) + trailer)
        st['names'].append(FIELD)
    return st


def summarise(st):
    out = []
    if st.get('names'):
        out.append('  BRIDGE FAN (BUILD 916): mtnvl3, the Lifestream\'s bridge '
                   'memory -- the boys\' walks to the bridge foot no longer '
                   'graze the 8-triangle fan vertex there (the second boy got '
                   'stuck and the scene waited for ever). %s=1 disables.'
                   % OFF_ENV)
    for name, why in st.get('refused', ()):
        out.append('  ! bridge fan %s: %s' % (name, why))
    return '\n'.join(out)
