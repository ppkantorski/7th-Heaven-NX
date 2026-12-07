#!/usr/bin/env python3
"""ff7nx_shakeedge.py -- art past the left/right edge of the 16:9 view, for
fields whose script shakes the screen sideways.

BUILD 924. itown2 (Mideel, the earthquake before Ultima Weapon), hardware
2026-12-06: while the screen shakes, a black sliver opens on the right edge
(sometimes the left), 1..7 px at 720p.

MEASURED:
  * Cosmos widens the field to exactly the 16:9 view: its layer-1 art covers
    x -213.33..+213.33 and the rest of the outermost tile column (x -224 and
    x 208) is Cosmos's own opaque black (NEAR_BLACK 0x0841 once converted).
  * SHAKE moves the background and the models together by the shake offset
    (x86 0x644463: [0xCC0E15] is added to the background origin), so with the
    camera at x 0 a shake of +-1..3 units shows that black at the screen edge.
    Captures: the picture moves 3/6 px and the sliver is 2/4 px wide.

FIX: in a field with a horizontal SHAKE, each layer-1/2 cell of the outermost
tile columns whose texels past the 16:9 edge are Cosmos's black is given a
MIRROR of the art just inside the edge there instead. Only those texels change,
on cells sampled by nothing but such edge tiles (same side), never an animated
or blended tile. The 16:9 view at rest is byte-identical; the art only shows
while the shake pushes the view past the edge.

SEVENTH_NX_NO_SHAKE_EDGE=1 disables.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import os
import struct

OFF_ENV = 'SEVENTH_NX_NO_SHAKE_EDGE'
VERSION = 924
OP_SHAKE = 0x5E
HALF_W = 1280.0 / 6.0          # 213.33 units: half the 16:9 field view
TILE = 16
NEAR_BLACK = 0x0841
FILL_MIN = 0.9                 # share of a column that must be Cosmos black
DARK = 12                      # depth-1 "black": every channel <= this
T_DSTX, T_DSTY, T_PAL, T_TEX, T_TEX2 = 2, 4, 22, 32, 34
T_PARAM, T_BLEND = 26, 28
T_SX, T_SY = 10, 12
T_U, T_V = 42, 46
UV_SCALE = 10_000_000


def disabled():
    return os.environ.get(OFF_ENV, '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def shake_x(script):
    """True when any SHAKE in the field moves the screen horizontally."""
    import echo_s_flevel as ES
    for a, b in ES._routine_blocks(script):
        stream, _ = ES._decode_block(script, a, b)
        for off, op, size in stream:
            if op == OP_SHAKE and size >= 8 and script[off + 3] & 1:
                return True
    return False


def _side(x):
    """'r' / 'l' for a tile whose 16 units straddle the 16:9 edge."""
    if x < HALF_W < x + TILE:
        return 'r'
    if x < -HALF_W < x + TILE:
        return 'l'
    return None


def _mirror(block, filler, side, bcol):
    """Mirror the art over the filler past column `bcol` (the first column at
    or beyond the edge). Returns (new block, texels changed) or None."""
    import numpy as np
    s = block.shape[1]
    out = block.copy()
    if side == 'r':
        cols = range(bcol, s)
        last = bcol - 1                          # last art column
        src = lambda j: max(0, 2 * last + 1 - j)
        far = range(min(bcol + 1, s), s)
    else:
        cols = range(0, bcol)
        first = bcol                             # first art column
        src = lambda j: min(s - 1, 2 * first - 1 - j)
        far = range(0, max(bcol - 1, 0))
    if not len(far):
        return None
    if float(filler[:, list(far)].mean()) < FILL_MIN:
        return None                              # not Cosmos's black: real art
    n = 0
    for j in cols:
        sj = src(j)
        if sj in cols:
            return None                          # the edge is too far in
        m = filler[:, j] | (j == bcol if side == 'r' else j == bcol - 1)
        if not isinstance(m, np.ndarray):
            m = np.full(block.shape[0], bool(m))
        out[m, j] = block[m, sj]
        n += int(m.sum())
    return out, n


def plan(parts):
    """(new section 9, stats) or (None, reason)."""
    import numpy as np
    import diag_common as DC
    import field_bg_native as FN
    import ff7nx_marginblack as MB
    import ff7nx_parallaxfill as PF
    # ONLY A CAMERA THAT CANNOT MOVE SIDEWAYS. With a camera range at most 320
    # wide and centred on 0 the stock clamp pins x at 0, so the 16:9 view is
    # exactly x -213.33..213.33 at rest and the padding below is never seen
    # unless a shake pushes the view past it. A field whose camera travels
    # can show those columns at rest -- and there a tile straddling 213.33
    # is ordinary interior art, not Cosmos's edge. Left alone.
    hdr = PF.trigger_header(parts[7])
    left, right = hdr['cam_left'], hdr['cam_right']
    if right - left > 320 or left + right != 0:
        return None, 'the camera can travel sideways (range %d..%d)' % (
            left, right)
    sec9 = parts[8]
    pages_l, t0, t1, px = DC.parse_pages(sec9)
    pm = {p.slot: p for p in pages_l if p is not None}
    surv = DC.survey(sec9)
    cols, _hdr, npg, cpp = MB.palette_colours(parts[3])
    pals = cols.reshape(npg, cpp)
    users = {}
    for layer, offs in DC.walk_layers(sec9, surv['back_start'],
                                      surv['tex_start']):
        for o in offs:
            slot, fx = sec9[o + T_TEX], sec9[o + T_TEX2]
            u, v = struct.unpack_from('<II', sec9, o + T_U)
            x = struct.unpack_from('<h', sec9, o + T_DSTX)[0]
            # A tile can reach a page through its slot AND its fx page, and a
            # renderer may sample either: count it as a user of both, so a
            # cell is only ever changed when EVERY tile that can see it is an
            # edge tile.
            # The ENGINE samples through the u/v words (+42/+46); the legacy
            # bytes at +10/+12 can be stale on repointed records (see
            # ff7nx_blackcell, FINDINGS-193 4.1), so they decide nothing here.
            for pg, own in ((slot, fx == 0 or fx not in pm), (fx, True)):
                p = pm.get(pg)
                if p is None or (pg == fx and not fx):
                    continue
                grid = 8 if p.size_flag else 16
                rec = (layer, x, sec9[o + T_PAL], sec9[o + T_PARAM],
                       sec9[o + T_BLEND], bool(p.size_flag), own)
                cx = int(round(u / UV_SCALE * grid))
                cy = int(round(v / UV_SCALE * grid))
                users.setdefault((pg, cx, cy), []).append(rec)
    arrays = {}
    st = {'cells': 0, 'texels': 0, 'skipped': 0}
    for (eff, cx, cy), us in sorted(users.items()):
        sides = {_side(u[1]) for u in us}
        if len(sides) != 1 or None in sides:
            continue
        side = sides.pop()
        if any(u[0] not in (1, 2) or u[3] or u[4] or u[5] or not u[6]
               for u in us) or len({u[1] for u in us}) != 1:
            st['skipped'] += 1
            continue
        p = pm[eff]
        if p.depth == 1:
            step, arr_px = TILE, 256
            if eff not in arrays:
                arrays[eff] = np.frombuffer(p.data, np.uint8).reshape(
                    256, 256).copy()
        else:
            step, arr_px = p.px // 16, p.px
            if eff not in arrays:
                arrays[eff] = np.frombuffer(p.data, '<u2').reshape(
                    p.px, p.px).copy()
        arr = arrays[eff]
        blk = arr[cy * step:(cy + 1) * step, cx * step:(cx + 1) * step]
        if blk.shape != (step, step):
            continue
        x = us[0][1]
        edge = (HALF_W - x) if side == 'r' else (-HALF_W - x)
        bcol = int(round(edge / TILE * step))
        if not 1 <= bcol < step:
            continue
        if p.depth == 1:
            pal = {u[2] for u in us}
            if len(pal) != 1 or min(pal) >= npg:
                st['skipped'] += 1
                continue
            pc = pals[pal.pop()].astype(np.uint32)
            rgbmax = np.maximum(np.maximum((pc & 31) << 3,
                                           ((pc >> 5) & 31) << 3),
                                ((pc >> 10) & 31) << 3)
            dark = (rgbmax <= DARK)
            filler = dark[blk]
        else:
            filler = (blk == NEAR_BLACK)
        got = _mirror(blk, filler, side, bcol)
        if got is None:
            continue
        new, n = got
        arr[cy * step:(cy + 1) * step, cx * step:(cx + 1) * step] = new
        st['cells'] += 1
        st['texels'] += n
    if not st['cells']:
        return None, 'no edge cell holds Cosmos black past the 16:9 edge'
    plist, ts, te = FN.parse_texture_block(bytes(sec9), px)
    for slot, a in arrays.items():
        old = plist[slot]
        data = (a.astype(np.uint8).tobytes() if old.depth == 1
                else a.astype('<u2').tobytes())
        if data == old.data:
            continue
        plist[slot] = FN.Page(slot, old.size_flag, old.depth, data, old.px)
    return FN.replace_texture_block(bytes(sec9), plist, ts, te), st


def apply_to_flevel(archive, payloads, encode=None, log=lambda *_: None):
    import lgp
    total = {'names': [], 'cells': 0, 'refused': []}
    if disabled():
        return total
    encode = encode or archive.encode_field
    for name in archive.names():
        entry = archive.index.get(name)
        try:
            if entry is None or not archive.is_field(entry):
                continue
            p = payloads.get(name)
            raw = (lgp.lzs_decompress(p[4:]) if p
                   else archive.decompressed(entry))
            parts = list(lgp.split_sections(raw))
            if not shake_x(parts[0]):
                continue
            new9, st = plan(parts)
        except Exception as exc:                               # noqa: BLE001
            total['refused'].append((name, str(exc)[:80]))
            continue
        if new9 is None:
            continue
        parts[8] = new9
        payloads[name] = encode(lgp.join_sections(parts))
        total['names'].append(name)
        total['cells'] += st['cells']
    return total


def summarise(st):
    if not st.get('names'):
        return ''
    return ('  SHAKE EDGE (BUILD 924): %d cell(s) in %d field(s) mirror their '
            'art past the 16:9 edge, so a sideways SHAKE never shows Cosmos\'s '
            'black there (%s). %s=1 disables.'
            % (st['cells'], len(st['names']), ', '.join(st['names'][:10])
               + (' ...' if len(st['names']) > 10 else ''), OFF_ENV))
