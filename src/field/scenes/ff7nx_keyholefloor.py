"""ff7nx_keyholefloor.py -- onna_5 (Honey Bee Inn, the Lover's Room keyhole):
the view no longer catches while you look around. BUILD 926.

REPORT (hardware, 2026-12-20): "every once in a while as i move around the
camera looking in the keyhole, it gets stuck and i cant move it past points,
until i move around more".

THE CAUSE is in the original game. The view has no scroll commands: the camera
follows an INVISIBLE Cloud who walks the room's real floor (walkmesh triangles
15..51), so he is stopped by the bed, the furniture and the walls, none of
which can be seen as obstacles. His collision radius is 0 (SLIDR 0), which
also switches off the engine's wall sliding: its two side probes sit on top of
him, so he stops dead instead of turning along the wall. The game's own walk
step (x86 0x636C41, the recompiled code run natively on the real floor) gives
the same path with and without our patches.

THE FIX. He walks his own open floor instead:
  * two triangles are appended to onna_5's walkmesh. They are the part of one
    plane the camera can use, seen through the room's camera: x -240..240,
    y -72..72. The quad is larger than that by MARGIN (twice at the sides),
    because the radius keeps him off the edge, a step can be up to 32 units,
    and he must still slide sideways in the corners;
  * that plane is TILTED, z = 2y - 265. Second report, same day: "scrolling up
    and down vertically is super super slow". The camera sees the real floor
    (z 25) nearly edge-on, so a step up or down moved the view 0.04 units
    against 0.63 for a step sideways, and the whole floor only gave y 39..72.
    The view follows his height too, so climbing the slope moves it. The walk
    step shortens his stride on a slope (1 / sqrt(1 + SLOPE^2)); with SLOPE 2
    up and down come out at 0.83..0.94 of the sideways speed. The room's picture is painted over the whole range (y -192..192);
  * his radius becomes RADIUS, so he slides along an edge pushed at an angle;
  * the four MAPJUMPs in onna_4 that open the keyhole name the new triangles.
    Same view at the start (within half a unit) and same direction; one of
    the two places is moved along the slope for that.
The old 52 triangles keep their numbers and links: the people in the room are
placed on them and one of them jumps and walks across them.

SAFETY: all or nothing. onna_5's walkmesh must be the known one and the script
bytes must occur exactly as often as expected, or both fields are left alone.
Idempotent. SEVENTH_NX_NO_KEYHOLEFLOOR=1 disables.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import hashlib
import os
import struct

OFF_ENV = 'SEVENTH_NX_NO_KEYHOLEFLOOR'
ROOM, DOOR = 'onna_5', 'onna_4'
ROOM_ID = 219
SCRIPT, MESH = 0, 4                             # section indices
NTRI = 52
MESH_SHA = '0d99a99c15d87fc99ee5914e3aaf802719e2d52628edd6ad97a536233ea7c752'
SLOPE, TILT = 2, -265                           # z = SLOPE * y + TILT
RADIUS = 30
MARGIN = 60                                     # twice that at the sides
# far left, near left, near right, far right (MARGIN included)
QUAD = ((-541, 298), (-447, 66), (446, 66), (539, 298))
# solid off; SLIDR 0 -> RADIUS; UC 0 (only Cloud's script has this run)
RADIUS_OLD = bytes.fromhex('c701c600003300')
RADIUS_NEW = bytes.fromhex('c701c600%02x3300' % RADIUS)
# (old x, y, triangle), new (x, y), direction, how many MAPJUMPs
ENTRIES = (((-289, 217, 15), (-268, 147), 28, 2),
           ((210, 145, 38), (210, 145), 25, 2))


def disabled():
    return os.environ.get(OFF_ENV, '').strip().lower() in ('1', 'true', 'yes',
                                                            'on')


def pad():
    """[(triangle, links)] for the two new triangles, wound as the old ones."""
    a, b, c, d = QUAD
    return [((a, c, b), (NTRI + 1, -1, -1)), ((a, d, c), (-1, -1, NTRI))]


def triangle_at(x, y):
    """The new triangle holding (x, y); ValueError if neither does."""
    for i, (t, _links) in enumerate(pad()):
        s = [(t[(k + 1) % 3][0] - t[k][0]) * (y - t[k][1])
             - (t[(k + 1) % 3][1] - t[k][1]) * (x - t[k][0])
             for k in range(3)]
        if all(v <= 0 for v in s):
            return NTRI + i
    raise ValueError('(%d, %d) is off the new floor' % (x, y))


def fix_mesh(mesh):
    """(section 5, changed)."""
    new = pad()
    tris = b''.join(struct.pack('<4h', x, y, *(SLOPE * y + TILT,) * 2) for t, _l in new
                    for x, y in t)
    links = b''.join(struct.pack('<3h', *ln) for _t, ln in new)
    if struct.unpack_from('<I', mesh)[0] == NTRI + len(new):
        cut = 4 + 24 * NTRI
        old = (struct.pack('<I', NTRI) + mesh[4:cut]
               + mesh[cut + len(tris):-len(links)])
        if (mesh[cut:cut + len(tris)] == tris and mesh.endswith(links)
                and hashlib.sha256(old).hexdigest() == MESH_SHA):
            return mesh, False
    if hashlib.sha256(mesh).hexdigest() != MESH_SHA:
        raise ValueError('the walkmesh is not the known one')
    cut = 4 + 24 * NTRI
    return (struct.pack('<I', NTRI + len(new)) + mesh[4:cut] + tris
            + mesh[cut:] + links), True


def _swap(sec, old, new, count, what):
    if sec.count(new) == count and sec.count(old) == 0:
        return sec, False
    if sec.count(old) != count or sec.count(new) != 0:
        raise ValueError('%s: expected %d, found %d'
                         % (what, count, sec.count(old)))
    return sec.replace(old, new), True


def fix_radius(sec):
    return _swap(sec, RADIUS_OLD, RADIUS_NEW, 1, 'Cloud\'s radius')


def fix_entries(sec):
    changed = False
    for was, (x, y), way, count in ENTRIES:
        old, new = (b'\x60' + struct.pack('<HhhHB', ROOM_ID, *at, way)
                    for at in (was, (x, y, triangle_at(x, y))))
        sec, did = _swap(sec, old, new, count, 'jumps to (%d, %d)' % was[:2])
        changed |= did
    return sec, changed


def _load(archive, payloads, name, lgp):
    p = payloads.get(name)
    raw = (lgp.lzs_decompress(p[4:]) if p
           else archive.decompressed(archive.index[name]))
    parts = list(lgp.split_sections(raw))
    last = struct.unpack('<9I', raw[6:lgp.FIELD_HEADER_LEN])[-1]
    return parts, raw[last + 4 + len(parts[8]):]


def apply_to_flevel(archive, payloads, encode=None, log=lambda *_: None):
    import lgp
    st = {'names': [], 'refused': []}
    if disabled() or any(n not in archive.index for n in (ROOM, DOOR)):
        return st
    encode = encode or archive.encode_field
    try:
        room, room_tail = _load(archive, payloads, ROOM, lgp)
        door, door_tail = _load(archive, payloads, DOOR, lgp)
        room[MESH], a = fix_mesh(room[MESH])
        room[SCRIPT], b = fix_radius(room[SCRIPT])
        door[SCRIPT], c = fix_entries(door[SCRIPT])
        new = {}
        if a or b:
            new[ROOM] = encode(lgp.join_sections(room) + room_tail)
        if c:
            new[DOOR] = encode(lgp.join_sections(door) + door_tail)
    except Exception as exc:                                   # noqa: BLE001
        st['refused'].append((ROOM, str(exc)[:120]))
        return st
    payloads.update(new)
    st['names'] = sorted(new)
    return st


def summarise(st):
    out = []
    if st.get('names'):
        out.append('  KEYHOLE FLOOR (BUILD 926): onna_5, the Honey Bee Inn '
                   'keyhole -- the view no longer catches on the room\'s '
                   'unseen furniture and moves up and down as fast as '
                   'sideways (the camera\'s invisible walker gets an open, '
                   'sloping floor of his own). %s=1 disables.' % OFF_ENV)
    for name, why in st.get('refused', ()):
        out.append('  ! keyhole floor %s: %s' % (name, why))
    return '\n'.join(out)
