"""ff7nx_fade60.py -- scripted screen fades (FADE, NFADE) at their 30 fps
pace in a 60 FPS field. BUILD 921.

THE PROBLEM. FADE and NFADE store a per-frame step (field_global_object
+0x50, fade_speed) that the fade update adds once per field frame. The port's
60 FPS field runs that update twice as often and nothing divides the step, so
every scripted fade in the game took half its 1997 time. Usually that only
looks snappier; in zz4 the white-out after Lucrecia's "Stay back!" ended
before the line and the scene closed her window on it (measured on a
hardware recording: 32 frames at 60 Hz = 0.55 s, against 1.07 s at 30).

WHAT FFNx DOES at 60 (field.cpp, opcode.cpp):
  * FADE:  opcode_script_FADE runs the stock handler, then
           if (fade_speed >= 2) fade_speed /= 2;
  * NFADE: replace_call_function(execute_opcode_table[NFADE] + 0x89,
           ff7_opcode_divide_get_bank_value) -- the speed operand,
           if (abs(v) >= 2) v /= 2.
Both truncate, and both leave a speed of 1 (or 0) as it is.

WHY THE SCRIPT IS ENOUGH (x86, read from ff7_en):
  * FADE 0x61DDB4: +0x50 is set from the opcode's byte +6 as a literal
    (movzx ax, byte [script + 6]) -- never from a bank.
  * NFADE 0x61E099: +0x50 = get_bank_value(4, 7), the u16 at +7 through
    bank nibble B2 & 0x0F. In the whole archive that nibble is 0 (a
    literal) for every NFADE (333 of 333).
So halving the operand in the script at build time is exactly FFNx's divide,
the way ff7nx_bgscr60 does it for BGSCR. An NFADE whose speed comes from a
variable is left alone (none exist today).

WHAT CHANGES: the speed operand of every FADE (byte +6) and NFADE (u16 +7)
in section 1, when it is 2 or more: v -> v / 2, truncated. Same opcodes,
same lengths; the script must decode to the same op stream afterwards.
Only in a 60 FPS field build (the caller checks); at stock 30 the scripts
are right as they are.

SEVENTH_NX_NO_FADE60=1 disables.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import collections
import os
import struct

OFF_ENV = 'SEVENTH_NX_NO_FADE60'
OP_FADE = 0x6B
OP_NFADE = 0x25
SIZE = 9                       # both opcodes are 9 bytes


def disabled():
    return os.environ.get(OFF_ENV, '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _half(v):
    return int(v / 2)                          # C: truncate toward zero


def _ops(sec):
    """[(offset, opcode)] of every FADE/NFADE the routines decode to."""
    import echo_s_flevel as ES
    out = []
    for a, b in ES._routine_blocks(sec):
        stream, _ = ES._decode_block(sec, a, b)
        for off, op, size in stream:
            if op in (OP_FADE, OP_NFADE) and size == SIZE:
                out.append((off, op))
    return out


def _stream_shape(sec):
    import echo_s_flevel as ES
    return [tuple((o, op) for o, op, _s in ES._decode_block(sec, a, b)[0])
            for a, b in ES._routine_blocks(sec)]


def plan_field(sec):
    """(new section 1, Counter{(op name, old, new): n}). Raises when there
    is nothing to change or the script is not what the scan saw."""
    ops = _ops(bytes(sec))
    if not ops:
        raise ValueError('no FADE')
    out = bytearray(sec)
    edits = collections.Counter()
    for off, op in sorted(set(ops)):
        if op == OP_FADE:
            v = out[off + 6]
            if v < 2:
                continue
            out[off + 6] = _half(v)
            edits[('FADE', v, _half(v))] += 1
        else:
            if out[off + 2] & 0x0F:            # speed from a variable
                continue
            v = struct.unpack_from('<h', out, off + 7)[0]
            if abs(v) < 2:
                continue
            struct.pack_into('<h', out, off + 7, _half(v))
            edits[('NFADE', v, _half(v))] += 1
    if not edits:
        raise ValueError('no fade speed to scale')
    if _stream_shape(bytes(out)) != _stream_shape(bytes(sec)):
        raise ValueError('script no longer decodes the same')
    return bytes(out), edits


def apply_to_flevel(archive, payloads, encode=None, log=lambda *_: None):
    import lgp
    st = {'fields': 0, 'edits': collections.Counter(), 'refused': []}
    if disabled():
        return st
    encode = encode or archive.encode_field
    for name in archive.names():
        entry = archive.index.get(name)
        if entry is None or not archive.is_field(entry):
            continue
        try:
            p = payloads.get(name)
            raw = (lgp.lzs_decompress(p[4:]) if p
                   else archive.decompressed(entry))
            parts = list(lgp.split_sections(raw))
            last = struct.unpack('<9I', raw[6:lgp.FIELD_HEADER_LEN])[-1]
            trailer = raw[last + 4 + len(parts[8]):]
            parts[0], edits = plan_field(parts[0])
        except ValueError as exc:
            if 'no FADE' not in str(exc) and 'no fade speed' not in str(exc):
                st['refused'].append((name, str(exc)[:90]))
            continue
        except Exception as exc:                               # noqa: BLE001
            st['refused'].append((name, str(exc)[:90]))
            continue
        payloads[name] = encode(lgp.join_sections(parts) + trailer)
        st['fields'] += 1
        st['edits'].update(edits)
    return st


def summarise(st):
    out = []
    if st.get('fields'):
        fade = sum(n for (k, _a, _b), n in st['edits'].items() if k == 'FADE')
        nfade = sum(n for (k, _a, _b), n in st['edits'].items()
                    if k == 'NFADE')
        out.append('  FADE 60 (BUILD 921): scripted screen fades at their 30 '
                   'fps pace (FFNx divides the fade speed at 60): %d FADE and '
                   '%d NFADE speed(s) halved in %d field(s); speed 1 stays, as '
                   'in FFNx. %s=1 disables.'
                   % (fade, nfade, st['fields'], OFF_ENV))
    for name, why in st.get('refused', ()):
        out.append('  ! fade60 %s: %s' % (name, why))
    return '\n'.join(out)
