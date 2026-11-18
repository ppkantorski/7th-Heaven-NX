#!/usr/bin/env python3
"""ff7nx_lightshd.py -- an animated additive light, already on truecolor FX
pages, re-shaped from the HD art beneath it. BUILD 917.

sininb35 (Shinra mansion basement, the library; report 11-17): "the lights
do not look like they are true color". They are on truecolor pages:
ff7nx_fxpages converts FX pages 15..19 from Cosmos's sininb35_15_00 ..
_19_00. The light itself is 1,088 additive layer-2 records, two tile
animations that the script steps with BGON/BGOFF: param 3 (8 frames, the
lights coming up) and then param 4 (5 frames, the flicker it loops on).
Every cell is read by exactly one record. sininb31 and sininb33 are the
same room (the flashback visits); their lamps pulse through ADPAL, which
ff7nx_palauto turns into truecolor levels on new params (BUILD 917: its
signed lattice now takes the wrapping INC/DEC they step with), and the
levels Cosmos ships for them have the same 1997 outlines.

Cosmos painted the room HD, but its FX sheets are the 1997 frames
upscaled. So each frame's glow keeps the 1997 outlines on the 16-texel
grid: the green rods are stair-stepped blocks beside the HD rods they
light, and the chandelier and table bulbs have flat, stepped edges. With
the scaler smoothing the steps, the result looks like upscaled 1x art.

WHAT THIS DOES (FIELDS only), per animation frame s:
  * B   = the HD base under the light (every non-FX record, composited
          as the port draws it);
  * A_s = what frame s adds today (Cosmos's sheet, the records of s);
  * gain = blur(A_s) / (blur(B) + EPS), capped at GAIN_MAX: how much
          each place is brightened, which is smooth;
  * H_s = gain * B, plus what that cannot carry where B is dark (the soft
          spill on the floor, smoothed): blur(A_s) - blur(gain * B), if > 0.
  * only on the lamps: weight w ramps with the HD base's brightness
          (blurred 2 texels, 70..130), and H_s = w * that + (1 - w) * A_s,
          so the soft mist over the floor stays Cosmos's own.
So the light takes the HD outline and colour of the lamp it brightens,
at the same strength and in the same frame. H_s is split back over the
records of s by each record's share of today's light at that pixel, then
written into that record's own cell. Records, pages, UVs, params, states
and the script are unchanged, so no frame is dropped and the cost is
nothing: the pages were already truecolor.

Static FX records (param 0) are left as they are, part of the base.
Refused on any doubt: an animated FX record that is not additive, not on a
truecolor page of the field's size, is not 16x16, or shares its cell; a non-FX record with a param; a light over 1024 texels. SEVENTH_NX_NO_LIGHTS_HD=1 disables.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import collections
import os
import struct

import numpy as np

OFF_ENV = 'SEVENTH_NX_NO_LIGHTS_HD'
FIELDS = frozenset({'sininb31', 'sininb33', 'sininb35'})
UV = 10_000_000
SIGMA = 4.0 / 3.0          # blur, in 1997 texels (4 px at 768)
EPS = 12.0                 # keeps the gain finite on black
GAIN_MAX = 3.0
# Only where the HD base is a light source itself (a bulb, a rod): its
# brightest channel, blurred 2 texels, ramped LAMP_LO..LAMP_HI. Elsewhere
# (the mist over the floor) Cosmos's own light is kept -- the gain there
# would print the floor's texture into the mist.
LAMP_SIGMA = 2.0
LAMP_LO, LAMP_HI = 70.0, 130.0
MARGIN = 24                # 1997 texels of context round the light
CANVAS_MAX = 1024          # texels


def disabled():
    return os.environ.get(OFF_ENV, '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _blur(a, s):
    from scipy import ndimage as ND
    if a.ndim == 3:
        return np.stack([ND.gaussian_filter(a[..., c], s, mode='nearest')
                         for c in range(a.shape[-1])], -1)
    return ND.gaussian_filter(a, s, mode='nearest')


def reshape(B, A, K):
    """H for one frame: B the HD base, A what the frame adds today."""
    s = SIGMA * K
    gA, gB = _blur(A, s), _blur(B, s)
    gain = np.clip(gA.mean(-1, keepdims=True)
                   / (gB.mean(-1, keepdims=True) + EPS), 0.0, GAIN_MAX)
    core = gain * B
    rest = np.clip(gA - _blur(core, s), 0.0, None)
    w = np.clip((_blur(B.max(-1), LAMP_SIGMA * K) - LAMP_LO)
                / (LAMP_HI - LAMP_LO), 0.0, 1.0)[..., None]
    return w * (core + rest) + (1.0 - w) * A


def _records(sec9, F, pm, px):
    fx, frames = [], collections.defaultdict(list)
    cells = collections.Counter()
    for layer, o in F.tiles:
        par, st = sec9[o + 26], sec9[o + 27]
        if not sec9[o + 28]:
            if par:
                raise ValueError('a non-FX record has param %d' % par)
            continue
        if layer != 2 or sec9[o + 30] != 1:
            raise ValueError('FX record is not additive layer 2')
        p = pm.get(sec9[o + 34])
        if (p is None or p.depth != 2 or p.px != px or p.size_flag) \
                and par:
            raise ValueError('FX record not on a %d px truecolor page' % px)
        u, v = struct.unpack_from('<II', sec9, o + 42)
        cells[(sec9[o + 34], u, v)] += 1
        if not par:
            continue        # a static light: part of the base, kept
        if st & (st - 1) or not st:
            raise ValueError('FX record param %d state %02x' % (par, st))
        if struct.unpack_from('<HH', sec9, o + 18) not in ((16, 16), (0, 0)):
            raise ValueError('FX record is not 16x16')
        fx.append(o)
        frames[(par, st)].append(o)
    if not fx:
        raise ValueError('no FX records')
    if max(cells.values()) > 1:
        raise ValueError('an FX cell is read by more than one record')
    return fx, frames


def plan_field(name, parts):
    """(new section 9, info) -- raises on any doubt."""
    import diag_common as DC
    import ff7nx_framesim as FS
    sec9 = bytes(parts[8])
    pl, ts, te, px = DC.parse_pages(sec9)
    if px % 256:
        raise ValueError('pages are %d px' % px)
    K = px // 256
    pm = {p.slot: p for p in pl if p is not None}
    F = FS.Field(list(parts))
    fx, frames = _records(sec9, F, pm, px)
    xy = [struct.unpack_from('<hh', sec9, o + 2) for o in fx]
    x0, y0 = min(x for x, _ in xy), min(y for _, y in xy)
    x1, y1 = max(x for x, _ in xy) + 16, max(y for _, y in xy) + 16
    # a canvas round the light, MARGIN texels of context on every side:
    # framesim draws (x - cam.x + 213.5, y - cam.y + 120) on PIC_W x PIC_H
    cw, ch = x1 - x0 + 2 * MARGIN, y1 - y0 + 2 * MARGIN
    if cw > CANVAS_MAX or ch > CANVAS_MAX:
        raise ValueError('light spans %dx%d texels' % (cw, ch))
    cam = (x0 - MARGIN + 214, y0 - MARGIN + 120)
    saved = FS.PIC_W, FS.PIC_H
    FS.PIC_W, FS.PIC_H = cw, ch
    try:
        return _plan(sec9, pl, ts, te, px, K, pm, F, fx, frames, cam)
    finally:
        FS.PIC_W, FS.PIC_H = saved


def _plan(sec9, pl, ts, te, px, K, pm, F, fx, frames, cam):
    import field_bg_native as FN
    import field_bg_repack as FR
    B = F.render(cam=cam, K=K, states={}, mark=False).astype(np.float32)
    Hc, Wc = B.shape[:2]

    def screen(o):
        x, y = struct.unpack_from('<hh', sec9, o + 2)
        return (int(round((x - cam[0] + 213.5) * K)),
                int(round((y - cam[1] + 120) * K)))

    n = 16 * K
    arrs = {s: np.frombuffer(pm[s].data, '<u2').reshape(px, px).copy()
            for s in {sec9[o + 34] for o in fx}}
    info = {'records': len(fx), 'frames': len(frames), 'energy': []}
    for key in sorted(frames):
        recs = frames[key]
        par, st = key
        A = np.clip(F.render(cam=cam, K=K, states={par: st}, mark=False)
                    .astype(np.float32) - B, 0.0, None)
        H = reshape(B, A, K)
        H *= float(A.sum()) / max(float(H.sum()), 1.0)   # same total light
        # each record's share of today's light at each pixel
        own, tot = {}, np.zeros((Hc, Wc), np.float32)
        for o in recs:
            X, Y = screen(o)
            if X < 0 or Y < 0 or X + n > Wc or Y + n > Hc:
                raise ValueError('record outside the canvas')
            rgb, keyk = F._block(o, 2, 16)
            idx = np.arange(n) * rgb.shape[0] // n
            w = np.where(keyk[idx][:, idx], 0.0,
                         rgb[idx][:, idx].mean(-1)) + 1.0
            own[o] = (X, Y, w)
            tot[Y:Y + n, X:X + n] += w
        new_e = 0.0
        for o in recs:
            X, Y, w = own[o]
            blk = H[Y:Y + n, X:X + n] * (w / tot[Y:Y + n, X:X + n])[..., None]
            rgba = np.empty((n, n, 4), np.uint8)
            rgba[..., :3] = np.clip(np.rint(blk), 0, 255).astype(np.uint8)
            rgba[..., 3] = 255
            enc = np.frombuffer(FR.rgba_to_565_buf(
                rgba.tobytes(), n * n, width=n, black_ok=True), '<u2')
            u, v = struct.unpack_from('<II', sec9, o + 42)
            cx, cy = int(round(u / UV * 16)), int(round(v / UV * 16))
            arrs[sec9[o + 34]][cy * n:(cy + 1) * n,
                               cx * n:(cx + 1) * n] = enc.reshape(n, n)
            new_e += float(blk.sum())
        info['energy'].append((key, float(A.sum()), new_e))
    for s, a in arrs.items():
        p = pm[s]
        pl[s] = FN.Page(s, p.size_flag, 2, a.astype('<u2').tobytes(), px)
    out = FN.replace_texture_block(sec9, pl, ts, te)
    return out, info


def apply_to_flevel(archive, payloads, encode=None, log=lambda *_: None):
    import lgp
    st = {'names': [], 'refused': []}
    if disabled():
        return st
    encode = encode or archive.encode_field
    for name in sorted(FIELDS):
        entry = archive.index.get(name)
        if entry is None or not archive.is_field(entry):
            continue
        try:
            p = payloads.get(name)
            raw = (lgp.lzs_decompress(p[4:]) if p
                   else archive.decompressed(entry))
            parts = list(lgp.split_sections(raw))
            parts[8], info = plan_field(name, parts)
        except Exception as exc:                               # noqa: BLE001
            st['refused'].append((name, str(exc)[:100]))
            continue
        payloads[name] = encode(lgp.join_sections(parts))
        ratio = [n / a for _k, a, n in info['energy'] if a > 0]
        st['names'].append('%s: %d records, %d frames, light x%.2f-%.2f'
                           % (name, info['records'], info['frames'],
                              min(ratio), max(ratio)))
    return st


def summarise(st):
    out = []
    if st.get('names'):
        out.append('  LIGHTS HD (BUILD 917): animated FX light re-shaped '
                   'from the HD art under it, every frame kept (%s). '
                   '%s=1 disables.' % ('; '.join(st['names']), OFF_ENV))
    for name, why in st.get('refused', ()):
        out.append('  ! lights hd %s: %s' % (name, why))
    return '\n'.join(out)
