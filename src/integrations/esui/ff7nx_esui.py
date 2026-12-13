#!/usr/bin/env python3
"""ff7nx_esui.py -- [Tsunamods] Enhanced Stock UI on the Switch port, one
menu screen at a time. BUILD 621.

WHY THIS IS NOT "EMPLACE THE MOD"
The mod is 1,732 x86 .text patches plus 358 .data ones and FFNx DDS art.
The Switch runs a prebuilt ARM64 recompilation of the x86 code (exefs/main),
so a .text byte changes nothing, and FFNx external textures do not exist.
With the mod enabled, build.py hands it to this module (handles()): nothing
of it is emplaced file by file, and its options decide what is applied.

PER SCREEN (today: the main menu)
  * CODE: every changed x86 instruction of the screen's HEXT (00-Main, plus
    the option folders that patch the same code: Fullmenu = "Main Menu
    Width"; 03-Battle's two words in the shared number draw) was found in the
    port's ARM64 body of the same function, and the matching words are
    edited in place -- no caves, every word verified before it is written.
    Checked differentially (unicorn): stock vs ESUI x86 against port vs
    edited ARM64, every call argument, memory write and return value.
  * DATA: the screen's .data/.rdata patches into ff7_en (texture names
    _h -> _l, menu font scale 1.667 -> 2.0, strings).
  * ART: every menu sheet the active folders replace (fonts, windows, icons,
    cursor, avatars, colour gradients) is rebuilt as a native TEX from the
    folders' DDS, last folder winning as in 7th Heaven -- so Font Brightness,
    Cursor Style, Items/Materia icons, Border Thickness, Avatar Set, EXP bars
    pick exactly the art they pick on PC. 2x by default (BUILD 623): every
    menu draw normalises its UVs with constants (glyphs 1/256 at 0x7B7CFC,
    avatars/cursor/bars likewise), never the sheet's own size, so a bigger
    sheet is sampled at the same place; each one is also marked with its
    logical scale for the u_offset bridge. SEVENTH_NX_ESUI_TEXSCALE=1, 3 or 4.
  * FONT WIDTHS: 00-Spacing's table, with the cave values the active option
    folders patch, into window.bin's width section -- where the game reads
    the table from, so no cave is needed.

CONTROLLER ICONS
ESUI's controller options are never used: the Switch button glyphs come from
the port's own data/png/buttons.png. Where ESUI's text set draws Xbox/PS
buttons over ordinary characters, those cells keep the game's characters.

THE ECHO-S CALENDAR
It rebuilds the same Time/Gil box 00-Main moves. On PC the pair is settled by
ESUI's `ECHOS/MAIN/05 - ESUI Theme.txt`; ff7nx_calendar carries that layout
as its ESUI profile (esui_theme()), and this pass leaves the box's words to
it whenever it is installed (calendar_owned).

NOT CARRIED (yet): every other screen (Item, Magic, Materia, Equip, Status,
Config, PHS, Shop, Save, battle, post-battle, field dialogs, world, title),
the kernel icon names, ESUI's colour file for the Time/Gil labels. uncovered()
lists any active HEXT that touches main-menu code and is not carried.

SWITCH
Mod enabled: on, every carried screen. SEVENTH_NX_ESUI=0 turns it off,
SEVENTH_NX_ESUI=main picks screens. Without the mod, SEVENTH_NX_ESUI=main
applies the code and data only (development).

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

ENV = 'SEVENTH_NX_ESUI'
SCALE_ENV = 'SEVENTH_NX_ESUI_TEXSCALE'
SCREENS = ('main', 'load', 'shop', 'battle', 'menus')
MOD_ID = '2b49d831-6556-41df-9ddb-d1a6e937f548'

# Set by build_plan when the [Tsunamods] Enhanced Stock UI mod is enabled:
# {'mod': Mod, 'folders': [active folders, last write wins], 'options': {...}}
CURRENT = None


def handles(mod):
    """True for the Enhanced Stock UI mod: this module applies it, file by
    file emplacement does not (its HEXT is x86 code, its art is FFNx DDS)."""
    m = getattr(mod, 'manifest', None)
    if m is None:
        return False
    if str(getattr(m, 'mod_id', '')).lower() == MOD_ID:
        return True
    return 'enhanced stock ui' in (getattr(m, 'name', '') or '').lower()


# Options this build never applies -- shown in the GUI but not editable.
LOCKED_OPTIONS = {
    'controller': 'Switch: its own button icons',
    'controllerorder': 'Switch: its own button icons',
    'controllerxinput': 'Switch: its own button icons',
    'pos': 'Switch: its own world-map patch',
    # BUILD 878: ESUI's field-text folders (forcenoaddon\\*, flevel chunks for
    # vanilla / NT / SAC text with button codes) are not carried. Echo-S's own
    # field text has the icons whatever this says, drawn with the Switch glyphs.
    'forcenoaddon': 'Switch: field icons come with Echo-S',
}


# BUILD 849. PC-ONLY ADD-ONS BUILT ON ESUI'S mod.xml. They copy ESUI's options
# and folders, but what they exist for cannot run on the Switch, so the build
# leaves them out entirely and the GUI shows every option greyed out.
#
#   FF7 kor ADDON HD re.Echo-S ver.L (ID ...9d47, "User Interface"): the
#   Korean translation add-on (by ffsaga / D-rop / KISSJIN). Its game text --
#   0tran1.txt's menu strings in ff7_en, kernel.bin, kernel2.bin, scene.bin,
#   world mes and 703 Echo-S flevel fields -- is Hangul in a two-byte code
#   (lead bytes 0xC0-0xCC). FF7's own text engine draws one byte per glyph
#   from a 256-glyph font; the two-byte decoder is ali213.dll, a Windows DLL
#   that hext\zzz_cht_patch.txt loads with LoadLibraryA (x86 0x400FB0, hooked
#   from 0x676619). The DLL is not in the .iro (it comes with the base patch,
#   "ff7 cht 1.23", ID ...9d43, which this add-on must load BEFORE), and the
#   Switch runs ARM code with no DLLs: every Korean string would be drawn as
#   pairs of wrong Latin glyphs. Its other parts (an ESUI copy, Korean
#   minigame/disc art, subtitled movies) only make sense with that text.
PC_ONLY = {
    'a724de0b-f345-4af8-82a0-8ea2638f9d47': (
        'Switch: needs the PC Korean text engine (ali213.dll)',
        'This Korean translation add-on cannot work on the Switch: its text '
        'is drawn by ali213.dll, a Windows text engine the base patch "ff7 '
        'cht 1.23" installs, and the Switch cannot run it. Every Korean line '
        'would show as wrong letters. The build leaves this mod out, so the '
        'rest of the mod list builds exactly as without it.'),
}


def pc_only(mod):
    """(short, long) reason when `mod` is a PC-only add-on the build leaves
    out, else None."""
    m = getattr(mod, 'manifest', None)
    ident = str(getattr(m, 'mod_id', '') or '').strip().lower()
    return PC_ONLY.get(ident)


def locked_option(mod, option_id):
    """Why an option of `mod` cannot be changed on the Switch, or None."""
    why = pc_only(mod)
    if why:
        return why[0]
    if not handles(mod):
        return None
    if option_id in LOCKED_OPTIONS:
        return LOCKED_OPTIONS[option_id]
    vals = BATTLE_VERIFIED.get(option_id)
    if vals is not None and len(vals) == 1:
        return BATTLE_LOCK_REASON
    return None


# BUILD 877. THE BATTLE SCREEN IS PORTED FOR THESE VALUES ONLY.
# Every battle function is ported per ESUI variant of its code, and a variant
# with no verified port leaves the WHOLE battle screen's code stock -- while
# ESUI's art and data still apply, so stock code draws over ESUI's layout:
# misplaced and missing battle text (user reports, 11-02). An audit of every
# option one at a time found these the only values whose battle ports exist
# (ESUI's own defaults, icons = 0, among the broken ones). Until the rest are
# ported, the GUI offers only these, and the build applies them whatever an
# old settings.json says. A tuple of one is shown greyed out; the first value
# is what an unverified choice falls back to. Unlock a value by adding it
# once its ports pass tools/esui/port (genvar.py, 0 runs differ).
BATTLE_VERIFIED = {
    'battleview': (3, 1, 5),       # Optimized UI v2 (Recommended), v1, Minimal UI v2 (BUILD 878)
    'ba': (0, 2, 1),               # Battle Avatars: Show Names, Show Both, Show Mini Avatars (BUILD 878)
    'tbb': (1, 0),                 # Transparent Battle Boxes: on or off (BUILD 878)
    'nbb': (0,),                   # No Battle Boxes: off
    'bars': (2, 0, 1),             # UI Border Thickness: every choice (BUILD 878)
    'icons': (2, 1, 0),            # Expanded Icons: Set 2, Set 1, or Off (BUILD 878)
}
# BUILD 878: every combination of the values above (162) has a ported battle
# screen (tests/test_esui877.py checks them all). Icons Off: 6E1308's barrier
# rows, hand-fitted in tools/esui/port/fns.py (_icons_off_variant). Mini
# avatars: 6DD041's name-draw caves (_mini_avatars_variant). Still unported:
# nbb = 1 (some combinations) and battleview 2/4 (single column menus).
BATTLE_LOCK_REASON = 'Switch: the other choices are not ported to battle yet'


def allowed_values(mod, option_id):
    """The values of an ESUI option the Switch build supports, or None (all)."""
    if not handles(mod) or pc_only(mod):
        return None
    return BATTLE_VERIFIED.get(option_id)


def enforce_verified(settings, log=lambda *_: None):
    """`settings` with every battle option on a verified value (a copy)."""
    out = dict(settings)
    for k, vals in BATTLE_VERIFIED.items():
        try:
            cur = int(out.get(k, vals[0]))
        except (TypeError, ValueError):
            cur = None
        if cur not in vals:
            if k in out:
                log('Enhanced Stock UI: %s = %s is not ported to battle yet -- '
                    'built as %s' % (k, out.get(k), vals[0]))
            out[k] = vals[0]
    return out


# BUILD 752. ESUI releases newer than the one every port here was generated
# and verified on. ff7nx_esui_compat (generated by tools/esui/compat_gen.py)
# carries, per newer release, what it changed: its mod.xml folder list and
# the per-file HEXT edits. compat() pins such a release back to the verified
# layout, so every screen, every port and every fix keeps working and the
# menus look exactly as they did. A release with no profile is used as
# shipped (screens whose code no port matches stay stock, as before).
_COMPAT = {}
VERIFIED_RELEASE = '2.966'


def _release_hext_sha1(path):
    """{entry path lower: sha1} of every HEXT file in a release (BUILD 925)."""
    import hashlib
    import iro
    out = {}
    for e in iro.list_entries(path):
        n = e if isinstance(e, str) else e[0]
        ln = n.replace('\\', '/').lower()
        if '/hext/' in ln and ln.endswith(('.txt', '.hext')):
            raw = iro.read_one(path, n)
            out[ln] = hashlib.sha1(raw or b'').hexdigest()
    return out


def _content_match(mod, profiles):
    """BUILD 925. A pin profile for a release whose mod.xml matches no
    profile but whose HEXT files (every one, by content) and folder
    declarations are exactly those of a release that has one. ESUI 2.970
    changed mod.xml (a moved compatibility rule, FFNx's autosize value)
    and art, but not one HEXT byte or folder of 2.9691: the pin is the
    same. Anything less than an exact match pins nothing."""
    man = getattr(mod, 'manifest', None)
    if man is None or not getattr(man, 'folders', None):
        return None
    files = _release_hext_sha1(mod.path)
    declared = {f.replace('\\', '/').lower() for f, _c in man.folders}
    for key, prof in profiles.items():
        want = prof.get('hext_files')
        if not want or want != files:
            continue
        if any(f.replace('\\', '/').lower() not in declared
               for f in prof['folders']):
            continue
        out = dict(prof)
        out['matched_release'] = prof['release']
        out['release'] = (getattr(man, 'version', '') or '?').strip()
        return out
    return None


def compat(mod):
    """The pin profile for `mod`'s release, or None."""
    import hashlib
    import iro
    path = getattr(mod, 'path', None)
    if path is None:
        return None
    if path not in _COMPAT:
        prof = None
        try:
            import ff7nx_esui_compat as C
            raw = iro.read_one(path, 'mod.xml')
            if raw is not None:
                prof = C.PROFILES.get(hashlib.sha1(raw).hexdigest())
            # BUILD 925: the verified release itself is never pinned
            ver = (getattr(getattr(mod, 'manifest', None), 'version', '')
                   or '').strip()
            if prof is None and raw is not None and ver and ver != VERIFIED_RELEASE:
                prof = _content_match(mod, C.PROFILES)
        except Exception:                                       # noqa: BLE001
            prof = None
        _COMPAT[path] = prof
    return _COMPAT[path]


def _pin_manifest(mod, prof):
    """A copy of mod.manifest whose folder declarations are the verified
    release's: same entries, same order, the newer release's additions left
    out (their gates are theirs, unchanged)."""
    import copy
    man = mod.manifest
    pool = {}
    for f, c in man.folders:
        pool.setdefault(f.replace('\\', '/').lower(), []).append((f, c))
    folders = []
    for name in prof['folders']:
        hits = pool.get(name.replace('\\', '/').lower())
        if not hits:
            raise ValueError('ESUI %s: folder %s missing; no pin'
                             % (prof['release'], name))
        folders.append(hits.pop(0))
    pinned = copy.copy(man)
    pinned.folders = folders
    return pinned


def _folder_hext(folder, order='lower', exts=('.txt',), nested=True):
    """[(entry path lower, {va: byte})] of one folder's HEXT in the active
    mod, sorted as the caller always sorted them, with a pinned release's
    edits undone (and files it deleted put back)."""
    import hashlib
    import iro
    import exe_patch
    mod = CURRENT['mod']
    prof = compat(mod)
    pre = folder.replace('\\', '/').lower().rstrip('/') + '/hext/'
    names = [e if isinstance(e, str) else e[0] for e in iro.list_entries(mod.path)]
    files = []
    for n in names:
        ln = n.replace('\\', '/').lower()
        if not ln.startswith(pre) or not ln.endswith(exts):
            continue
        if not nested and '/' in ln[len(pre):]:
            continue
        if prof and ln in prof['added']:
            continue
        files.append((n, ln))
    if prof:
        for ln in prof['removed']:
            if ln.startswith(pre) and ln.endswith(exts) and (
                    nested or '/' not in ln[len(pre):]):
                files.append((None, ln))
    key = ((lambda t: t[1]) if order == 'lower'
           else (lambda t: (t[0] or t[1]).replace('\\', '/').rsplit('/', 1)[-1]))
    out = []
    for n, ln in sorted(files, key=key):
        if n is None:
            out.append((ln, dict(prof['removed'][ln])))
            continue
        raw = iro.read_one(mod.path, n)
        d = {}
        for va, b in exe_patch.parse_hext(raw.decode('utf-8', 'replace')):
            for k, x in enumerate(bytes(b)):
                d[va + k] = x
        fix = prof['hext'].get(ln) if prof else None
        if fix and fix['new_sha1'] == hashlib.sha1(raw).hexdigest():
            for va in fix['drop']:
                d.pop(va, None)
            d.update(fix['set'])
        out.append((ln, d))
    return out


def plan_for(mod, settings, read=None, log=lambda *_: None):
    import iro
    prof = compat(mod)
    if prof is not None and getattr(mod, 'manifest', None) is not None:
        mod.manifest = _pin_manifest(mod, prof)
        log('Enhanced Stock UI %s: pinned to the verified %s layout '
            '(BUILD 752) -- every ported screen and fix applies as before'
            % (prof['release'], prof['pinned_to']))
        if prof.get('matched_release'):
            log('  (BUILD 925: no profile for this mod.xml; its HEXT files and '
                'folders are exactly %s\'s, so %s\'s pin is used)'
                % (prof['matched_release'], prof['matched_release']))
    elif (getattr(getattr(mod, 'manifest', None), 'version', VERIFIED_RELEASE)
          or VERIFIED_RELEASE).strip() != VERIFIED_RELEASE:
        log('! Enhanced Stock UI %s: not a release the ports were verified on '
            '(%s) and no pin profile matches it -- any screen whose code it '
            'changed stays stock. Regenerate ff7nx_esui_compat.py with '
            'tools/esui/compat_gen.py.'
            % (mod.manifest.version, VERIFIED_RELEASE))
    # ffnx_aspect_ratio is 7th Heaven's copy of FFNx.toml's aspect_ratio, not
    # an ESUI option. The Switch draws the game 4:3 (pillarboxed): FFNx's 0.
    # Unset, every "(ffnx_aspect_ratio = 0 OR ... OR force43 = 1)" folder is
    # off with Force 4:3 off, and so is every widescreen one -- no battle view.
    settings = enforce_verified(settings, log)            # BUILD 877
    settings.setdefault('ffnx_aspect_ratio', 0)
    folders = iro.active_folders(mod.manifest, settings, read=read)
    return {'mod': mod, 'folders': [f.replace('\\', '/') for f in folders],
            'options': dict(settings)}


def _env_screens():
    raw = os.environ.get(ENV, None)
    if raw is None:
        return None
    raw = raw.strip().lower()
    if raw in ('0', 'off', 'no', 'false'):
        return ()
    if raw in ('', '1', 'on', 'yes', 'true', 'all'):
        return SCREENS
    want = tuple(s.strip() for s in raw.replace(';', ',').split(',') if s.strip())
    return tuple(s for s in SCREENS if s in want)


def screens():
    """Screens applied. With the mod enabled: every screen this module
    carries (SEVENTH_NX_ESUI narrows it, or =0 turns it off). Without the
    mod: only what SEVENTH_NX_ESUI names (layout code and data only)."""
    env = _env_screens()
    if CURRENT is not None:
        return SCREENS if env is None else env
    return env or ()


def enabled():
    return bool(screens())


def unknown_screens():
    raw = os.environ.get(ENV, '').strip().lower()
    if raw in ('', '0', 'off', 'no', 'false', '1', 'on', 'yes', 'true', 'all'):
        return ()
    return tuple(s.strip() for s in raw.replace(';', ',').split(',')
                 if s.strip() and s.strip() not in SCREENS)


def folders():
    return list(CURRENT['folders']) if CURRENT else []


def has_folder(name):
    if CURRENT is None:
        # SEVENTH_NX_ESUI without the mod: the default option set
        return name in ('EnhancedStock', 'ECHOS/MAIN', 'Fullmenu')
    low = name.lower()
    return any(f.lower() == low for f in CURRENT['folders'])


def esui_theme():
    """ESUI's own Echo-S Time/Gil layout (`ECHOS/MAIN/05 - ESUI Theme`)."""
    return 'main' in screens() and has_folder('ECHOS/MAIN')


def tex_scale():
    raw = os.environ.get(SCALE_ENV, '').strip()
    try:
        v = int(raw) if raw else 2
    except ValueError:
        v = 2
    # BUILD 760: 3 added -- the logical-scale mark and the runtime bridge take
    # any whole scale 1..16 (spells already ship 3x), and every menu draw
    # normalises its UVs with constants, so a 768 px sheet samples the same.
    return v if v in (1, 2, 3, 4) else 2


# BUILD 623d: the window-frame sheet stays at the game's size. Its edge
# lines (Bars/ThinBars, btl_win_c_l palette 0) are a grey core with a dark
# halo in ESUI's 4x art; at 2x the halo becomes opaque black rows above and
# below a 1-texel core, so on hardware the top edge reads as if the window
# fill covered it. At 1x the area average folds core and halo into a 2-texel
# grey line -- the look confirmed on hardware before 2x.
NATIVE_SIZE_SHEETS = ('btl_win_c_l.tex',)


# BUILD 623i: what actually dims the top edge. The window frame's pieces
# (x86 0x6E7D20: top edge uv 0..16 x 192..200 of btl_win_c_l, quads 8 units
# tall) carry ESUI's line as dark / 1-texel grey core / dark at 2x. A core of
# one 2x texel is half a unit -- 0.75 px at 720p -- so whether it shows
# depends on where the pixel grid falls: on hardware the sides hit it (121
# grey), the top straddled it (30). PC draws the 4x art at 1080p+, where the
# core is a pixel or more. Here the frame cells' grey core is grown by one
# texel (into the mid-grey row beside it) so it is a full unit wide and
# always lands on a pixel; the dark edges stay, as on PC.
# SEVENTH_NX_ESUI_FRAME_1X=1 builds the frame sheet at 1x instead (the
# single-shade look before 2x).
FRAME_REGION = (0, 188, 64, 256)        # x0, y0, x1, y1 in 1x texels


def sheet_scale(name):
    if name in NATIVE_SIZE_SHEETS and os.environ.get(
            'SEVENTH_NX_ESUI_FRAME_1X', '').strip().lower() in ('1', 'on', 'yes', 'true'):
        return 1
    return tex_scale()


def grow_frame_core(img, scale):
    """img: the 4x source RGBA. Returns it with the frame cells' grey core
    one output texel wider, at the output scale."""
    import numpy as np
    import ff7nx_ddstex as DT
    H, W = img.shape[:2]
    oh, ow = 256 * scale, 256 * scale
    r = DT._resample_area(np.ascontiguousarray(img), ow, oh).copy()
    x0, y0, x1, y1 = [v * scale for v in FRAME_REGION]
    reg = r[y0:y1, x0:x1]
    lum = reg[:, :, :3].astype(np.int32).mean(2)
    op = reg[:, :, 3] >= 128
    core = op & (lum >= 120)
    mid = op & (lum >= 40) & (lum < 120)
    grow = np.zeros_like(core)
    grow[1:, :] |= core[:-1, :] & mid[1:, :]
    grow[:-1, :] |= core[1:, :] & mid[:-1, :]
    grow[:, 1:] |= core[:, :-1] & mid[:, 1:]
    grow[:, :-1] |= core[:, 1:] & mid[:, :-1]
    if grow.any():
        # each grown texel takes the brightest core neighbour's colour
        src = reg.copy()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sh = np.roll(np.roll(src, dy, 0), dx, 1)
            shl = np.roll(np.roll(lum * core, dy, 0), dx, 1)
            take = grow & (shl >= 120)
            reg[take] = sh[take]
        r[y0:y1, x0:x1] = reg
    k = H // oh
    return np.repeat(np.repeat(r, k, 0), k, 1) if k > 1 else r


# ---------------------------------------------------------------- main menu
#
# (ARM64 module address, stock word, ESUI word, x86 function, how it was found)
# 'OK'/'GROUP'/'REGSWAP' = matched automatically; 'm:' = derived by hand.
# Generated by tools/esui (align.py + manual.py), checked by diffemu.py.
# CODE_MAIN = 00-Main (+ 03-Battle's two words in the shared number draw);
# CODE_FULLMENU = what the "Main Menu Width" option (folder Fullmenu)
# changes on top of it.
CODE_MAIN = [
    (0xCA5AF0, 0x52802708, 0x52802848, 0x6C98A6, 'OK'),  # mov w8, #0x138 -> mov w8, #0x142
    (0xCA6644, 0x52801488, 0x52800EA8, 0x6C98A6, 'OK'),  # mov w8, #0xa4 -> mov w8, #0x75
    (0xCA6684, 0x52803B88, 0x52803BA8, 0x6C98A6, 'OK'),  # mov w8, #0x1dc -> mov w8, #0x1dd
    (0xCE43E8, 0x321E07E9, 0x52800169, 0x6F9739, 'OK'),  # mov w9, #0xc -> mov w9, #0xb
    (0xCE43F0, 0x51003108, 0x51002D08, 0x6F9739, 'm:6f984a (x-1)*c folded'),  # sub w8, w8, #0xc -> sub w8, w8, #0xb
    (0xCE4418, 0x321F0BE9, 0x52800169, 0x6F9739, 'm:6f9860 (03-Battle) imul 0xe'),  # mov w9, #0xe -> mov w9, #0xb
    (0xCE4420, 0x51003908, 0x51002D08, 0x6F9739, 'm:6f9860 (03-Battle) folded'),  # sub w8, w8, #0xe -> sub w8, w8, #0xb
    (0xCE50D4, 0x321E07E9, 0x52800169, 0x6F9739, 'OK'),  # mov w9, #0xc -> mov w9, #0xb
    (0xCE50DC, 0x51003108, 0x51002D08, 0x6F9739, 'm:6f9a85 (x-1)*c folded'),  # sub w8, w8, #0xc -> sub w8, w8, #0xb
    (0xCE5104, 0x321F0BE9, 0x52800169, 0x6F9739, 'm:6f9a9b (03-Battle) imul 0xe'),  # mov w9, #0xe -> mov w9, #0xb
    (0xCE510C, 0x51003908, 0x51002D08, 0x6F9739, 'm:6f9a9b (03-Battle) folded'),  # sub w8, w8, #0xe -> sub w8, w8, #0xb
    (0xCEB3CC, 0x11007917, 0x11008117, 0x6C62A2, 'OK'),  # add w23, w8, #0x1e -> add w23, w8, #0x20
    (0xCEB418, 0x52800D39, 0x52800BF9, 0x6C62A2, 'GROUP'),  # mov w25, #0x69 -> mov w25, #0x5f
    (0xCEB580, 0x1100791A, 0x1100811A, 0x6C62A2, 'OK'),  # add w26, w8, #0x1e -> add w26, w8, #0x20
    (0xCEBF18, 0x11015D1A, 0x11014D1A, 0x6C62A2, 'OK'),  # add w26, w8, #0x57 -> add w26, w8, #0x53
    (0xCEC268, 0x11015D16, 0x11014D16, 0x6C62A2, 'OK'),  # add w22, w8, #0x57 -> add w22, w8, #0x53
    (0xCEC2FC, 0x320003F6, 0x528000F6, 0x6C62A2, 'GROUP'),  # mov w22, #1 -> mov w22, #0x7
    (0xCEC32C, 0xB9000018, 0xB9000017, 0x6C62A2, 'REGSWAP'),  # str w24, [x0] -> str w23, [x0]
    (0xCEC398, 0x11013D1A, 0x11012D1A, 0x6C62A2, 'OK'),  # add w26, w8, #0x4f -> add w26, w8, #0x4b
    (0xCEC454, 0xB9000018, 0xB9000017, 0x6C62A2, 'REGSWAP'),  # str w24, [x0] -> str w23, [x0]
    (0xCEC4BC, 0x11013D16, 0x11012D16, 0x6C62A2, 'OK'),  # add w22, w8, #0x4f -> add w22, w8, #0x4b
    (0xCFF228, 0x528FC7D3, 0x529DCFD3, 0x6CA1EF, 'm:cap-1 lo'),  # mov w19, #0x7e3e -> movz w19, #0xee7e
    (0xCFF22C, 0x72A000B3, 0x72A006D3, 0x6CA1EF, 'm:cap-1 hi'),  # movk w19, #5, lsl #16 -> movk w19, #0x36, lsl #16
    (0xCFF4E8, 0x528FC7D3, 0x529DCFD3, 0x6CA23F, 'm:cap-1 lo'),  # mov w19, #0x7e3e -> movz w19, #0xee7e
    (0xCFF4EC, 0x72A000B3, 0x72A006D3, 0x6CA23F, 'm:cap-1 hi'),  # movk w19, #5, lsl #16 -> movk w19, #0x36, lsl #16
    (0xCFF898, 0x528FC7D3, 0x529DCFD3, 0x6CA2A9, 'm:cap-1 lo'),  # mov w19, #0x7e3e -> movz w19, #0xee7e
    (0xCFF89C, 0x72A000B3, 0x72A006D3, 0x6CA2A9, 'm:cap-1 hi'),  # movk w19, #5, lsl #16 -> movk w19, #0x36, lsl #16
    (0xD00D10, 0x11004913, 0x11004513, 0x6CA346, 'OK+MAP2'),  # add w19, w8, #0x12 -> add w19, w8, #0x11
    (0xD00D3C, 0x528038C8, 0x52803A48, 0x6CA346, 'OK+MAP2'),  # mov w8, #0x1c6 -> mov w8, #0x1d2
    (0xD0251C, 0x11004913, 0x11004513, 0x6CA346, 'm:6ca8e9 copy'),  # add w19, w8, #0x12 -> add w19, w8, #0x11
    (0xD02548, 0x528038C8, 0x52803A48, 0x6CA346, 'm:6ca8ed copy'),  # mov w8, #0x1c6 -> mov w8, #0x1d2
    (0xD025BC, 0x528028A8, 0x52803128, 0x6CA346, 'OK'),  # mov w8, #0x145 -> mov w8, #0x189
    (0xD02608, 0x52804989, 0x52804B09, 0x6CA346, 'm:6ca952 folded'),  # mov w9, #0x24c -> mov w9, #0x258
    (0xD02688, 0x11004916, 0x11002516, 0x6CA346, 'OK'),  # add w22, w8, #0x12 -> add w22, w8, #0x9
    (0xD026B4, 0x11004116, 0x11003116, 0x6CA346, 'OK'),  # add w22, w8, #0x10 -> add w22, w8, #0xc
    (0xD026F0, 0x52800748, 0x52800548, 0x6CA346, 'OK'),  # mov w8, #0x3a -> mov w8, #0x2a
    (0xD02708, 0x52802768, 0x52801EE8, 0x6CA346, 'OK'),  # mov w8, #0x13b -> mov w8, #0xf7
    (0xD02804, 0x528061E9, 0x52806329, 0x6CA346, 'OK'),  # mov w9, #0x30f -> mov w9, #0x319
    (0xD02830, 0x52802B88, 0x52802D68, 0x6CA346, 'OK'),  # mov w8, #0x15c -> mov w8, #0x16b
    (0xD02870, 0x321F03F7, 0x52800077, 0x6CA346, 'm:6ca9d6'),  # mov w23, #2 -> mov w23, #3
    (0xD02874, 0x111A2335, 0xB9000017, 0x6CA346, 'm:6ca9d6'),  # add w21, w25, #0x688 -> str w23, [x0]
    (0xD02878, 0xB9000017, 0x52800057, 0x6CA346, 'm:6ca9d6'),  # str w23, [x0] -> mov w23, #2
    (0xD0287C, 0x2A1503E0, 0x111A2320, 0x6CA346, 'm:6ca9d6'),  # mov w0, w21 -> add w0, w25, #0x688
    (0xD028DC, 0x11004116, 0x11003916, 0x6CA346, 'OK'),  # add w22, w8, #0x10 -> add w22, w8, #0xe
    (0xD02908, 0x11010916, 0x1100C516, 0x6CA346, 'OK'),  # add w22, w8, #0x42 -> add w22, w8, #0x31
    (0xD02964, 0x1A9F3296, 0x2A1403F6, 0x6CA346, 'm:6caa11 push 7'),  # csel w22, w20, wzr, lo -> mov w22, w20
    (0xD029A4, 0x11004916, 0x11004116, 0x6CA346, 'OK'),  # add w22, w8, #0x12 -> add w22, w8, #0x10
    (0xD029D0, 0x11015D16, 0x11014116, 0x6CA346, 'OK'),  # add w22, w8, #0x57 -> add w22, w8, #0x50
    (0xD02A38, 0x2A1503E0, 0x111A2320, 0x6CA346, 'm:w21 freed'),  # mov w0, w21 -> add w0, w25, #0x688
    (0xD02A98, 0x11004116, 0x11003916, 0x6CA346, 'OK'),  # add w22, w8, #0x10 -> add w22, w8, #0xe
    (0xD02AC4, 0x11018516, 0x11016516, 0x6CA346, 'OK'),  # add w22, w8, #0x61 -> add w22, w8, #0x59
    (0xD02B3C, 0x11004916, 0x11004116, 0x6CA346, 'OK'),  # add w22, w8, #0x12 -> add w22, w8, #0x10
    (0xD02B68, 0x1101D916, 0x1101B916, 0x6CA346, 'OK'),  # add w22, w8, #0x76 -> add w22, w8, #0x6e
    (0xD02BD0, 0x2A1503E0, 0x111A2320, 0x6CA346, 'm:w21 freed'),  # mov w0, w21 -> add w0, w25, #0x688
    (0xD02C30, 0x11004115, 0x11003915, 0x6CA346, 'OK'),  # add w21, w8, #0x10 -> add w21, w8, #0xe
    (0xD02C5C, 0x11020115, 0x1101DD15, 0x6CA346, 'OK'),  # add w21, w8, #0x80 -> add w21, w8, #0x77
    (0xD02CE0, 0x11003115, 0x11002515, 0x6CA346, 'OK'),  # add w21, w8, #0xc -> add w21, w8, #0x9
    (0xD02DC4, 0x1100B915, 0x11009D15, 0x6CA346, 'OK'),  # add w21, w8, #0x2e -> add w21, w8, #0x27
    (0xD02DF0, 0x11008115, 0x11007D15, 0x6CA346, 'OK'),  # add w21, w8, #0x20 -> add w21, w8, #0x1f
    (0xD02E6C, 0x1100A915, 0x11008915, 0x6CA346, 'OK'),  # add w21, w8, #0x2a -> add w21, w8, #0x22
    (0xD02E98, 0x11001915, 0x11000915, 0x6CA346, 'OK'),  # add w21, w8, #6 -> add w21, w8, #0x2
    (0xD02ED4, 0x52800908, 0x52800848, 0x6CA346, 'OK'),  # mov w8, #0x48 -> mov w8, #0x42
    (0xD02EEC, 0x52801508, 0x52801488, 0x6CA346, 'OK'),  # mov w8, #0xa8 -> mov w8, #0xa4
    (0xD02F2C, 0x51001115, 0x51002915, 0x6CA346, 'OK'),  # sub w21, w8, #4 -> sub w21, w8, #0xa
    (0xD0339C, 0x39002308, 0x528007A9, 0x6CA346, 'm:6cac53'),  # strb w8, [x24, #8] -> mov w9, #0x3d
    (0xD033A0, 0xB9400B08, 0x1B097D1A, 0x6CA346, 'm:6cac53'),  # ldr w8, [x24, #8] -> mul w26, w8, w9
    (0xD033A4, 0x531F791A, 0x53057F5A, 0x6CA346, 'm:6cac53'),  # lsl w26, w8, #1 -> lsr w26, w26, #5
    (0xD033D0, 0x1100D91A, 0x1100C91A, 0x6CA346, 'OK'),  # add w26, w8, #0x36 -> add w26, w8, #0x32
    (0xD033FC, 0x11055D1A, 0x11052D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x157 -> add w26, w8, #0x14b
    (0xD03648, 0x11017D1A, 0x11016D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x5f -> add w26, w8, #0x5b
    (0xD03674, 0x1105651A, 0x11052D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x159 -> add w26, w8, #0x14b
    (0xD03758, 0x1100D91A, 0x1100C91A, 0x6CA346, 'OK'),  # add w26, w8, #0x36 -> add w26, w8, #0x32
    (0xD03784, 0x1105551A, 0x11051D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x155 -> add w26, w8, #0x147
    (0xD03860, 0x11017D1A, 0x11016D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x5f -> add w26, w8, #0x5b
    (0xD0388C, 0x1105551A, 0x11051D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x155 -> add w26, w8, #0x147
    (0xD03910, 0x11008508, 0x11007508, 0x6CA346, 'OK'),  # add w8, w8, #0x21 -> add w8, w8, #0x1d
    (0xD03954, 0x11051D1A, 0x1105211A, 0x6CA346, 'OK'),  # add w26, w8, #0x147 -> add w26, w8, #0x148
    (0xD039D0, 0x1101291A, 0x1101191A, 0x6CA346, 'OK'),  # add w26, w8, #0x4a -> add w26, w8, #0x46
    (0xD039FC, 0x11051D1A, 0x1105211A, 0x6CA346, 'OK'),  # add w26, w8, #0x147 -> add w26, w8, #0x148
    (0xD03AEC, 0x1101391A, 0x11012D1A, 0x6CA346, 'OK'),  # add w26, w8, #0x4e -> add w26, w8, #0x4b
    (0xD03FD0, 0x11013913, 0x11016513, 0x6CA346, 'OK'),  # add w19, w8, #0x4e -> add w19, w8, #0x59
    (0xD03FFC, 0x321D7BE8, 0x52800008, 0x6CA346, 'OK'),  # mov w8, #-5 -> mov w8, #0x0
    (0xDACAEC, 0x528001B6, 0x52800176, 0x6F62F7, 'm:6f6375 (port keeps 0xf for its flag-set mode)'),  # mov w22, #0xd -> mov w22, #0xb
    (0xDC1498, 0x52800348, 0x528002C8, 0x70212A, 'OK'),  # mov w8, #0x1a -> mov w8, #0x16
    (0xDC14A8, 0x1101E134, 0x1101AD34, 0x70212A, 'OK'),  # add w20, w9, #0x78 -> add w20, w9, #0x6b
    (0xDC14E0, 0x11016114, 0x11016914, 0x70212A, 'OK'),  # add w20, w8, #0x58 -> add w20, w8, #0x5a
    (0xDC156C, 0x11003515, 0x11004115, 0x70212A, 'OK'),  # add w21, w8, #0xd -> add w21, w8, #0x10
    (0xDC15A4, 0x11003915, 0x11008915, 0x70212A, 'OK'),  # add w21, w8, #0xe -> add w21, w8, #0x22
    (0xDC162C, 0x1100BD15, 0x1100A115, 0x70212A, 'OK'),  # add w21, w8, #0x2f -> add w21, w8, #0x28
    (0xDC1664, 0x11003915, 0x11008915, 0x70212A, 'OK'),  # add w21, w8, #0xe -> add w21, w8, #0x22
    (0xDC16EC, 0x11014515, 0x11014115, 0x70212A, 'OK'),  # add w21, w8, #0x51 -> add w21, w8, #0x50
    (0xDC1724, 0x11003915, 0x11008915, 0x70212A, 'OK'),  # add w21, w8, #0xe -> add w21, w8, #0x22
    (0xDC17AC, 0x1101D115, 0x1101A115, 0x70212A, 'OK'),  # add w21, w8, #0x74 -> add w21, w8, #0x68
    (0xDC186C, 0x11023514, 0x1101F914, 0x70212A, 'OK'),  # add w20, w8, #0x8d -> add w20, w8, #0x7e
    (0xDC2AB4, 0x11014515, 0x11013115, 0x70212A, 'OK+MAP2'),  # add w21, w8, #0x51 -> add w21, w8, #0x4c
    (0xDC2C30, 0x11014935, 0x11013535, 0x70212A, 'm:7022e7 lea +0x52->0x4d'),  # add w21, w9, #0x52 -> add w21, w9, #0x4d
    (0xDC2DA8, 0x0B081108, 0x5280034A, 0x70212A, 'm:70236e imul 0x22->0x1a'),  # add w8, w8, w8, lsl #4 -> mov w10, #0x1a
    (0xDC2DAC, 0x531F7908, 0x1B0A7D08, 0x70212A, 'm:70236e'),  # lsl w8, w8, #1 -> mul w8, w8, w10
    (0xDC2DB8, 0x11018114, 0x11017914, 0x70212A, 'OK'),  # add w20, w8, #0x60 -> add w20, w8, #0x5e
    (0xDC2DE8, 0x321E0BEA, 0x5280028A, 0x70212A, 'OK'),  # mov w10, #0x1c -> mov w10, #0x14
    (0xDC329C, 0x321D0BEA, 0x5280056A, 0x70212A, 'OK'),  # mov w10, #0x38 -> mov w10, #0x2b
    (0xDC3608, 0x0B081108, 0x5280034A, 0x70212A, 'm:702699 imul 0x22->0x1a'),  # add w8, w8, w8, lsl #4 -> mov w10, #0x1a
    (0xDC360C, 0x531F7908, 0x1B0A7D08, 0x70212A, 'm:702699'),  # lsl w8, w8, #1 -> mul w8, w8, w10
    (0xDC3648, 0x11012D13, 0x1100FD13, 0x70212A, 'OK'),  # add w19, w8, #0x4b -> add w19, w8, #0x3f
    (0xDC4DD4, 0x52800288, 0x528001C8, 0x703176, 'OK'),  # mov w8, #0x14 -> mov w8, #0xe
    (0xDC4E4C, 0x52800128, 0x52800188, 0x703176, 'OK'),  # mov w8, #9 -> mov w8, #0xc
    (0xDC4EE8, 0x528028E8, 0x52802A48, 0x703176, 'OK'),  # mov w8, #0x147 -> mov w8, #0x152
    (0xDC5328, 0x528002E8, 0x52800308, 0x703176, 'OK'),  # mov w8, #0x17 -> mov w8, #0x18
    (0xDC53DC, 0x52800A38, 0x52800A18, 0x703176, 'GROUP'),  # mov w24, #0x51 -> mov w24, #0x50
]

# BUILD 877: "EXP Bar Toggle" = Exp Bars Disabled (folder EXP). ESUI moves the
# main menu's EXP bar, its border and the next-level text 0x400 to the right,
# off the screen (HEXT 6CAC62 / 6CAD81 / 6CADD5: 0x14B -> 0x54B, 0x147 -> 0x547,
# 0x148 -> 0x548). The post-battle, PHS and Status bars are in the ported
# menus; the main menu's three were not carried, so its bars stayed.
CODE_EXP = [
    (0xD033FC, 0x11055D1A, 0x11152D1A, 0x6CA346, 'EXP 6cac62'),  # add w26, w8, #0x157 -> add w26, w8, #0x54b
    (0xD03784, 0x1105551A, 0x11151D1A, 0x6CA346, 'EXP 6cad81'),  # add w26, w8, #0x155 -> add w26, w8, #0x547
    (0xD03954, 0x11051D1A, 0x1115211A, 0x6CA346, 'EXP 6cadd5'),  # add w26, w8, #0x147 -> add w26, w8, #0x548
]


CODE_FULLMENU = [
    (0xCA5BC4, 0x321E1BF8, 0x528042B8, 0x6C98A6, 'm:6c9b44 (Fullmenu text X, loop)'),  # mov w24, #0x1fc -> mov w24, #0x215
    (0xCA61B0, 0x321E1BE8, 0x528042A8, 0x6C98A6, 'OK'),  # mov w8, #0x1fc -> mov w8, #0x215
    (0xCA6414, 0x321E1BE8, 0x528042A8, 0x6C98A6, 'OK'),  # mov w8, #0x1fc -> mov w8, #0x215
    (0xCA6514, 0x321E1BE8, 0x528042A8, 0x6C98A6, 'OK+MAP2'),  # mov w8, #0x1fc -> mov w8, #0x215
    (0xCA65EC, 0x321E1BE8, 0x528042A8, 0x6C98A6, 'OK+MAP2'),  # mov w8, #0x1fc -> mov w8, #0x215
    (0xCA6644, 0x52801488, 0x52801148, 0x6C98A6, 'OK'),  # mov w8, #0xa4 -> mov w8, #0x8a
    (0xCA6684, 0x52803B88, 0x52803EC8, 0x6C98A6, 'OK'),  # mov w8, #0x1dc -> mov w8, #0x1f6
    (0xD00D3C, 0x528038C8, 0x52803D68, 0x6CA346, 'OK+MAP2'),  # mov w8, #0x1c6 -> mov w8, #0x1eb
    (0xD02548, 0x528038C8, 0x52803D68, 0x6CA346, 'm:6ca8ed copy (Fullmenu cursor X)'),  # mov w8, #0x1c6 -> mov w8, #0x1eb
]

# BUILD 622: the port's own glyph-width special case. All three glyph
# builders (menu 0x6F564E, field dialog 0x6E706D, battle 0x6D1CC0) carry code
# the x86 does not have: characters 0x2D/0x37/0x4D/0x57 (M W m w) get an
# 18-unit quad instead of 24, and 0x73/0xCA a 16-unit cell. The u/v span
# stays 24 texels, so the port's stock sheets must hold those glyphs
# stretched; ESUI's art (drawn for the PC's 24-unit quad) comes out squashed
# to 3/4 with a gap after it ("M agic", "Lim it"). Each compare is pointed at
# 0xFFF, which no character byte equals, so every glyph takes the x86's
# 24-unit quad, as FFNx draws it. Only with ESUI's sheets in (CURRENT).
CODE_GLYPHW = [
    (0xD293E4, 0x7100B51F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x2d'),
    (0xD293EC, 0x7100DD1F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x37'),
    (0xD293F4, 0x7101351F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x4d'),
    (0xD2963C, 0x71015D1F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x57'),
    (0xD29644, 0x7101CD1F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x73'),
    (0xD2964C, 0x7103291F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0xca'),
    (0xD296FC, 0x7100B51F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x2d'),
    (0xD29704, 0x7100DD1F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x37'),
    (0xD2970C, 0x7101351F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x4d'),
    (0xD29AD8, 0x71015D1F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x57'),
    (0xD29AE0, 0x7101CD1F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0x73'),
    (0xD29AE8, 0x7103291F, 0x713FFD1F, 0x6D1CC0, 'cmp w8, #0xca'),
    (0xD875C4, 0x7100B51F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x2d'),
    (0xD875D0, 0x7100DD1F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x37'),
    (0xD875D8, 0x7101351F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x4d'),
    (0xD87648, 0x71015D1F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x57'),
    (0xD87654, 0x7101CD1F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x73'),
    (0xD87660, 0x7103291F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0xca'),
    (0xD876CC, 0x7100B51F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x2d'),
    (0xD876D8, 0x7100DD1F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x37'),
    (0xD876E0, 0x7101351F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x4d'),
    (0xD87728, 0x71015D1F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x57'),
    (0xD87734, 0x7101CD1F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0x73'),
    (0xD87740, 0x7103291F, 0x713FFD1F, 0x6E706D, 'cmp w8, #0xca'),
    (0xDAB15C, 0x7100B51F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x2d'),
    (0xDAB164, 0x7100DD1F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x37'),
    (0xDAB16C, 0x7101351F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x4d'),
    (0xDAB1CC, 0x71015D1F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x57'),
    (0xDAB1D4, 0x7101CD1F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x73'),
    (0xDAB1DC, 0x7103291F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0xca'),
    (0xDAB268, 0x7100B51F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x2d'),
    (0xDAB270, 0x7100DD1F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x37'),
    (0xDAB278, 0x7101351F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x4d'),
    (0xDAB284, 0x71015D1F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x57'),
    (0xDAB28C, 0x7101CD1F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0x73'),
    (0xDAB294, 0x7103291F, 0x713FFD1F, 0x6F564E, 'cmp w8, #0xca'),
]

# BUILD 623: the party block centred in the big main-menu box (asked for on
# hardware; FFNx/ESUI leave it 20 units high: 45 above the first row, 63 below
# the last). Every party draw takes its y from one row base, x86 6CABBB
# `add edx, 0x24` (ARM +0xD03150); the two party cursors have their own row
# bases (select 6CA912 / +0xD00DB0, order ghost 6CA8C3 / +0xD03FD0, which
# 00-Main already moves to 0x59). +20 on all three. SEVENTH_NX_ESUI_CENTER=0
# keeps ESUI's own position.
CENTER_DY = 20
CODE_CENTER = [
    (0xD03150, 0x1100911A, 0x1100E11A, 0x6CA346, 'party row base 0x24 -> 0x38'),
    (0xD00DB0, 0x11016913, 0x1101B913, 0x6CA346, 'select cursor 0x5a -> 0x6e'),
    (0xD03FD0, 0x11013913, 0x1101B513, 0x6CA346, 'order ghost cursor 0x59 -> 0x6d'),
    # BUILD 623e: back-row avatar offset 0x30 -> 0x20, so a back-row avatar's
    # centre sits on a front-row avatar's right edge (the visible portrait is
    # 64 wide). x86 6CABE2 `imul ecx, ecx, 0x30`; the port builds b*48 as
    # bfi (3b) then lsl #4 -> drop the bfi, lsl #5.
    (0xD031A8, 0x331F0108, 0xD503201F, 0x6CA346, 'back row offset: no bfi'),
    (0xD031AC, 0x531C6D1A, 0x531B691A, 0x6CA346, 'back row offset: lsl #5 (32)'),
    # BUILD 623f: Gil's value 1 unit further left than 00-Main's 0x1f, so it
    # ends 8 from the Time box's right edge like the labels' 8 from the left
    (0xD02DF0, 0x11008115, 0x11007915, 0x6CA346, 'Gil amount x 0x20 -> 0x1e'),
]
CENTER_ENV = 'SEVENTH_NX_ESUI_CENTER'


# Words in .rodata that the port reads where the x86 had an immediate.
RAW_MAIN = [
    (0x11b0fb0, 0x1a4, 0x1b0, '7032fd push 0x1a4->0x1b0'),
]

# ff7_en .data/.rdata: (x86 VA, stock bytes, ESUI bytes, what)
DATA_MAIN = [
    (0x7B7CF8, bytes.fromhex('5555d53f'), bytes.fromhex('00000040'),
     'menu font scale 1.667 -> 2.0'),
    (0x919DA5, b'h', b'l', 'usfont_a_h.tim -> _l'),
    (0x919DC5, b'h', b'l', 'usfont_b_h.tim -> _l'),
    (0x919DE6, b'h', b'l', 'btl_win_a_h.tim -> _l'),
    (0x919E06, b'h', b'l', 'btl_win_b_h.tim -> _l'),
    (0x919E26, b'h', b'l', 'btl_win_c_h.tim -> _l'),
    (0x919E46, b'h', b'l', 'btl_win_d_h.tim -> _l'),
    (0x919E63, b'h', b'l', 'usfont_h.tim -> _l'),
    (0x919E84, b'h', b'l', 'btl_win_h.tim -> _l'),
    (0x91AA00,
     bytes.fromhex('4e455854004c4556454cff000000000000000000'
                   '2c494d4954004c4556454cff'),
     bytes.fromhex('2e455854002c4556454cff000000000000000000'
                   '2c494d4954002c4556454cff'),
     'strings "Next Level" / "Limit Level" (FF7 text, mixed case)'),
]

# 02-Shop's strings (FF7 text, 0x00 is a space): ESUI drops the padding that
# centred them in the stock boxes -- "Exit" no longer runs into the frame.
DATA_SHOP = [
    (0x922A4C, bytes.fromhex('00000000344f004e455854004c455645'),
     bytes.fromhex('000000002e455854004c4556454cff00'), 'shop "Next Level"'),
    (0x922A5C, bytes.fromhex('4cff0000000000002d2133342532ff00'),
     bytes.fromhex('00000000000000002d2133342532ff00'), 'shop "Next Level" / "Master"'),
    # BUILD 628: Buy / Sell / Exit as three strings (0x922D00 / D04 / D09);
    # SITE_TWEAKS draws them on the cursor's 0x2B grid, so the cursor sits the
    # same distance from each and the gaps match (one string with spaces
    # cannot: the space is 6 units, the glyph edges differ)
    (0x922CF8, bytes.fromhex('21ff24ff000000002255590000003345'),
     bytes.fromhex('21ff24ff00000000225559ff33454c4c'), 'shop "Buy" / "Sell"'),
    (0x922D08, bytes.fromhex('4c4c000000000025584954ff27494cff'),
     bytes.fromhex('ff25584954ff00000000000027494cff'), 'shop "Exit"'),
    # BUILD 801: "Item" / "Materia" as two strings (0x922D78 / D7E), drawn on
    # the finger's grid like Buy / Sell / Exit (SITE_TWEAKS)
    (0x922D78, bytes.fromhex('2954454d0000000000002d4154455249'),
     bytes.fromhex('2954454dff002d415445524941ff0000'), 'shop "Item" / "Materia"'),
    # BUILD 801: both boxes widened for the finger's wider grid (0x42) and kept
    # centred where they were. Buy/Sell/Exit: Exit still ends as far from the
    # right border as Buy starts from the left (627 measured that at width 151
    # for the 0x2B grid); Item/Materia: Materia ends as far from the right
    # border as Item starts from the left.
    (0x925698, bytes.fromhex('ed00'), bytes.fromhex('d600'), 'shop command box x 237 -> 214'),
    (0x92569C, bytes.fromhex('a000'), bytes.fromhex('c500'), 'shop command box width 160 -> 197'),
    (0x9256B0, bytes.fromhex('e300'), bytes.fromhex('dc00'), 'shop Item/Materia box x 227 -> 220'),
    (0x9256B4, bytes.fromhex('b600'), bytes.fromhex('c300'), 'shop Item/Materia box width 182 -> 195'),
]

# The battle screens' tables (BUILD 627): window rects and visibility bytes
# at 0x91C342.., the action/help box at 0x91D218, the status texts / icon
# codes at 0x91E83C... ESUI's final bytes for the active options (later
# folders win), the image the battle port was verified against.
DATA_BATTLE = [
    # x86 .text read as data: the port's switch for the battle sub-menus is a
    # compare chain over this index table; ESUI drops case 21 (status help)
    (0x6D7BB3, bytes.fromhex('0b'), bytes.fromhex('10'), 'battle sub-menu case 21 -> none'),
    (0x91C342, bytes.fromhex('4c01800270'),
     bytes.fromhex('7c01800260'), 'battle'),
    (0x91C356, bytes.fromhex('1201700012'),
     bytes.fromhex('b200600076'), 'battle'),
    (0x91C360, bytes.fromhex('70'),
     bytes.fromhex('60'), 'battle'),
    (0x91C3D8, bytes.fromhex('900054'),
     bytes.fromhex('600076'), 'battle'),
    (0x91C3F0, bytes.fromhex('70'),
     bytes.fromhex('6b'), 'battle'),
    (0x91C470, bytes.fromhex('30005401700030'),
     bytes.fromhex('50007201700026'), 'battle'),
    (0x91C486, bytes.fromhex('700030'),
     bytes.fromhex('5d0026'), 'battle'),
    (0x91C508, bytes.fromhex('30005401700030'),
     bytes.fromhex('50007201700026'), 'battle'),
    (0x91C51E, bytes.fromhex('700030'),
     bytes.fromhex('5b0026'), 'battle'),
    (0x91C5A0, bytes.fromhex('00005c01800270'),
     bytes.fromhex('12007201800268'), 'battle'),
    (0x91C5B6, bytes.fromhex('f6017000f60100008002'),
     bytes.fromhex('31017000290100005e01'), 'battle'),
    (0x91C638, bytes.fromhex('00005c01800270'),
     bytes.fromhex('12007201800268'), 'battle'),
    (0x91C64E, bytes.fromhex('8002'),
     bytes.fromhex('ff00'), 'battle'),
    (0x91C6D0, bytes.fromhex('00005c01800270'),
     bytes.fromhex('12007201800268'), 'battle'),
    (0x91C6E6, bytes.fromhex('f6017000f60100008002'),
     bytes.fromhex('360170002e0100006a01'), 'battle'),
    (0x91C768, bytes.fromhex('00005c01800270'),
     bytes.fromhex('12007201800268'), 'battle'),
    (0x91C77E, bytes.fromhex('f6017000f60100008002'),
     bytes.fromhex('bd007000b5000000f100'), 'battle'),
    (0x91C89A, bytes.fromhex('5c01800278'),
     bytes.fromhex('730176016d'), 'battle'),
    (0x91C8AE, bytes.fromhex('800278'),
     bytes.fromhex('76016d'), 'battle'),
    (0x91CE8A, bytes.fromhex('54'),
     bytes.fromhex('7a'), 'battle'),
    (0x91CE9E, bytes.fromhex('f00070'),
     bytes.fromhex('c00064'), 'battle'),
    (0x91CF22, bytes.fromhex('5c014801'),
     bytes.fromhex('7001f000'), 'battle'),
    (0x91CF36, bytes.fromhex('480174'),
     bytes.fromhex('f40070'), 'battle'),
    (0x91CFB8, bytes.fromhex('a00064017c'),
     bytes.fromhex('1800ff0153'), 'battle'),
    (0x91CFCE, bytes.fromhex('7c0170'),
     bytes.fromhex('f80068'), 'battle'),
    (0x91D0EA, bytes.fromhex('1c'),
     bytes.fromhex('ff'), 'battle'),
    (0x91D180, bytes.fromhex('a0005c01100170'),
     bytes.fromhex('70007a01d00053'), 'battle'),
    (0x91D196, bytes.fromhex('1001'),
     bytes.fromhex('d400'), 'battle'),
    (0x91D218, bytes.fromhex('20001000400230'),
     bytes.fromhex('1b00f8ff4a0200'), 'battle'),
    (0x91D2B0, bytes.fromhex('00005c01800270'),
     bytes.fromhex('d0007201380161'), 'battle'),
    (0x91D2C6, bytes.fromhex('800270'),
     bytes.fromhex('d00069'), 'battle'),
    (0x91D34A, bytes.fromhex('5c01800270'),
     bytes.fromhex('720180025c'), 'battle'),
    (0x91D360, bytes.fromhex('70'),
     bytes.fromhex('64'), 'battle'),
    (0x91D3E2, bytes.fromhex('5c01800270'),
     bytes.fromhex('6c01800268'), 'battle'),
    (0x91E7FA, bytes.fromhex('da003a018a'),
     bytes.fromhex('c8000e013a'), 'battle'),
    (0x91E808, bytes.fromhex('3858'),
     bytes.fromhex('3951'), 'battle'),
    (0x91E83C, bytes.fromhex('334c454550ff00000000304f49534f4eff0000003341444e455353ff000026555259ff00'),
     bytes.fromhex('630000000000ff0000009e000000000000ff00007b00000000000000ff007500000000ff'), 'battle'),
    (0x91E864, bytes.fromhex('234f4e465553494f4eff33494c454e4345ff00002841535445ff00000000334c4f57ff00'),
     bytes.fromhex('6700000000000000ff007700000000000000ff00a00000000000ff000000a100000000ff'), 'battle'),
    (0x91E88C, bytes.fromhex('33544f50ff00'),
     bytes.fromhex('6800000000ff'), 'battle'),
    (0x91E8B4, bytes.fromhex('30455452494659ff0000324547454eff00'),
     bytes.fromhex('7a00000000000000ff00610000000000ff'), 'battle'),
    (0x91E8DC, bytes.fromhex('3245464c454354ff00'),
     bytes.fromhex('6600000000000000ff'), 'battle'),
    (0x91E8F0, bytes.fromhex('334849454c44ff00'),
     bytes.fromhex('79000000000000ff'), 'battle'),
    (0x91E90E, bytes.fromhex('2245525345524bff0000304545524c455353ff00304152414c595a45ff002441524b4e455353ff00'),
     bytes.fromhex('7800000000000000ff006500000000000000ff007c0000000000000000ff760000000000000000ff'), 'battle'),
    (0x91E94A, bytes.fromhex('ff'),
     bytes.fromhex('62'), 'battle'),
    (0x91E950, bytes.fromhex('00'),
     bytes.fromhex('ff'), 'battle'),
    (0x91E990, bytes.fromhex('3252'),
     bytes.fromhex('526a'), 'battle'),
]


# 00-Spacing's table (x86 0x99DDA8, 256 bytes), as ESUI writes it.
WIDTHS = bytes.fromhex(
    '03020305050606020303040604030204'
    '05050505050505050505020406050605'
    '07060606060505070602050605070607'
    '06070606060606090606060304030506'
    '04050505050503050502020402070505'
    '05050305030505070505050302030600'
    '06060605060706050505050505050505'
    '05050202030305050505050505050505'
    '04080804060600050500000000000900'
    '28000009090808080807070707060800'
    '05030000000000252507000606070908'
    '05080403020200000506000023230909'
    '00030000000605060505030303030707'
    '00070606000000000000000000000000'
    '01010101010101010101010101010101'
    '01010101010101010101010101010101')

def _sets():
    out = {'code': [], 'raw': [], 'data': [], 'widths': False}
    if 'main' in screens():
        code = {r[0]: r for r in CODE_MAIN}
        if has_folder('Fullmenu'):
            code.update({r[0]: r for r in CODE_FULLMENU})
        if has_folder('EXP'):
            code.update({r[0]: r for r in CODE_EXP})
        if CURRENT is not None:
            code.update({r[0]: r for r in CODE_GLYPHW})
        if os.environ.get(CENTER_ENV, '1').strip().lower() not in ('0', 'off', 'no', 'false'):
            code.update({r[0]: r for r in CODE_CENTER})
        out['code'] = [code[k] for k in sorted(code)]
        out['raw'] = list(RAW_MAIN)
        out['data'] = list(DATA_MAIN)
        out['widths'] = CURRENT is not None
    if 'shop' in screens() and screen_ports('shop'):
        out['data'] += DATA_SHOP
    if any(s in screens() and screen_ports(s) for s in ('load', 'shop', 'battle', 'menus')):
        out['data'] += esui_data()
    return out


BATTLE_DATA_RANGE = (0x91C000, 0x91F000)
# BUILD 629: the menus' tables -- 03-PostBattle (0x91AC48..), 05-Status /
# Equip / Materia / Magic and the bar sets' menu gauges (0x920900..0x921200)
MENUS_DATA_RANGES = ((0x91AC40, 0x91AC60), (0x920900, 0x921200))
_HEXT_MEM = {}
_HEXT_SRC = {}


def hext_bytes():
    """{x86 va: byte} as the ACTIVE ESUI folders' HEXT leave ff7_en: 7th
    Heaven applies them in mod.xml declaration order (not the art order),
    last write wins. None when the archive cannot be read."""
    key = tuple(CURRENT['folders'])
    if key in _HEXT_MEM:
        return _HEXT_MEM[key]
    import iro
    try:
        iro.list_entries(CURRENT['mod'].path)
    except Exception:                                           # noqa: BLE001
        _HEXT_MEM[key] = None
        return None
    decl = {}
    man = getattr(CURRENT['mod'], 'manifest', None)
    try:
        man = man or iro.Manifest(CURRENT['mod'].path)
        for i, (f, _c) in enumerate(man.folders):
            decl.setdefault(f.replace('\\', '/').lower(), i)
    except Exception:                                           # noqa: BLE001
        pass
    mem, src = {}, {}
    for folder in sorted(dict.fromkeys(f.lower() for f in CURRENT['folders']),
                         key=lambda f: decl.get(f, 1 << 30)):
        for ln, d in _folder_hext(folder):
            for va, x in d.items():
                mem[va] = x
                src[va] = ln
    _HEXT_MEM[key] = mem
    _HEXT_SRC[key] = src
    return mem


def _data_from(ranges, what):
    mem = hext_bytes()
    if mem is None:
        return None
    return [(va, None, bytes([mem[va]]), what) for va in sorted(mem)
            if any(lo <= va < hi for lo, hi in ranges)]


def battle_data():
    """The battle tables as the ACTIVE ESUI folders write them, so the
    options in settings.json decide them; DATA_BATTLE is the set the first
    port was verified with and the fallback when the archive cannot be read."""
    out = _data_from((BATTLE_DATA_RANGE,), 'battle table (ESUI options)')
    if out is None:
        return list(DATA_BATTLE)
    lo, hi = BATTLE_DATA_RANGE
    return out + [d for d in DATA_BATTLE if not (lo <= d[0] < hi)]   # the table byte read as data


def menus_data():
    return _data_from(MENUS_DATA_RANGES, 'menu table (ESUI options)') or []


TEXT_RANGE = (0x401000, 0x7B6000)
# not carried: the Switch's own controller names / button text (see CONTROLLER
# ICONS above) and the width table (window.bin carries it)
DATA_SKIP_FILES = ('driver/', '/hext/06-buttons.txt')
DATA_SKIP_RANGES = ((0x99DDA8, 0x99DEA8),)


# Our own changes to ESUI's data bytes (added to ESUI's byte): BUILD 633 the
# gil/items screen's "Take everything" cursor y follows its text up 7.
DATA_DELTA = {0x91AC48: -7}


def esui_data():
    """BUILD 629: every byte the active ESUI folders write outside .text --
    the guest image each port was generated and verified on (esui_port's
    DATA_NEW: stock code + all of ESUI's data) -- except what the module
    carries its own way. Bytes DATA_MAIN / DATA_SHOP set are left to them
    (our Buy/Sell/Exit split and box width)."""
    mem = hext_bytes()
    if mem is None:
        return list(DATA_BATTLE)
    src = _HEXT_SRC.get(tuple(CURRENT['folders']), {})
    own = set()
    for va, old, new, _w in DATA_MAIN + DATA_SHOP:
        own.update(range(va, va + len(new)))
    lo, hi = TEXT_RANGE
    out = []
    for va in sorted(mem):
        if lo <= va < hi or va in own:
            continue
        if any(a <= va < b for a, b in DATA_SKIP_RANGES):
            continue
        if any(k in src.get(va, '') for k in DATA_SKIP_FILES):
            continue
        b = (mem[va] + DATA_DELTA.get(va, 0)) & 0xFF
        out.append((va, None, bytes([b]), 'ESUI data (active options)'
                    + (' + our tweak' if va in DATA_DELTA else '')))
    if screen_ports('battle'):
        out += [d for d in DATA_BATTLE if lo <= d[0] < hi]          # the dispatcher byte read as data
    return out


def calendar_owned(text=None):
    """Module words ff7nx_calendar wrote, if it is installed in `text`.

    The Echo-S calendar rebuilds the main menu's Time/Gil box, which is the
    same box 00-Main moves. On PC the pair is resolved by ESUI's own
    `ECHOS/MAIN/05 - ESUI Theme.txt`; here ff7nx_calendar carries that layout
    as its ESUI profile, so when it is installed those words are its. Decided
    from the module itself (its Gil-label hook is a `bl` into its cave, not
    the stock call), because the calendar fails closed and may not be there
    even when it was asked for. This pass runs after it.
    """
    try:
        import ff7nx_calendar as C
    except ImportError:
        return set()
    if text is None or len(text) < C.DATE_HOOK + 4:
        return set()
    if struct.unpack_from('<I', text, C.DATE_HOOK)[0] == C.DATE_HOOK_ORIG:
        return set()
    return C.owned_sites()


def _hex(word):
    return ' '.join('%02X' % b for b in struct.pack('<I', word))


# ---------------------------------------------------------------- exefs/main
def module_words(text=None):
    """{module address: (stock word, new word, label)} for the enabled
    screens, given the module's .text (to see whether the calendar is in)."""
    s = _sets()
    words = {}
    skip = calendar_owned(text)
    for va, old, new, fn, note in s['code']:
        if va in skip:
            continue
        words[va] = (old, new, 'ESUI fn %#x %s' % (fn, note))
    for va, old, new, note in s['raw']:
        words[va] = (old, new, 'ESUI table %s' % note)
    return words


# ---------------------------------------------------------------- caves
# BUILD 623h. ESUI's code caves live in the ARM body of x86 0x6AF19C: 45 KB
# that nothing reaches (no branch, no relocation but its own map record, and
# its x86 address appears nowhere in the exe -- no call, no pointer). Proven
# again on every build by ff7nx_fieldbg._liveness before anything is written.
DEAD_X86 = 0x6AF19C
DEAD_GUARD = 0x40                 # never at the entry the liveness proof checks
TRANSLATE = 0x10FC3A0
X86_DRAW_GOBJ = 0x66E641          # engine_draw_graphics_object(gobj, game_obj)

# The window frame drawn over the translucent window fill. The menu draws its
# opaque objects first (window fill 0xDC0FF0, then the btl_win sheets -- the
# frame is btl_win_c, 0xDC0FD0) and its blended ones after (0xDC0FF4/0xDC0FF8,
# the translucent fills). FFNx z-sorts every menu draw (gl/special_case.cpp:
# "z-sort by default in menu"), so on PC the frame lands on top; here the
# translucent fill covers whatever frame line lies inside it -- ESUI's top
# edge line sits 4 units into its cell, under the fill (on hardware: 121 grey
# on the sides, 30 on the top). The frame object is drawn once more right
# after the blended fills (x86 6CCC7D's call, ARM +0xD0EF8C), so it is on top
# as on PC. Same vertices, same texture; only the order changes.
# RETIRED (623i): the field draws its frame AFTER its fills and shows the
# same dim top edge, so order is not the cause; see FRAME_LINE_FIX.
FRAME_HOOK = 0xD0EF90             # `ldr w8, [x21, #0x10]` after that call
FRAME_HOOK_WORD = 0xB94012A8
FRAME_GOBJ = 0xDC0FD0
FRAME_ENV = 'SEVENTH_NX_ESUI_FRAME_ON_TOP'


def _mov32(rd, v):
    import a64 as A
    v &= 0xFFFFFFFF
    out = [A.movz(rd, v & 0xFFFF)]
    if v >> 16:
        out.append(A.movk_hi(rd, v >> 16))
    return out


def _frame_cave(at, draw_arm):
    """Words of the frame-on-top cave at `at` (x21 = guest context)."""
    import a64 as A
    w = []
    pc = lambda: at + 4 * len(w)

    def push_from(load):
        # value -> host stack; esp -= 4; [esp] = value
        w.extend(load)
        w.append(A.stp64_pre(9, 10, 31, -16))
        w.extend([A.ldr(8, 21, 0x10), A.sub_imm(0, 8, 4), A.str_(0, 21, 0x10)])
        w.append(A.bl(pc(), TRANSLATE))
        w.append(A.ldp64_post(9, 10, 31, 16))
        w.append(A.str_(9, 0, 0))
    # the previous call's `add esp, 8`
    w.extend([A.ldr(8, 21, 0x10), A.add_imm(8, 8, 8), A.str_(8, 21, 0x10)])
    # push [ebp-4] (game object), push [0xDC0FD0] (the frame object)
    w.extend([A.ldr(0, 21, 0x14), A.sub_imm(0, 0, 4)])
    w.append(A.bl(pc(), TRANSLATE))
    push_from([A.ldr(9, 0, 0)])
    w.extend(_mov32(0, FRAME_GOBJ))
    w.append(A.bl(pc(), TRANSLATE))
    push_from([A.ldr(9, 0, 0)])
    # return slot, call; the callee pops the slot, the game's own `add esp,8`
    # that follows the hook pops our two arguments
    w.extend([A.ldr(8, 21, 0x10), A.sub_imm(8, 8, 4), A.str_(8, 21, 0x10)])
    w.append(A.bl(pc(), draw_arm))
    w.append(FRAME_HOOK_WORD)
    w.append(A.b(pc(), FRAME_HOOK + 4))
    return w


def cave_words(src_main, text):
    """{va: (old, new, label)} for ESUI's caves, or {} when none is wanted.
    Raises when the dead body is not provably dead in this module."""
    if True:      # BUILD 623i: retired, see FRAME_HOOK's note
        return {}
    if os.environ.get(FRAME_ENV, '1').strip().lower() in ('0', 'off', 'no', 'false'):
        return {}
    import nxmap
    import ff7nx_fieldbg
    m = nxmap.Main(src_main)
    why = ff7nx_fieldbg._liveness(m, DEAD_X86)
    if why:
        raise ValueError('x86 0x%X is not dead in this module: %s' % (DEAD_X86, why))
    lo, hi = m.extent(DEAD_X86)
    at = lo + DEAD_GUARD
    if struct.unpack_from('<I', text, FRAME_HOOK)[0] != FRAME_HOOK_WORD:
        raise ValueError('frame hook +0x%X is not the stock word' % FRAME_HOOK)
    words = _frame_cave(at, m.x86_to_arm[X86_DRAW_GOBJ])
    if at + 4 * len(words) > hi:
        raise ValueError('cave does not fit')
    out = {}
    for k, wd in enumerate(words):
        va = at + 4 * k
        out[va] = (struct.unpack_from('<I', text, va)[0], wd, 'ESUI cave: frame on top')
    import a64 as A
    out[FRAME_HOOK] = (FRAME_HOOK_WORD, A.b(FRAME_HOOK, at), 'ESUI: window frame drawn over the translucent fill')
    return out


# ---------------------------------------------------------------- ported screens
# BUILD 624: screens beyond the main menu, from ff7nx_esui_ports (generated,
# emulator-verified) laid out as caves by ff7nx_esuicave. Patrick's own
# alignment on top of ESUI's layout (TWEAKS) is applied over the port words:
#   load: the slot avatars centred in the slot's left area (ESUI x 0x29 -> 0x2B,
#         y 0x13 -> 0x16); the Time/Gil values right-aligned with the same gap
#         as the labels' left gap (hours/colon/minutes/gil x +9).
TWEAKS = {
    # BUILD 669: the Item menu's list centred in its panel (between the panel's
    # left border and the scroll bar): names, colons and quantities 19 units
    # left (ITEM_LIST_DX; the finger moves with them, SITE_DELTA)
    'menus': {
        0xE1573C: 0x52802C5B,     # mov w27, #0x162 (names x; ESUI 0x175)
        0xE15EC8: 0x52804228,     # mov w8, #0x211  (colon x; ESUI 0x224)
        0xE15AD8: 0x5280427C,     # mov w28, #0x213 (quantity x; ESUI 0x226)
    },
    # BUILD 634: the shop's second Buy/Sell/Exit finger (drawn while choosing a
    # quantity, state 6) runs the port's English path, which kept the stock
    # step 0x32 and offset -0x20 (ESUI: 0x2B, -0x1A as on the first finger)
    # BUILD 801: the HD finger is 25 units wide, wider than the gap ESUI leaves
    # between its shop words, so on the second/third option it covered the
    # word before it ("Sell" over "Buy", "Materia" over "Item"). Both grids are
    # now 0x42: the finger clears the word before by the gap it keeps to its own.
    'shop': {
        0xE32108: 0x52800849,     # mov w9, #0x42 (634: 0x2b)
        0xE322A4: 0x51006916,     # sub w22, w8, #0x1a
        0xE2E12C: 0x52800849,     # mov w9, #0x42 (first Buy/Sell/Exit finger; ESUI 0x2b)
        # BUILD 801: the Item/Materia finger. ESUI's x86 is bx - 8 + 0x2E*i; the
        # port kept the stock bx - 0x16 + 0x43*i and fitted the store as a value
        # map that only knew option 0, so "Materia" got the stock x. Now
        # bx - 8 + 0x42*i (English path; STORE_OVERRIDE keeps the computed x)
        0xE28E1C: 0x52800849,     # mov w9, #0x42 (stock 0x43)
        0xE31ECC: 0x51002114,     # sub w20, w8, #0x8 (stock 0x16)
        # BUILD 637: the sell list's finger (and the ghost finger left on the
        # item while choosing a quantity) steps with ESUI's rows: 0x24 -> 0x18
        # (71BE4D / 71BE98); the port shares one mul for both and kept 0x24
        0xE2D2A4: 0x52800309,     # mov w9, #0x18
    },
    'load': {
        # BUILD 639: the three portraits' white squares centred in the slot's
        # left box (hardware photo 10-11: box 167..677 x 289..480 px, squares
        # 237..609 x 340..434 -> 1 px right, 2.5 px low)
        0xE3FD14: 0x1100511B,     # avatar y 0x14 (628: 0x16)
        0xE3FD44: 0x1100A91B,     # avatar x 0x2a (628: 0x2b)
        # Time and Gil end 10 px (screen) inside the box's right border, the
        # gap the labels keep on the left (BUILD 626, measured on hardware)
        0xE3FF34: 0x1101E91A,     # colon x 0x7a
        0xE40030: 0x11016D1A,     # hours x 0x5b
        0xE4012C: 0x11020919,     # minutes x 0x82
        0xE4020C: 0x1100AD19,     # gil x 0x2b (ESUI 0x22)
        # Level value a little right of ESUI's (the label keeps ESUI's y 0x32)
        0xE3FE98: 0x1105AD1A,     # level value x 0x16b (stock 0x168)
        # BUILD 627: the save-file grid's cursor steps with the text columns
        # (width('Save N') + 0x14 = 93 units here, measured; ESUI's 0x60 drifted right)
        0xE44734: 0x52800BA9,     # mov w9, #0x5d (English column step; 628: 94 still gained 1.75 px a column)
    },
}


# Our own changes to ported screens that are calls, not words: {screen: {fn:
# {ARM site: (callee x86, transform)}}} merged over the verified port.
# BUILD 801: the full-size words on the finger's 0x42 grid; the small-window
# path (6FAB2F / 6F0D7D, finger step 0x21) keeps 628's grid. "Item" / "Materia":
# the port's +14 (stock x 0x14 -> ESUI 0x22) is folded into dx.
_SHOP_WORDS = {-1: ('split', ((0, 0x922D00), (0x42, 0x922D04), (0x84, 0x922D09)), 5)}
_SHOP_WORDS_SMALL = {-1: ('split', ((0, 0x922D00), (0x2B, 0x922D04), (0x56, 0x922D09)), 5)}
_SHOP_KINDS = {-1: ('split', ((14, 0x922D78), (14 + 0x42, 0x922D7E)), 5)}
_SHOP_KINDS_SMALL = {-1: ('split', ((0, 0x922D78), (0x21, 0x922D7E)), 5)}
SITE_TWEAKS = {
    'shop': {0x71AAA3: {0xE32228: (0x6F5B03, _SHOP_WORDS), 0xE3239C: (0x6F5B03, _SHOP_WORDS),
                        0xE289D0: (0x6FAB2F, _SHOP_WORDS_SMALL), 0xE2865C: (0x6FAB2F, _SHOP_WORDS_SMALL),
                        0xE31FD0: (0x6F5B03, _SHOP_KINDS), 0xE28464: (0x6FAB2F, _SHOP_KINDS_SMALL)}},
}


# Patrick's alignment pass (BUILD 629): pushes of the port's own draw calls
# shifted in place, {screen: {ARM store pc: transform}}. Measured with the
# ink of the glyphs (capital-A height for centring, baselines for label /
# value pairs) from the ARM draw list of the built module.
STORE_TWEAKS = {
    # main menu: the Next Level / Limit Level block centred on the stats block
    # (name ink top .. MP bar bottom, centre 116; the block's centre was 122.75)
    'main': {pc: ('add', -7) for pc in (0xD033E8, 0xD03660, 0xD03770, 0xD03878,
                                        0xD03940, 0xD039E8, 0xD03B04)},
}


# Patrick's alignment pass on the ported screens (BUILD 629): {screen: {fn:
# {ARM call site: (callee x86, {stack arg: units})}}}, ADDED to whatever the
# verified port does with that argument (or a plain shift where it does
# nothing), so it holds for every ESUI variant of the function. Units are the
# game's 640x480 ones (1.5 px at 720p); measured on Patrick's photos with the
# glyph ink -- capital-A height for centring, outlined digit bottoms for
# label / value baselines.
SITE_DELTA = {
    'shop': {
        # BUILD 634: the A / D comparison block centred in the bottom panel
        # (6 px up; the character icons stay)
        0x719E90: {**{site: (0x6F5B03, {1: -4}) for site in (0xE2359C, 0xE23640)},
                   **{site: (0x6F9739, {1: -4}) for site in (0xE23710, 0xE2389C, 0xE23A64, 0xE23BF4)},
                   **{site: (0x6F5C0C, {1: -4}) for site in (0xE237B8, 0xE23B10)}},
    },
    'menus': {
        # BUILD 634 cursor sweep: the Config menu's first finger kept the stock
        # x 6 where ESUI has 0x12 (the other site was fitted, this one never ran)
        0x6C2025: {0xCA1B84: (0x6EB3B8, {0: 12})},
        # BUILD 631: 6C6B30 is the gil / items screen only (the EXP screen is
        # 6C7B54), measured on Patrick's photos against the EXP screen
        0x6C6B30: {
            # "Gained gil." / "Gained gil and item(s)." at "Gained EXP and AP."'s
            # place (x +3; y as ESUI)
            0xCEF494: (0x6F5B03, {0: 3}), 0xCEEDC0: (0x6F5B03, {0: 3}),
            # "Gained gil" / "Gil" start where "EXP" / "AP" do, centred like them
            0xCEEBF8: (0x6F5B03, {0: 4, 1: 1}), 0xCEECC4: (0x6F5B03, {0: 24, 1: 1}),
            # the items you take: names on the quantities' baseline (both columns).
            # BUILD 636: 630's -5 left them 8 px above the quantity on hardware
            # (photo 10-11: caps 277..295, "1" 287..303), so 0 (the port's own y)
            0xCEF23C: (0x6F5B03, {1: 0}), 0xCEF39C: (0x6F5B03, {1: 0}),
            # the small G's bottom-aligned with their numbers, like the P's
            0xCEE2C4: (0x6F7BFB, {1: 1}), 0xCEE44C: (0x6F7BFB, {1: 1}),
            # BUILD 633: "Take everything" / "Item" as far below the panel's
            # top as "Exit" sits above its bottom (their cursor: DATA_DELTA);
            # the gil numbers on their labels' baseline
            0xCEEE90: (0x6F5B03, {1: -7}), 0xCEEF5C: (0x6F5B03, {1: -7}),
            0xCEE368: (0x6F9739, {1: 1}), 0xCEE4E8: (0x6F9739, {1: 1}),
        },
        # BUILD 630, measured again on Patrick's photos of 629 (the menus were
        # stock in 628's photos, so 629's first pass moved from the wrong place)
        # EXP / AP character panels: "EXP:" on its value's baseline; the EXP P
        # bottom-aligned with its number (next level's already is)
        0x6C7B54: {0xCF4A54: (0x6F5B03, {1: -1})},
        # Status: the thirteen stat values on their labels' baseline
        0x704D34: {site: (0x6F9739, {1: 1}) for site in (
            0xDC9328, 0xDC9410, 0xDC94F8, 0xDC95E0, 0xDC96CC, 0xDC97B4,
            0xDC9CDC, 0xDC9DA8, 0xDC9E74, 0xDC9F40, 0xDCA00C, 0xDCA0D8, 0xDCA1A4)},
        # Status: "EXP:", its points and its P on one baseline (next level's
        # are already); the Limit level value a space from its label
        0x7054EC: {0xDCA6CC: (0x6F5B03, {1: 2}), 0xDCAB04: (0x6F9739, {1: 2}),
                   0xDCA960: (0x6F7BFB, {1: 1}), 0xDCABC4: (0x6F9739, {1: 1}),
                   0xDCAE04: (0x6F9739, {0: 8})},
        # Item: the three portraits centred between the panel's left edge and
        # the names (ESUI's top row already sits level with "Item")
        0x715105: {0xE14C60: (0x6E6C5B, {0: -8}),
                   # BUILD 669: the Use / Arrange / Key Items finger at ESUI's
                   # y 0x11 (the port's own base left it at 14 in every state
                   # but Customize: 3 units, ~4 px, above its text's top)
                   **{site: (0x6EB3B8, {1: 3}) for site in (
                       0xE13EA8, 0xE140E0, 0xE14358, 0xE14538, 0xE147C0)},
                   # BUILD 669: the list's fingers (the item, the ghost one kept
                   # on it while choosing a target / Customize) move with the
                   # centred list
                   **{site: (0x6EB3B8, {0: -19}) for site in (
                       0xE13B74, 0xE143D8, 0xE15518, 0xE15598)}},
        # Equip: the seven stat labels down onto their values' baseline
        0x707891: {0xDD84A0: (0x6F5B03, {1: 2})},
        # Materia: Check / Arrange centred on their slot rows; the materia's
        # icon and name top-aligned with its stars
        0x70CF0B: {0xDF23D4: (0x6F5B03, {1: 1})},
        0x70B092: {0xDE8DBC: (0x6F5B03, {1: -5}), 0xDE8F18: (0x6F7BFB, {1: -5}),
                   0xDE9830: (0x6F7BFB, {1: -2})},          # BUILD 632: stars centred on the name
        # Magic / Summon / E.Skill: the finger as high on its row as in the
        # other menus (it sat 5 px lower)
        0x710DFA: {**{site: (0x6EB3B8, {1: -3}) for site in (
            0xE025EC, 0xE03698, 0xE0484C, 0xE08B50, 0xE092F8)},
                   # BUILD 631: "Added-Ability" and "Nothing." start where its
                   # entries ("All") do
                   0xE0955C: (0x6F5B03, {0: 22}), 0xE0A000: (0x6F5B03, {0: -8}),
                   # BUILD 632: the same on Summon (0x921100 = 3) and E.Skill (4)
                   0xE04B0C: (0x6F5B03, {0: 22}), 0xE06288: (0x6F5B03, {0: 3}),
                   0xE028AC: (0x6F5B03, {0: 12}), 0xE029C4: (0x6F5B03, {0: -8})},
        # Magic menu's character panel: portrait and stats centred in the box's
        # height, the portrait centred between the box's left edge and the text
        0x7145CA: {0xE0DDA4: (0x6C62A2, {1: -6}), 0xE0DE18: (0x6E6C5B, {0: -2, 1: -6})},
    },
}


# BUILD 669: one value of a call argument remapped after the site's '+d'
# ({screen: {fn: {ARM site: (callee x86, {arg: ((final value, new value),
# ...)})}}}): "Arrange" 16 units left so its gaps to "Use" and "Key Items"
# match (ink, Patrick's photo 10-13: 94 px vs 45 px), with its finger (x 108,
# Customize 106).
ARRANGE_DX = -16
_ARR = ((150, 150 + ARRANGE_DX),)
_ARR_HAND = ((108, 108 + ARRANGE_DX), (106, 106 + ARRANGE_DX))
SITE_MAP = {
    'menus': {
        0x715105: {0xE14D98: (0x6F5B03, {0: _ARR}),
                   **{site: (0x6EB3B8, {0: _ARR_HAND}) for site in (
                       0xE13EA8, 0xE140E0, 0xE1421C, 0xE14358, 0xE14538, 0xE147C0)}},
    },
}

# BUILD 669 (retired in 669b): the viewport restore. On hardware the gap kept
# the ghost with it, so the frame clear is not the viewport's: the menu does
# not clear colour at all (stock boxes cover the 4:3 picture; FFNx clears
# every frame on PC). Depth is cleared (a moved finger never stays on a box).
CALL_HOOKS = {}

# BUILD 669b: a black backdrop under every menu screen. The menu never clears
# colour (the stock boxes cover the whole 4:3 picture; on PC FFNx clears every
# frame), so ESUI's gaps between boxes -- black only because nothing was drawn
# there yet -- kept the last thing drawn over them (the Item menu's Arrange
# window). One opaque black quad, the game's own window-fill vertex format, is
# queued in the window-fill object each frame by the menu loop (x86 6CB56A,
# ARM d05048: after 6C9808, before the screen's draw function is called) at a
# far z: every box, text, finger and window (z 0.001..0.3) draws over it. What
# shows is unchanged -- the gaps were meant to be black and now stay black.
# Guest eax (6C9808's result, read next) and ecx/edx are kept.
# {screen: {fn: [(ARM site, its word, rects, z, colour)]}}.
BACKDROP = {
    'menus': {
        0x6CB56A: [(0xD05048, 0x294226E8, ((-160, -160, 800, 640),), 0.9999, 0xFF000000)],
    },
    # BUILD 836: the shop. It is not one of the menu loop's screens (its
    # draw, 71AAA3, is called by its own loop 71FF95, not through the menu
    # table at 0x91AB98), so it never got the 669b backdrop. With nothing
    # clearing colour, a window that slides in from the side -- the Sell
    # "How many" box -- left every position it passed through in the 16:9
    # margins. Same quad, same depth, queued just before the shop's draw
    # call (x86 72000F..720019: arg pushed, return slot next; ARM E3D61C is
    # the `ldr w8, [x23, #0x10]` that starts the return-slot push).
    'shop': {
        0x71FF95: [(0xE3D61C, 0xB94012E8, ((-160, -160, 800, 640),), 0.9999, 0xFF000000)],
    },
}
ITEM_LIST_DX = -19


def _shift(f, d):
    k = f[0]
    if k in ('add', 'const'):
        return (k, f[1] + d)
    if k in ('affd', 'aff'):
        return f[:4] + (f[4] + d,)
    if k == 'map':
        return (k, tuple((a, b + d) for a, b in f[1]))
    raise ValueError('cannot shift a %r transform' % (k,))


# BUILD 635: the battle's end fade. 6CF5C5 lays a black quad with the fade's
# alpha ([0xBFB2E8], 0 -> 0xFF over 16 frames) on the menu area (y 332..480),
# which is how the game fades its 2D UI with the 3D scene. ESUI (Battle View
# Optimised) flattens it to y 480 and Transparency2's cave hides the boxes
# (0x91C343 = 2) and ends transparency (0xDC3CD8 = 0) on the fade's first
# frame, so the UI vanished at once. Now the quad covers the whole screen (the
# boxes sit over the 3D view) and ESUI's flips wait until the fade is all but
# black.
# BUILD 636: on hardware the quad at 0..640 x 0..480 left the widescreen sides
# and the bottom row (px 667..720) uncovered, so it now overshoots every edge;
# the renderer clips it to the screen.
FADE_FN = 0x6CF5C5
_F = lambda v: struct.unpack('<I', struct.pack('<f', v))[0]           # noqa: E731
FADE_LEFT, FADE_RIGHT, FADE_TOP, FADE_BOTTOM = _F(-160.0), _F(800.0), _F(-160.0), _F(640.0)
FADE_QUAD = {                                # the ARM stores of the quad's x and y, vertex by vertex
    0xD1A9E4: FADE_LEFT, 0xD1AA08: FADE_TOP,          # 0: (0, 332)
    0xD1AAF8: FADE_LEFT, 0xD1AB1C: FADE_BOTTOM,       # 1: (0, 480)
    0xD1AC08: FADE_RIGHT, 0xD1AC28: FADE_TOP,         # 2: (640, 332)
    0xD1AD10: FADE_RIGHT, 0xD1AD30: FADE_BOTTOM,      # 3: (640, 480)
}
FADE_HOOK = 0xD1AC2C                         # cave 0x9144D7's flag stores
FADE_ALPHA = 0xBFB2E8
FADE_DONE = 0xF0                             # the ramp's last step before 0xFF


def _battle_fade(port):
    port = dict(port)
    sc = dict(port.get('store_const', []))
    sc.update(FADE_QUAD)
    port['store_const'] = sorted(sc.items())
    port['hooks'] = [(va, ([('skip_lt8', FADE_ALPHA, FADE_DONE)] + list(ops)
                           if va == FADE_HOOK and not any(o[0] == 'skip_lt8' for o in ops)
                           else ops))
                     for va, ops in port.get('hooks', [])]
    return port


# BUILD 637: stores whose fitted transform is replaced, {screen: {fn: {ARM
# store pc: transform}}}. The sell list's finger y (x86 71BE4B / 71BE96, one
# ARM path) was fitted as a value map on a few rows only, so from the fourth
# row on the finger ran 12 units a row further down than ESUI's rows and left
# the screen. With the row step at ESUI's 0x18 (TWEAKS 0xE2D2A4) the store
# keeps the computed y (the port's -16 is applied after it) for every row.
# BUILD 801: the Item/Materia finger x (x86 71AB6D) the same way: its map knew
# only option 0 (205 -> 219), so option 1 kept the stock x.
STORE_OVERRIDE = {
    'shop': {0x71AAA3: {0xE2D2C4: ('add', 0), 0xE31EF4: ('add', 0)}},
}


# BUILD 647i: the Limit window's red tint (x86 0x6DF575..0x6DF6C3: a quad
# written straight into a polygon buffer, colour 0x90900000 = alpha 0x90, red
# 0x90), drawn UNDER the window box. With the game's box alpha 0x80 half the
# tint showed through; with ESUI's Transparency Strength (645e, e.g. 0xBF)
# only a quarter does, so the blue box turned the window purple-blue. Same
# alpha, full red: the window's transparency is unchanged (the tint's alpha
# is the game's) and the red comes through about as strongly as before.
# {ARM store pc of a vertex colour}: value.
LIMIT_TINT_FN = 0x6DF40D
LIMIT_TINT = 0x90FF0000
LIMIT_TINT_STORES = (0xD45510, 0xD456E4, 0xD457E8, 0xD459AC)


def _with_deltas(screen, fn, port):
    if screen == 'battle' and fn == FADE_FN:
        port = _battle_fade(port)
    if screen == 'battle' and fn == LIMIT_TINT_FN:
        port = dict(port)
        sc = dict(port.get('store_const', []))
        sc.update({pc: LIMIT_TINT for pc in LIMIT_TINT_STORES})
        port['store_const'] = sorted(sc.items())
    so = STORE_OVERRIDE.get(screen, {}).get(fn)
    if so:
        port = dict(port)
        port['stores'] = {**port.get('stores', {}), **so}
    calls = CALL_HOOKS.get(screen, {}).get(fn)
    if calls:
        port = dict(port)
        port['calls'] = list(port.get('calls', [])) + list(calls)
    bd = BACKDROP.get(screen, {}).get(fn)
    if bd:
        port = dict(port)
        port['backdrop'] = list(port.get('backdrop', [])) + list(bd)
    deltas = SITE_DELTA.get(screen, {}).get(fn)
    maps = SITE_MAP.get(screen, {}).get(fn)
    if not deltas and not maps:
        return port
    port = dict(port)
    port['sites'] = dict(port['sites'])
    for site, (callee, dj) in (deltas or {}).items():
        c, tr, post = port['sites'].get(site, (callee, {}, []))
        if c != callee:
            raise ValueError('SITE_DELTA %X: the port calls %X there, not %X' % (site, c, callee))
        if -1 in tr:
            raise ValueError('SITE_DELTA %X: a split site' % site)
        tr = dict(tr)
        for j, d in dj.items():
            tr[j] = _shift(tr[j], d) if j in tr else ('add', d)
        port['sites'][site] = (c, tr, post)
    for site, (callee, mj) in (maps or {}).items():
        c, tr, post = port['sites'].get(site, (callee, {}, []))
        if c != callee:
            raise ValueError('SITE_MAP %X: the port calls %X there, not %X' % (site, c, callee))
        tr = dict(tr)
        for j, pairs in mj.items():
            f = tr.get(j, ('add', 0))
            if f[0] != 'add':
                raise ValueError('SITE_MAP %X arg %d: a %r transform' % (site, j, f[0]))
            tr[j] = ('addmap', f[1], tuple(pairs))
        port['sites'][site] = (c, tr, post)
    return port


_SCREEN_PORTS = {}


def fn_variant(fs, fe):
    """The ESUI variant of one x86 function: a hash of the bytes the active
    folders' HEXT write inside it (ff7nx_esui_ports keys its ports by it)."""
    import hashlib
    mem = hext_bytes()
    if mem is None:
        return None
    b = sorted((va, x) for va, x in mem.items() if fs <= va < fe)
    return hashlib.sha1(repr(b).encode()).hexdigest()[:10]


def screen_ports(screen, log=lambda *_: None):
    """{fn: port} for a ported screen under the ACTIVE ESUI options, or None
    (the screen stays stock: data and code). BUILD 629: every function has a
    port per ESUI variant of its code, each generated and verified for an
    option set that produces it, so the options in settings.json pick the
    layout. A variant nobody verified keeps the whole screen stock."""
    if CURRENT is None:
        return None
    key = (screen, tuple(CURRENT['folders']))
    if key in _SCREEN_PORTS:
        return _SCREEN_PORTS[key]
    try:
        import ff7nx_esui_ports as PP
    except ImportError:
        return None
    fns = PP.PORTS.get(screen)
    out = None
    if fns and hext_bytes() is not None:
        out, missing = {}, []
        for fn, variants in sorted(fns.items()):
            h = fn_variant(*PP.FN_RANGE[fn])
            if h in variants:
                out[fn] = _with_deltas(screen, fn, variants[h])
            else:
                missing.append('%X' % fn)
        if missing:
            log('! Enhanced Stock UI: %s stays stock -- these ESUI options change '
                '%s in a way no port was verified for' % (screen, ', '.join(missing)))
            out = None
        else:
            # BUILD 631: 710C50 sets the magic lists' cursor/scroll row counts
            # (ESUI: 10); the lists themselves (710DFA) are not ported yet and
            # show the game's 7 rows -- with both, the cursor ran off the
            # bottom and the scroll stopped early. Stock together or ported
            # together.
            if 0x710DFA not in fns:
                out.pop(0x710C50, None)
            # functions ESUI leaves alone but the alignment pass moves
            empty = {'words': {}, 'sites': {}, 'hooks': [], 'replace': [],
                     'skip_calls': [], 'store_const': [], 'stores': {}}
            for fn in (set(SITE_DELTA.get(screen, {})) | set(SITE_MAP.get(screen, {}))
                       | set(CALL_HOOKS.get(screen, {})) | set(BACKDROP.get(screen, {}))):
                if fn not in out:
                    out[fn] = _with_deltas(screen, fn, empty)
    _SCREEN_PORTS[key] = out
    return out


def port_words(src_main, text, log=lambda *_: None):
    """{va: (old, new, label)} for every enabled ported screen, caves in the
    dead body of x86 0x6AF19C. {} when nothing is ported or enabled."""
    try:
        import ff7nx_esui_ports as PP
    except ImportError:
        return {}
    if CURRENT is None:
        return {}
    ported = {s: screen_ports(s, log) for s in screens() if s in PP.PORTS}
    want = [s for s in screens() if ported.get(s) or (s in STORE_TWEAKS and s not in PP.PORTS)]
    if not want:
        return {}
    import nxmap
    import ff7nx_esuicave as EC
    import ff7nx_fieldbg
    m = nxmap.Main(src_main)
    why = ff7nx_fieldbg._liveness(m, EC.DEAD_X86)
    if why:
        raise ValueError('x86 0x%X is not dead in this module: %s' % (EC.DEAD_X86, why))
    lo, hi = m.extent(EC.DEAD_X86)
    at = lo + EC.DEAD_GUARD
    rw = lambda va: struct.unpack_from('<I', text, va)[0]          # noqa: E731
    out = {}
    for screen in want:
        st = STORE_TWEAKS.get(screen)
        if st:
            words, at = EC.build({'stores': st}, rw, m.x86_to_arm, at)
            out.update(words)
        for fn, port in sorted((ported.get(screen) or {}).items()):
            tw = SITE_TWEAKS.get(screen, {}).get(fn)
            if tw:
                port = dict(port)
                port['sites'] = dict(port['sites'])
                for site, (callee, tr) in tw.items():
                    port['sites'][site] = (callee, tr, [])
            words, at = EC.build(port, rw, m.x86_to_arm, at)
            for va, new in words.items():
                out[va] = new
        if ported.get(screen):
            for va, new in TWEAKS.get(screen, {}).items():
                out[va] = new
            # BUILD 645c: the Limit menu's names. ESUI moves their x with its
            # windows (HEXT 0x6DF498, the loop's `push 0xb0`), but the port
            # of 0x6DF40D was generated with no limit in the list, so the
            # loop never ran and the names kept the game's x=176 -- a column
            # right of where ESUI (and FFNx) draws them.
            if screen == 'battle' and LIMIT_NAME_FN in ported.get(screen):
                w = limit_name_word(rw(LIMIT_NAME_ARM))
                if w is not None:
                    out[LIMIT_NAME_ARM] = w
                # BUILD 684: and their row step. ESUI's 03-Battle sets the
                # loop's `imul eax,eax,0x1e` to 0x18 (HEXT 0x6DF490, "limit
                # box text spacing") to match the cursor's 0x18 (0x6CF84E,
                # which IS carried). Same blind spot: the names kept 30 px
                # rows under a 24 px cursor, drifting 6 px per row.
                w = limit_step_word(rw(LIMIT_STEP_ARM))
                if w is not None:
                    out[LIMIT_STEP_ARM] = w
        log('  %s: %d function(s) ported' % (screen, len(ported.get(screen) or {})))
    # BUILD 645e: "Transparency Strength". ESUI's Opacity folders set one byte,
    # the alpha 0x6E6C30 gives semi-transparent boxes (HEXT 0x6E6C53, stock
    # 0x80). Nothing ported it, so every choice drew at the stock 0x80.
    w = opacity_word(rw(OPACITY_ARM))
    if w is not None:
        out[OPACITY_ARM] = w
    if at > hi - 0x100:
        raise ValueError('ported screens need %d bytes of cave, the dead body has %d'
                         % (at - lo, hi - lo))
    return {va: (rw(va), new, 'ESUI port') for va, new in out.items()}


# BUILD 645c: see port_words.
LIMIT_NAME_FN = 0x6DF40D
LIMIT_NAME_HEXT = 0x6DF498          # imm32 of x86 `push 0xb0` (the name's x)
LIMIT_NAME_ARM = 0xD44E48           # mov w27, #0xb0 (the same x, ARM)
LIMIT_NAME_STOCK = 0x5280161B


# BUILD 684: see port_words.
LIMIT_STEP_HEXT = 0x6DF490          # imm8 of x86 `imul eax, eax, 0x1e`
LIMIT_STEP_ARM = 0xD44E44           # mov w26, #0x1e (the loop's multiplier)
LIMIT_STEP_STOCK = 0x321F0FFA


def limit_step_word(cur):
    """The ARM word that gives the Limit names ESUI's row step, or None."""
    mem = hext_bytes()
    if cur != LIMIT_STEP_STOCK or not mem or LIMIT_STEP_HEXT not in mem:
        return None
    step = mem[LIMIT_STEP_HEXT]
    if step >= 0x80:                # imul's imm8 is signed; never negative here
        return None
    return 0x52800000 | (step << 5) | 26            # movz w26, #step


OPACITY_HEXT = 0x6E6C53             # imm8 of the box alpha (x86 0x6E6C30)
OPACITY_ARM = 0xD8588C              # mov w8, #0x80 (the same alpha, ARM)
OPACITY_STOCK = 0x321903E8


def opacity_word(cur):
    """The ARM word that gives the boxes ESUI's alpha, or None."""
    mem = hext_bytes()
    if cur != OPACITY_STOCK or not mem or OPACITY_HEXT not in mem:
        return None
    return 0x52800000 | (mem[OPACITY_HEXT] << 5) | 8      # movz w8, #alpha


def limit_name_word(cur):
    """The ARM word that gives the Limit names ESUI's x, or None."""
    mem = hext_bytes()
    if cur != LIMIT_NAME_STOCK or not mem or LIMIT_NAME_HEXT not in mem:
        return None
    x = int.from_bytes(bytes(mem.get(LIMIT_NAME_HEXT + i, 0) for i in range(4)),
                       'little', signed=True)
    if 0 <= x < 0x10000:
        return 0x52800000 | (x << 5) | 27            # movz w27, #x
    if -0x10000 <= x < 0:
        return 0x12800000 | ((~x & 0xFFFF) << 5) | 27  # movn w27, #~x
    return None


# BUILD 638: field dialog choices (shop prize lists, "Try it / Not
# interested", every ASK). The field code stays stock, but with ESUI's fonts
# the finger sat a little high on its line (hardware photos 10-11: finger
# centre 1 px above the text's, where every menu has it 3 px below). x86
# 0x63138D: y = line * 16 + 6 (ESUI's own field folders use 5 or 8 here);
# the field is drawn at 3 px per unit on the Switch, so 7 puts it 2 px below.
FIELD_WORDS = {
    0x972868: (0x321F07E9, 0x528000E9),      # orr w9, wzr, #6 -> mov w9, #7 (bfi w9, line, #4)
}


# BUILD 906: "Field Dialog Box Transparency" (fdb). Both choices other than
# Stock are .text HEXT, so until now every choice drew the stock opaque box
# (and Transparency Strength, ported in 645e, only acts on the translucent
# path, which was never taken). x86 0x6E97E0 draws the field dialog's box; its
# only callers are the field dialog renderer 0x6EBF2C's two calls.
#   Semi - Default (Field/FieldSDB): 6EB022 `je 0x6EB1EF` -> 6 x NOP. The box
#     takes its translucent path whatever [0xDC3CD8] (the battle's
#     transparency flag) says. ARM: the `cbz w8` on that flag.
#   No Boxes (Field/FieldNDB): 6EC3FF / 6EC454 `call 0x6E97E0` -> 5 x NOP,
#     text only. ARM: both calls are ONE `bl` (the recompiler merged the
#     identical tails). The ARM callee pops the emulated return slot itself
#     (esp += 4 before `ret`, measured), so removing the `bl` alone would leave
#     esp 4 low; the caller's `add esp, 8` becomes `add esp, 0xC` instead.
# Applied from the bytes the ACTIVE folders' HEXT write, so the option picks
# exactly what 7th Heaven applies on PC.
ARM_NOP = 0xD503201F
FDB_SEMI_HEXT = ((0x6EB022, 6),)
FDB_SEMI_WORDS = {
    0xD91B14: (0x34004A88, ARM_NOP),          # cbz w8, #0xd92464 (je 0x6EB1EF)
}
FDB_NONE_HEXT = ((0x6EC3FF, 5), (0x6EC454, 5))
FDB_NONE_WORDS = {
    0xD991CC: (0x97FFC349, ARM_NOP),          # bl 0xd89ef0 (call 0x6E97E0)
    0xD991D4: (0x11002108, 0x11003108),       # add w8, w8, #8 -> #0xc (esp)
}


def _hext_nops(mem, spans):
    return bool(mem) and all(mem.get(va + k) == 0x90
                             for va, n in spans for k in range(n))


def fdb_words():
    """{arm va: (old, new)} for the active Field Dialog Box Transparency
    choice; {} for Stock (or with ESUI off / its HEXT unreadable)."""
    if CURRENT is None:
        return {}
    mem = hext_bytes()
    out = {}
    if _hext_nops(mem, FDB_SEMI_HEXT):
        out.update(FDB_SEMI_WORDS)
    if _hext_nops(mem, FDB_NONE_HEXT):
        out.update(FDB_NONE_WORDS)
    return out


def field_words(text):
    """{va: (old, new, label)} for the field tweaks, under ESUI only."""
    if CURRENT is None:
        return {}
    out = {}
    for va, (old, new) in FIELD_WORDS.items():
        cur = struct.unpack_from('<I', text, va)[0]
        if cur not in (old, new):
            raise ValueError('field +0x%X holds %08X, not the stock %08X' % (va, cur, old))
        out[va] = (old, new, 'ESUI field')
    for va, (old, new) in fdb_words().items():
        cur = struct.unpack_from('<I', text, va)[0]
        if cur not in (old, new):
            raise ValueError('field dialog box +0x%X holds %08X, not the stock '
                             '%08X' % (va, cur, old))
        out[va] = (old, new, 'ESUI field dialog box')
    return out


def apply_to_nso(src, dest, log=lambda *_: None):
    import nso_patcher
    try:
        nso = nso_patcher.read_nso(Path(src))
        text = next(g.data for g in nso.segments if g.name == '.text')
        words = module_words(text)
        for va, w in list(port_words(src, text, log).items()) + list(field_words(text).items()):
            if va in words and words[va][1] != w[1]:
                raise ValueError('+0x%X claimed by the main menu and a ported screen' % va)
            words[va] = w
        if not words:
            return False
        # A rerun on this pass's own output: words already set are skipped.
        def word(va):
            seg, off = nso_patcher.segment_for_va(nso, va, 4)
            return struct.unpack_from('<I', seg.data, off)[0]
        done = {va for va, (old, new, _l) in words.items()
                if word(va) == new != old}
        if done and len(done) == len(words):
            log('  all %d words already in place' % len(words))
            data = open(src, 'rb').read()
            os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
            with open(dest, 'wb') as f:
                f.write(data)
            return True
        if done:
            raise ValueError('%d of %d words are already ESUI and the rest are '
                             'not -- a half-patched module' % (len(done), len(words)))
        if calendar_owned(text):
            log('  the Echo-S calendar owns the Time/Gil box (its ESUI '
                'profile); %d of its words are left to it'
                % len(calendar_owned(text) & {w[0] for w in _sets()['code']}))
        applied = nso_patcher.apply_spec(nso, {
            'name': 'Enhanced Stock UI (%s)' % ', '.join(screens()),
            'patches': [{'name': label, 'va': va, 'expect': _hex(old),
                         'set': _hex(new)}
                        for va, (old, new, label) in sorted(words.items())],
        })
        data = nso_patcher.rebuild(nso)
    except Exception as exc:                                  # noqa: BLE001
        log('! Enhanced Stock UI: %s' % exc)
        log('  nothing was written; the module is unchanged')
        return False
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    with open(dest, 'wb') as f:
        f.write(data)
    log('  %d words in exefs/main' % len(applied))
    return True


# ---------------------------------------------------------------- ff7_en
def patch_exe(data, va_to_offset, log=lambda *_: None):
    """Apply the enabled screens' .data/.rdata patches. Each site must hold
    the stock bytes or already the ESUI ones (a rerun); anything else is
    refused whole."""
    out = bytearray(data)
    todo = []
    for va, old, new, what in _sets()['data']:
        off = va_to_offset(va)
        if off is None and old is None:
            continue                        # ESUI writing the exe's BSS: nothing on file
        if off is None:
            raise ValueError('%#x is not in ff7_en' % va)
        if old is None:                     # ESUI's own byte for the active options: any stock value
            todo.append((off, new))
            continue
        cur = bytes(out[off:off + len(old)])
        if cur == new:
            continue
        if cur != old:
            raise ValueError('%s at %#x: have %s, expected %s'
                             % (what, va, cur.hex(), old.hex()))
        todo.append((off, new))
    for off, new in todo:
        out[off:off + len(new)] = new
    return bytes(out), len(todo)


# ---------------------------------------------------------------- window.bin
def _sections(data):
    out = []
    o = 0
    while o + 6 <= len(data):
        cs, ds, idx = struct.unpack_from('<HHH', data, o)
        if cs == 0:
            break
        blob = data[o + 6:o + 6 + cs]
        raw = zlib.decompress(blob, 31)
        if len(raw) != ds:
            raise ValueError('window.bin section %d: %d bytes, header says %d'
                             % (len(out), len(raw), ds))
        out.append([idx, raw, data[o:o + 6 + cs]])
        o += 6 + cs
    return out, data[o:]


def _gzip(raw):
    c = zlib.compressobj(9, zlib.DEFLATED, 31)
    return c.compress(raw) + c.flush()


def patch_window_bin(data, table=None):
    """(new bytes, changed?) -- section 3's first 256 bytes become `table`
    (default: 00-Spacing's own WIDTHS)."""
    table = WIDTHS if table is None else table
    if len(table) != 256:
        raise ValueError('width table is %d bytes, not 256' % len(table))
    secs, tail = _sections(data)
    if len(secs) != 3 or len(secs[2][1]) < 256:
        raise ValueError('window.bin: expected three sections, the third '
                         'holding the width table')
    raw = secs[2][1]
    if raw[:256] == table:
        return bytes(data), False
    new = bytes(table) + raw[256:]
    blob = _gzip(new)
    if len(blob) > 0xFFFF:
        raise ValueError('window.bin: width section too large')
    secs[2][2] = struct.pack('<HHH', len(blob), len(new), secs[2][0]) + blob
    return b''.join(s[2] for s in secs) + tail, True


# ---------------------------------------------------------------- widths
SPACING_CAVE = (0x914000, 0x914500)
WIDTH_TABLE = 0x99DDA8


def _find(root, *parts):
    """Case-insensitive path below root."""
    path = root
    for part in parts:
        try:
            hit = next((e for e in os.listdir(path) if e.lower() == part.lower()),
                       None)
        except OSError:
            return None
        if hit is None:
            return None
        path = os.path.join(path, hit)
    return path


def _hext_files(root, folder):
    d = _find(root, *folder.split('/'), 'hext')
    if not d or not os.path.isdir(d):
        return []
    return [os.path.join(d, f) for f in sorted(os.listdir(d))
            if f.lower().endswith(('.txt', '.hext'))]


def widths(log=lambda *_: None):
    """The 256-byte character width table ESUI ends up with: 00-Spacing's
    table, then what its new-game cave writes (the cave is what persists),
    with the cave's immediates as the active option folders patch them
    (Echo-S's `00 - ESUI_Spacing`, the avatar sets' "no mini avatars")."""
    import exe_patch
    if CURRENT is None:
        return WIDTHS
    # BUILD 752: read through _folder_hext (the mod itself, .iro or folder,
    # with a pinned release's edits undone) rather than the extracted cache.
    sp = dict(_folder_hext('EnhancedStock', 'name', ('.txt', '.hext'), False)
              ).get('enhancedstock/hext/00-spacing.txt')
    if sp is None:
        raise ValueError('EnhancedStock/hext/00-Spacing.txt not in the mod')
    mem = dict(sp)
    lo, hi = SPACING_CAVE
    for folder in CURRENT['folders']:
        if folder.lower() == 'enhancedstock':
            continue
        for _ln, d in _folder_hext(folder, 'name', ('.txt', '.hext'), False):
            for va, x in d.items():
                if lo <= va < hi:
                    mem[va] = x
    table = bytearray(mem.get(WIDTH_TABLE + i, 0) for i in range(256))
    stores = 0
    for at in range(lo + 0x10, hi, 0x10):
        if mem.get(at) == 0xC7 and mem.get(at + 1) == 0x05:
            dst = sum(mem.get(at + 2 + i, 0) << (8 * i) for i in range(4))
            for i in range(4):
                if 0 <= dst + i - WIDTH_TABLE < 256:
                    table[dst + i - WIDTH_TABLE] = mem.get(at + 6 + i, 0)
            stores += 1
    if stores < 60:
        raise ValueError('00-Spacing cave: only %d stores found' % stores)
    return bytes(table)


# ---------------------------------------------------------------- textures
TEX_VERSION = b'esui-tex-14'                # 12: BUILD 705 timer, 13: 706 HD timer, 14: 715 no chrome
MENU_ARCHIVE = 'menu_us.lgp'
CONTROLLER_TEXT = ('text/text-xbox', 'text/text-psx', 'text/text-new-psx')
# usfont_a_l cells (256px sheet units) where ESUI's controller text sets
# draw Xbox/PlayStation buttons over ordinary characters. The Switch's
# button glyphs are its own (data/png/buttons.png), so these cells keep the
# game's characters. Measured: Text-XBOX vs Text-PSX palette 0 differ only
# here.
CONTROLLER_CELLS = ((144, 168, 72, 120), (168, 192, 0, 240),
                    (216, 240, 24, 72))
_DDS_RE = None
# The title screen is its own screen (ESUI Start Screen), not this one.
TITLE_SHEETS = ('buster',)


def texture_sources(log=lambda *_: None):
    """{tex entry name: {palette: (folder, iro path)}}, last folder wins."""
    import re
    import iro
    global _DDS_RE
    if CURRENT is None:
        return {}
    if _DDS_RE is None:
        _DDS_RE = re.compile(r'^(.+)_([0-9]{2})\.dds$', re.I)
    ents = iro.list_entries(CURRENT['mod'].path)
    names = [e if isinstance(e, str) else e[0] for e in ents]
    low = {}
    for n in names:
        low.setdefault(n.replace('\\', '/').lower(), n)
    out = {}
    field_art = False
    for folder in CURRENT['folders']:
        # BUILD 623g: Field/FieldESUI's art (btl_win_b_l palette 12, the field
        # countdown timer's digits) is drawn for FieldESUI's own timer code,
        # which is not carried: under the stock timer it samples the wrong
        # part of the cell (digits squashed, a neighbour's hatching showing).
        # The field screen's art comes with the field screen.
        if folder.lower().startswith('field/'):
            field_art = True
            continue
        pre = folder.lower().rstrip('/') + '/menu/'
        for l, n in low.items():
            if not l.startswith(pre):
                continue
            m = _DDS_RE.match(l[len(pre):])
            if not m or '/' in m.group(1) or m.group(1) in TITLE_SHEETS:
                continue
            out.setdefault(m.group(1) + '.tex', {})[int(m.group(2))] = (folder, n)
    # BUILD 705: the timer's HD digits. Field/FieldStock draws them for the
    # game's own timer (ESUI's "stock dialogs" option): the vanilla cells,
    # rows v 0.625 / 0.8125, 42 texels tall -- the timer code this port runs,
    # whichever dialog style is picked, as long as ESUI's field art is on.
    if field_art:
        n = low.get(TIMER_HD.lower())
        if n is not None:
            out.setdefault(TIMER_SHEET, {})[TIMER_PALETTE] = (TIMER_HD_FOLDER, n)
    return out


def _controller_mask(h, w):
    import numpy as np
    m = np.zeros((h, w), bool)
    for y0, y1, x0, x1 in CONTROLLER_CELLS:
        m[y0 * h // 256:y1 * h // 256, x0 * w // 256:x1 * w // 256] = True
    return m


# BUILD 626: a slot is opaque in a palette when most of its texels are, so
# texels that differ in coverage must not share one. Weighted 160 like every
# palette, palette 0's coverage lost to colour: the frame line's opaque black
# rim was clustered with texels clear in palette 0 and came out clear -- the
# line lost its dark sides and the window below showed through them (borders
# crossing at the joins). On the frame sheet palette 0's coverage is
# weighted beyond any colour distance so it never merges (the other sheets
# keep 160: their coverage is better shared across palettes).
FRAME_P0_WEIGHT = 2000.0


FILLER_WEIGHT = 0.1
LONE_SLOTS = 32       # BUILD 645: slots for texels only filler palettes draw


def joint_tex(vanilla, imgs, scale=1, k=255, iters=12, seed=0, p0_weight=160.0, exact=None,
              pal_weight=None, solo=None, lone_slots=None):
    """A multi-palette TEX whose index map serves every palette's picture.

    ESUI (like any FFNx pack) draws DIFFERENT things in different palettes of
    one sheet -- btl_win_b's slot reels only in 11, its stars only in 3..10,
    its digits in all of them -- and a TEX has one index map for all 16.
    ff7nx_ddstex.convert_group derives that map from one reference frame,
    which is right for a cycling animation and loses everything the other
    frames draw elsewhere. Here every texel is described by its colour in
    every palette at once and the 255 index slots are k-means clusters of
    those 16-palette descriptions; slot 0 stays clear in every palette.
    Palette p's colour for a slot is the mean of its members' colour in p,
    clear where most members are clear in p. Layout: vanilla's (same
    palettes, colour key and index size), widened to 256 colours as every
    converted multi-palette TEX in this build already is."""
    import numpy as np
    import ff7nx_ddstex as DT
    import tex
    t = tex.parse(vanilla)
    n_pal, cpp = t['num_palettes'], t['colors_per_palette']
    W, H = t['width'] * scale, t['height'] * scale
    vpal = np.frombuffer(t['palette'], np.uint8).reshape(n_pal, cpp, 4)
    rgb = np.zeros((n_pal, H * W, 3), np.float32)
    on = np.zeros((n_pal, H * W), bool)
    for p in range(n_pal):
        a = DT._resample_area(np.ascontiguousarray(imgs[p]), W, H)
        rgb[p] = a[:, :, :3].reshape(-1, 3)
        on[p] = a[:, :, 3].reshape(-1) >= 128
    any_on = on.any(0)
    # BUILD 628: texels in `exact` (x0, y0, x1, y1, output texels) get slots of
    # their own palette-0 colour -- the window frame's dark / light / dark
    # lines. Clustered with the rest, the bottom edge's reversed gradient was
    # averaged into one flat mid-grey (the bottom border darker than the top).
    ex = np.zeros(H * W, bool)
    ex_lab = None
    if exact is not None:
        x0, y0, x1, y1 = exact
        m2 = np.zeros((H, W), bool)
        m2[y0:y1, x0:x1] = True
        ex = m2.reshape(-1) & on[0]
        cols = np.rint(rgb[0][ex]).astype(np.int32)
        ucol, ex_lab = np.unique(cols, axis=0, return_inverse=True)
        ex_lab = ex_lab.reshape(-1)
        k -= len(ucol)
        any_on = any_on & ~ex
    # BUILD 629: pal_weight scales a palette's say in the clustering. The
    # palettes ESUI does not supply are the game's own art over the whole
    # sheet (btl_win_b 12 and 14: 207k texels each); at full weight they took
    # the slots ESUI's HP digits (7, 13) needed -- the dirty pixels around
    # "HP" and the mark in the middle of the 8.
    pw = np.ones(n_pal, np.float32) if pal_weight is None else np.asarray(pal_weight, np.float32)
    # BUILD 645: ...but only where ESUI draws something. Where no supplied
    # palette is on (btl_win_b's lower half: the field countdown timer's
    # digits, palette 12 alone) the filler palettes ARE the picture; scaled
    # down there their texels all fell within one cluster and the timer
    # came out as a purple block (trains, the reactor, the inn's hours).
    # Those texels get full weight and slots of their own (LONE_SLOTS), so
    # they cannot take the ones ESUI's art needs (the 629 problem).
    supplied = pw >= 1.0
    pwt = np.broadcast_to(pw[None, :], (H * W, n_pal)).copy()
    lone = np.zeros(H * W, bool)
    if supplied.any() and not supplied.all():
        lone = ~on[supplied].any(0)
        pwt[lone] = 1.0
    feat = np.concatenate([(rgb.transpose(1, 0, 2) * on.T[:, :, None]
                            * pwt[:, :, None]).reshape(H * W, -1),
                           on.T.astype(np.float32) * pwt
                           * np.array([p0_weight] + [160.0] * (n_pal - 1), np.float32)], 1)
    rng = np.random.default_rng(seed)

    def d2(A, C):
        # float64 + errstate: Accelerate's matmul (macOS) raises spurious
        # divide/overflow/invalid flags on float32 even for finite inputs.
        with np.errstate(all='ignore'):
            r = (A * A).sum(1)[:, None] - 2.0 * (A @ C.T) + (C * C).sum(1)[None, :]
        r = np.nan_to_num(r, nan=np.inf, posinf=np.inf, neginf=0.0)
        return np.maximum(r, 0.0)

    def kmeans(U, w, k):
        k = min(k, len(U))
        # k-means++ on a weighted sample
        sample = rng.choice(len(U), size=min(len(U), 20000), replace=False,
                            p=w / w.sum())
        S = U[sample]
        C = [S[rng.integers(len(S))]]
        dmin = d2(S, np.array(C))[:, 0]
        for _ in range(1, k):
            pr = np.where(np.isfinite(dmin), np.maximum(dmin, 0), 0.0)
            if pr.sum() <= 0:
                break
            c = S[rng.choice(len(S), p=pr / pr.sum())]
            C.append(c)
            dmin = np.minimum(dmin, d2(S, c[None, :])[:, 0])
        C = np.array(C)
        lab = np.zeros(len(U), np.int64)
        for _ in range(iters):
            for i in range(0, len(U), 8192):
                lab[i:i + 8192] = d2(U[i:i + 8192], C).argmin(1)
            for j in range(len(C)):
                m = lab == j
                if m.any():
                    C[j] = (U[m] * w[m, None]).sum(0) / w[m].sum()
        return lab, len(C)

    def cluster(sel, kk):
        X = feat[sel]
        uniq, inv, cnt = np.unique(X.astype(np.int16), axis=0,
                                   return_inverse=True, return_counts=True)
        lab, n = kmeans(uniq.astype(np.float64), cnt.astype(np.float64), kk)
        return lab[inv.reshape(-1)], n

    # BUILD 705: `solo` = (palette, (x0, y0, x1, y1) output texels, slots): a
    # rectangle only that palette ever draws (btl_win_b's timer cells,
    # palette 12). Its texels are clustered on that palette's colour alone,
    # into slots of their own: what the other palettes would show there is
    # never drawn, so it neither costs them slots nor bends their colours.
    solo_m = np.zeros(H * W, bool)
    if solo is not None:
        sp, (sx0, sy0, sx1, sy1), s_slots = solo
        m2 = np.zeros((H, W), bool)
        m2[sy0:sy1, sx0:sx1] = True
        solo_m = m2.reshape(-1) & on[sp] & ~ex
        any_on = any_on & ~solo_m
        k_all = k
        k -= s_slots
    lone_n = LONE_SLOTS if lone_slots is None else lone_slots
    if solo is not None:
        # the cells were lone texels (no supplied palette draws there): their
        # slots come out of the lone budget, the main clustering keeps its own
        lone_n = max(lone_n - s_slots, 1)
    idx = np.zeros(H * W, np.uint8)
    lone_on = any_on & lone
    if lone_on.sum() >= lone_n * 4 and lone_n < k:
        main_on = any_on & ~lone
        lab_m, n_m = cluster(main_on, k - lone_n)
        lab_l, n_l = cluster(lone_on, lone_n)
        idx[main_on] = (lab_m + 1).astype(np.uint8)
        idx[lone_on] = (lab_l + 1 + n_m).astype(np.uint8)
        nC = n_m + n_l
    else:
        lab, nC = cluster(any_on, k)
        idx[any_on] = (lab + 1).astype(np.uint8)
    C = range(nC)
    if solo_m.any():
        fs = np.concatenate([rgb[sp][solo_m], on[sp][solo_m, None] * 160.0], 1)
        uniq, inv, cnt = np.unique(fs.astype(np.int16), axis=0,
                                   return_inverse=True, return_counts=True)
        # at least its own budget, plus whatever the others left unused
        lab_s, n_s = kmeans(uniq.astype(np.float64), cnt.astype(np.float64),
                            max(s_slots, k_all - nC))
        idx[solo_m] = (lab_s[inv.reshape(-1)] + 1 + nC).astype(np.uint8)
        nC += n_s
        C = range(nC)
    if ex_lab is not None and ex.any():
        idx[ex] = (nC + 1 + ex_lab).astype(np.uint8)
        nC += int(ex_lab.max()) + 1
        C = range(nC)
    out = np.zeros((n_pal, 256, 4), np.uint8)
    for p in range(n_pal):
        nz = vpal[p][:, 3][vpal[p][:, 3] > 0]
        opaque_a = 254 if (len(nz) and (nz == 254).mean() >= 0.5) else 255
        sel = idx > 0
        lab_p = idx[sel].astype(np.int64)
        tot = np.bincount(lab_p, minlength=256).astype(np.float64)
        onp = on[p][sel]
        n_on = np.bincount(lab_p, weights=onp, minlength=256)
        for c in range(3):
            s_ = np.bincount(lab_p, weights=rgb[p][sel][:, c] * onp, minlength=256)
            out[p, :, 2 - c] = np.clip(np.rint(s_ / np.maximum(n_on, 1)), 0, 255)
        out[p, :, 3] = np.where((n_on * 2 > tot) & (tot > 0), opaque_a, 0)
        out[p, 0] = 0
    hdr = bytearray(vanilla[:tex.HEADER_LEN])
    struct.pack_into('<I', hdr, tex.O_WIDTH, W)
    struct.pack_into('<I', hdr, tex.O_HEIGHT, H)
    old_pitch = struct.unpack_from('<I', vanilla, tex.O_PITCH)[0]
    if old_pitch:
        struct.pack_into('<I', hdr, tex.O_PITCH, old_pitch * scale)
    struct.pack_into('<I', hdr, tex.O_COLORS_PER_PAL, 256)
    struct.pack_into('<I', hdr, tex.O_COLORS_PER_PAL2, 256)
    struct.pack_into('<I', hdr, tex.O_PAL_SIZE, n_pal * 256)
    if struct.unpack_from('<I', vanilla, tex.O_COLORKEY)[0] == 0:
        struct.pack_into('<I', hdr, tex.O_COLORKEY, 1)
    data = bytes(hdr) + out.tobytes() + idx.tobytes()
    chk = tex.parse(data)
    if chk is None or chk['num_palettes'] != n_pal or chk['width'] != W:
        raise ValueError('joint TEX does not parse back')
    if scale > 1:
        data = tex.mark_logical_scale(data, scale)
    err = []
    for p in range(n_pal):
        m = on[p] if solo is None or p == sp else on[p] & ~solo_m
        if m.any():
            pr = out[p][idx][:, [2, 1, 0]].astype(np.float32)
            err.append(float(np.abs(pr[m] - rgb[p][m]).mean()))
    note = ('%dx%d -> %dx%d x%d, %d palettes x 256 colours (joint, %d slots), '
            'mean colour error %.1f' % (t['width'], t['height'], W, H, scale,
                                         n_pal, len(C), float(np.mean(err)) if err else 0))
    return data, note


# BUILD 632: the Magic menu's "MPneeded" sprite (btl_win_a, palette 1 -- the
# word is art, not text) gets a real space: "MP" + a space + "needed", scaled
# back uniformly into the art's own width so the sprite's rectangle still holds
# all of it. Coordinates in ESUI's 4x DDS (1024 px), measured: the word spans
# columns 1..317 on rows 180..251, "needed" starts at column 93.
MPNEEDED = {'band': (176, 256), 'x0': 1, 'x1': 318, 'split': 93, 'space': 23}


def _space_mpneeded(img):
    import numpy as np
    from PIL import Image
    s = img.shape[1] // 1024
    if s < 1 or img.shape[1] % 1024:
        return img
    b0, b1 = (v * s for v in MPNEEDED['band'])
    x0, x1, sp, gap = (MPNEEDED[k] * s for k in ('x0', 'x1', 'split', 'space'))
    band = img[b0:b1].astype(np.float32)
    on = band[:, :, 3] > 20
    cols = np.where(on[:, :x1 + 40 * s].any(0))[0]
    if not len(cols) or cols.min() != x0 or cols.max() != x1 - 1:
        return img                                  # not the art this was measured on
    a = band[:, :, 3:4] / 255.0
    pm = np.concatenate([band[:, :, :3] * a, band[:, :, 3:4]], 2)   # premultiplied
    h = b1 - b0
    word = np.zeros((h, (x1 - x0) + gap, 4), np.float32)
    word[:, :sp - x0] = pm[:, x0:sp]
    word[:, sp - x0 + gap:] = pm[:, sp:x1]
    f = (x1 - x0) / word.shape[1]
    nw, nh = x1 - x0, int(round(h * f))
    chans = [np.asarray(Image.fromarray(word[:, :, c]).resize((nw, nh), Image.LANCZOS)) for c in range(4)]
    small = np.stack(chans, 2)
    out = np.zeros_like(pm)
    top = (h - nh) // 2
    out[top:top + nh, x0:x1] = small
    al = np.clip(out[:, :, 3:4], 0, 255)
    rgb = np.where(al > 0, out[:, :, :3] / np.maximum(al / 255.0, 1e-6), 0)
    res = img.copy()
    res[b0:b1, 0:x1] = np.concatenate([np.clip(rgb, 0, 255), al], 2)[:, 0:x1].astype(img.dtype)
    return res


# BUILD 705: the field countdown timer (x86 0x6EB793, and its menu / battle
# twins 0x6DB7AC, 0x6F1xxx) draws its digits from btl_win_b palette 12,
# cells x 64..256, y 160..202 and 208..250 (of 256). The sheet is one index
# map for 16 palettes, but those cells are palette 12's alone: the three
# timer draws are the only palette-12 users the code has, and the cells
# show nothing coherent in any other palette (opaque coloured fields over
# the digits). So they are joint_tex's `solo` rectangle: clustered on
# palette 12 by themselves, into TIMER_SLOTS slots of their own, and the
# other 15 palettes' clustering never sees them.
TIMER_SHEET, TIMER_PALETTE = 'btl_win_b_l.tex', 12
TIMER_CELLS = (64, 160, 256, 250)       # x0, y0, x1, y1 of 256
TIMER_SLOTS = 16       # taken from LONE_SLOTS (the cells were lone texels)
TIMER_HD = 'Field/FieldStock/Menu/btl_win_b_l_12.dds'
TIMER_HD_FOLDER = 'Field/FieldStock'


TIMER_MAX_DRIFT = 0.25                  # mean colour change allowed outside the cells


def sheet_drift(a, b, cells):
    """Largest mean colour change (premultiplied RGB, 0..255) any palette of
    two joint TEXs shows outside `cells` (x0, y0, x1, y1 output texels)."""
    import numpy as np
    import tex
    ta, tb = tex.parse(a), tex.parse(b)
    w, h, n = ta['width'], ta['height'], ta['num_palettes']
    keep = np.ones((h, w), bool)
    x0, y0, x1, y1 = cells
    keep[y0:y1, x0:x1] = False
    out = 0.0
    pa = np.frombuffer(ta['palette'], np.uint8).reshape(n, -1, 4).astype(np.float32)
    pb = np.frombuffer(tb['palette'], np.uint8).reshape(n, -1, 4).astype(np.float32)
    ia = np.frombuffer(ta['pixels'], np.uint8).reshape(h, w)[keep]
    ib = np.frombuffer(tb['pixels'], np.uint8).reshape(h, w)[keep]
    for p in range(n):
        ca, cb = pa[p][ia], pb[p][ib]
        ca = ca[:, :3] * (ca[:, 3:] / 255.0)
        cb = cb[:, :3] * (cb[:, 3:] / 255.0)
        out = max(out, float(np.abs(ca - cb).mean()))
    return out


# BUILD 715 (user, 10-16: "remove the grey crap behind the numbers so the
# numbers are drawn on clean black"): ESUI draws a chrome "unlit segment"
# behind each digit. It is exactly neutral (R = G = B, measured: every
# non-magenta texel of the cells), the digits are magenta (min(R, B) - G
# >= 24 everywhere inside a stroke, 70 at the white-hot core). Each texel
# keeps min(1, (min(R, B) - G) / TIMER_LIT) of its colour: the chrome goes
# to black, the strokes stay, their glow fades out over the black. Only the
# two digit rows; the strip between them is left as it was.
TIMER_ROWS = ((160, 202), (208, 250))   # of 256, inside TIMER_CELLS
TIMER_LIT = 24.0
TIMER_KEEP_CHROME_ENV = 'SEVENTH_NX_TIMER_CHROME'


def timer_unlit_off(img):
    """The timer's digit rows with ESUI's neutral chrome segments removed."""
    import numpy as np
    if os.environ.get(TIMER_KEEP_CHROME_ENV, '').strip() == '1':
        return img
    out = img.copy()
    h, w = out.shape[:2]
    x0, x1 = TIMER_CELLS[0] * w // 256, TIMER_CELLS[2] * w // 256
    for r0, r1 in TIMER_ROWS:
        y0, y1 = r0 * h // 256, r1 * h // 256
        c = out[y0:y1, x0:x1]
        f = c[:, :, :3].astype(np.float32)
        lit = np.minimum(f[:, :, 0], f[:, :, 2]) - f[:, :, 1]
        k = np.clip(lit / TIMER_LIT, 0.0, 1.0)
        c[:, :, :3] = np.round(f * k[:, :, None]).astype(out.dtype)
    return out


def timer_hd(art, van):
    """FieldStock's sheet holds only the timer's cells: inside TIMER_CELLS
    its art, everywhere else palette 12 keeps the game's own texels."""
    out = van.copy()
    if art.shape != van.shape:
        return out
    h, w = out.shape[:2]
    x0, y0, x1, y1 = (v * (w if i % 2 == 0 else h) // 256
                      for i, v in enumerate(TIMER_CELLS))
    out[y0:y1, x0:x1] = art[y0:y1, x0:x1]
    return timer_unlit_off(out)


def timer_digits(img):
    """Without ESUI's field art: palette 12 with the grey hatching (the
    other palettes' art packed into the same texels) inside the timer's
    cells turned black -- only the magenta digits stay, on the dark box."""
    import numpy as np
    out = img.copy()
    h, w = out.shape[:2]
    x0, y0, x1, y1 = (v * (w if i % 2 == 0 else h) // 256
                      for i, v in enumerate(TIMER_CELLS))
    c = out[y0:y1, x0:x1]
    f = c[:, :, :3].astype(int)
    grey = (f[:, :, 0] + f[:, :, 2]) // 2 - f[:, :, 1] < 40
    c[grey, :3] = 0
    return out


def build_texture(name, vanilla, srcs, scale, log=lambda *_: None):
    """One menu TEX from its ESUI DDS set. Missing palettes: the game's own
    (font sheets: ESUI's shape in the game's colours, as SYW minigames do)."""
    import numpy as np
    import iro
    import ff7nx_ddstex as DT
    import tex
    t = tex.parse(vanilla)
    n_pal = t['num_palettes']
    imgs = {}
    template = vanilla
    for p, (folder, rel) in srcs.items():
        if p < n_pal:
            imgs[p] = DT._decode(iro.read_one(CURRENT['mod'].path, rel))[0].copy()
            if name == 'btl_win_a_l.tex' and p == 1:
                imgs[p] = _space_mpneeded(imgs[p])
    if not imgs:
        return None, 'no palette this TEX has'
    ref_p = 0 if 0 in imgs else min(imgs)
    ref = imgs[ref_p]
    H, W = ref.shape[:2]
    font = name.startswith('usfont')
    supplied = set(imgs)
    for p in range(n_pal):
        if p not in imgs:
            imgs[p] = (DT.recolour_palette(vanilla, ref, p, ref_palette=ref_p)
                       if font else DT.vanilla_palette_rgba(vanilla, p, W, H))
    solo = None
    if name == TIMER_SHEET and TIMER_PALETTE in imgs:
        van12 = DT.vanilla_palette_rgba(vanilla, TIMER_PALETTE, W, H)
        if srcs.get(TIMER_PALETTE, ('',))[0] == TIMER_HD_FOLDER:
            imgs[TIMER_PALETTE] = timer_hd(imgs[TIMER_PALETTE], van12)
            supplied.discard(TIMER_PALETTE)          # the game's art outside the cells
            x0, y0, x1, y1 = TIMER_CELLS
            sw, sh = t['width'] * scale, t['height'] * scale
            solo = (TIMER_PALETTE, (x0 * sw // 256, y0 * sh // 256,
                                    x1 * sw // 256, y1 * sh // 256), TIMER_SLOTS)
        elif TIMER_PALETTE not in supplied:
            imgs[TIMER_PALETTE] = timer_digits(imgs[TIMER_PALETTE])
    if name == 'usfont_a_l.tex' and any(
            srcs[p][0].lower().startswith(CONTROLLER_TEXT) for p in srcs):
        mask = _controller_mask(H, W)
        for p in range(n_pal):
            imgs[p][mask] = DT.vanilla_palette_rgba(vanilla, p, W, H)[mask]
    # A sheet the game draws opaque (no colour key, every palette entry
    # opaque) whose ESUI art has a real silhouette -- the avatars: FFNx draws
    # the DDS with its alpha, so here index 0 becomes a keyed clear texel
    # rather than the premultiplied black an opaque TEX would show.
    pal_a = np.frombuffer(t['palette'], np.uint8).reshape(-1, 4)[:, 3]
    if (struct.unpack_from('<I', vanilla, tex.O_COLORKEY)[0] == 0
            and pal_a.min() == 255 and DT.alpha_is_meaningful(ref)):
        tm = bytearray(vanilla)
        struct.pack_into('<I', tm, tex.O_COLORKEY, 1)
        template = bytes(tm)
    if name in NATIVE_SIZE_SHEETS and scale > 1 and 0 in imgs:
        imgs[0] = grow_frame_core(imgs[0], scale)
    if n_pal > 1 and not font:
        frame = name in NATIVE_SIZE_SHEETS

        def joint(images, solo_):
            return joint_tex(template, images, scale,
                             p0_weight=FRAME_P0_WEIGHT if frame else 160.0,
                             exact=tuple(v * scale for v in FRAME_REGION) if frame else None,
                             pal_weight=[1.0 if p in supplied else FILLER_WEIGHT
                                         for p in range(n_pal)],
                             solo=solo_)
        if solo is None:
            return joint(imgs, None)
        # BUILD 705: the HD timer only if it costs the rest of the sheet
        # nothing -- every palette outside the cells as without it.
        hd, note = joint(imgs, solo)
        base_imgs = dict(imgs)
        base_imgs[TIMER_PALETTE] = timer_digits(van12)
        base, _ = joint(base_imgs, None)
        drift = sheet_drift(base, hd, solo[1])
        if drift > TIMER_MAX_DRIFT:
            log('    ! %s: HD timer digits moved the other palettes by %.2f -- '
                'kept the cleaned game digits' % (name, drift))
            return base, _
        return hd, note + ', HD timer digits'
    out, note = DT.convert_group(template, imgs, scale=scale,
                                 texture_name=name, smooth_downscale=True)
    parsed = tex.parse(out)
    if parsed and parsed['width'] != t['width']:
        sx = parsed['width'] // t['width']
        sy = parsed['height'] // t['height']
        out = tex.mark_logical_scale(out, sx, sy)
    return out, note


def build_textures(vanilla_archive, cache_dir, log=lambda *_: None):
    """{entry name: path of the built TEX} for every menu sheet ESUI's
    active folders replace and the Switch archive has."""
    import hashlib
    import lgp
    srcs = texture_sources(log)
    if not srcs:
        return {}
    arc = lgp.Archive(vanilla_archive)
    st = os.stat(CURRENT['mod'].path)
    # BUILD 752: a FOLDER mod's own mtime does not move when a file inside it
    # changes; key each sheet on its source files instead.
    import iro as _iro
    folder_mod = _iro.is_folder_mod(CURRENT['mod'].path)
    os.makedirs(cache_dir, exist_ok=True)
    out = {}
    for name in sorted(srcs):
        e = arc.index.get(name)
        if e is None:
            continue
        scale = sheet_scale(name)
        vanilla = e['payload']
        if folder_mod:
            ident = []
            for _pal, (_fo, rel) in sorted(srcs[name].items()):
                fp = _iro.folder_path(CURRENT['mod'].path, rel)
                fs = os.stat(fp) if fp else None
                ident.append((rel, fs.st_size if fs else -1,
                              fs.st_mtime_ns if fs else -1))
            ident_key = str((scale, 'folder', tuple(ident),
                             sorted(srcs[name].items())))
        else:
            # unchanged for an .iro, so no existing sheet is rebuilt
            ident_key = str((scale, st.st_size, st.st_mtime_ns,
                             sorted(srcs[name].items())))
        key = hashlib.sha256(
            TEX_VERSION + vanilla + ident_key.encode()).hexdigest()[:24]
        path = os.path.join(cache_dir, '%s.%s.tex' % (name[:-4], key))
        if not os.path.isfile(path):
            try:
                data, note = build_texture(name, vanilla, srcs[name], scale, log)
            except Exception as exc:                          # noqa: BLE001
                log('    ! %s: %s -- the game\'s own kept' % (name, exc))
                continue
            if data is None:
                log('    ! %s: %s' % (name, note))
                continue
            with open(path + '.tmp', 'wb') as f:
                f.write(data)
            os.replace(path + '.tmp', path)
        out[name] = path
    return out


# ---------------------------------------------------------------- coverage
# x86 extents of the functions the carried screens live in. A HEXT file from
# an active option folder that patches inside one of these, and is not one
# of the files this module carries, means a layout the build cannot match.
MAIN_FUNCTIONS = ((0x6C62A2, 0x6C66C8), (0x6C98A6, 0x6C9D07),
                  (0x6CA1EF, 0x6CA32D), (0x6CA346, 0x6CB56A),
                  (0x6F62F7, 0x6F638C), (0x6F9739, 0x6F9C44),
                  (0x70212A, 0x703344))
CARRIED = {('enhancedstock', '00-main.txt'), ('enhancedstock', '00-spacing.txt'),
           ('enhancedstock', '03-battle.txt'), ('fullmenu', 'all.txt'),
           ('exp', 'all.txt'),
           ('echos/main', '05 - esui theme.txt')}


def uncovered(log=lambda *_: None):
    """[(folder, file, n)] of active HEXT that touch main-menu code but are
    not carried."""
    import exe_patch
    if CURRENT is None:
        return []
    bad = []
    for folder in CURRENT['folders']:
        for ln, d in _folder_hext(folder, 'name', ('.txt', '.hext'), False):
            base = ln.rsplit('/', 1)[-1]
            if (folder.lower(), base) in CARRIED:
                continue
            n = sum(1 for va in d if any(s <= va < e for s, e in MAIN_FUNCTIONS))
            if n:
                bad.append((folder, base, n))
    return bad
