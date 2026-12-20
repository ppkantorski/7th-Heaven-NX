"""Reading 7th Heaven .iro archives and their mod.xml manifests.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

import decimal
import html
import lzma
import os
import re
import struct
import xml.etree.ElementTree as ET
import zlib

SIG = b'IROS'


# --------------------------------------------------------------- archive

def _lzma_filters(props):
    """Decode a 5-byte LZMA1 property header into a Python filter spec."""
    d = props[0]
    lc = d % 9
    d //= 9
    return [{
        'id': lzma.FILTER_LZMA1,
        'lc': lc,
        'lp': d % 5,
        'pb': d // 5,
        'dict_size': struct.unpack('<I', props[1:5])[0],
    }]


def _decompress_lzma(block):
    """
    LZMA entries carry a header ahead of the raw stream:
        uint32 uncompressed size, uint32 property length, properties, data
    The stream has no end marker, so output is bounded by the stated size.
    """
    if len(block) < 8:
        raise ValueError('block too short for an LZMA header')
    usize, plen = struct.unpack('<II', block[:8])
    if plen != 5 or len(block) < 8 + plen:
        raise ValueError(f'unexpected LZMA property length {plen}')
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW,
                                filters=_lzma_filters(block[8:8 + plen]))
    out = dec.decompress(block[8 + plen:], max_length=usize)
    if len(out) != usize:
        raise ValueError(f'decoded {len(out)} bytes, expected {usize}')
    return out


def read_entries(f):
    sig, version = struct.unpack('<4si', f.read(8))
    if sig != SIG:
        raise ValueError('not an IRO archive')
    flags = struct.unpack('<i', f.read(4))[0] if version >= 0x10001 else 0
    dir_offset, count = struct.unpack('<ii', f.read(8))
    f.seek(dir_offset + 4)
    entries = []
    for _ in range(count):
        length = struct.unpack('<H', f.read(2))[0]
        raw = f.read(length - 2)
        fnlen = struct.unpack('<H', raw[:2])[0]
        name = raw[2:2 + fnlen].decode('utf-16-le')
        rest = raw[2 + fnlen:]
        eflags = struct.unpack('<I', rest[:4])[0]
        offset, size = struct.unpack('<qi', rest[4:16])
        entries.append((name, eflags, offset, size))
    return version, flags, entries


class IncompleteIro(ValueError):
    """The .iro ends before its own directory says its data does: a
    download or copy that was cut short."""


def _mb(n):
    return '%.1f MB' % (n / 1048576.0)


def check_complete(src, entries, filesize=None):
    """Raise IncompleteIro when an entry runs past the end of the file. In
    every complete .iro the last entry ends exactly at the end of the file,
    so this costs nothing and catches a truncated mod before a read with a
    negative length fails somewhere far less clear."""
    if filesize is None:
        filesize = os.path.getsize(src)
    need = max((o + s for _n, _f, o, s in entries), default=0)
    if need > filesize:
        raise IncompleteIro(
            '%s is incomplete: the file is %s but its contents run to %s, '
            'so its download or copy was cut short. Delete it from mods/ '
            'and download it again (Install Mods can do that).'
            % (os.path.basename(src), _mb(filesize), _mb(need)))


def is_folder_mod(src):
    """A mod shipped as an unpacked folder (mod.xml at its root) instead of
    an .iro -- 7th Heaven PC loads both. BUILD 619."""
    return os.path.isdir(src)


def _folder_entries(src):
    out = []
    for base, dirs, files in os.walk(src):
        dirs.sort()
        for fn in sorted(files):
            if fn.startswith('.'):
                continue
            rel = os.path.relpath(os.path.join(base, fn), src)
            out.append(rel.replace(os.sep, '\\'))
    return out


def folder_path(src, wanted):
    """Case-insensitive lookup of an entry path inside a folder mod (the
    mods are authored on Windows); None when absent."""
    path = src
    for part in wanted.replace('\\', '/').split('/'):
        if not part:
            continue
        cand = os.path.join(path, part)
        if not os.path.exists(cand):
            try:
                hit = next((e for e in os.listdir(path)
                            if e.lower() == part.lower()), None)
            except OSError:
                return None
            if hit is None:
                return None
            cand = os.path.join(path, hit)
        path = cand
    return path if os.path.isfile(path) else None


def read_one(src, wanted):
    """Pull a single entry out of an .iro without extracting the rest."""
    if is_folder_mod(src):
        hit = folder_path(src, wanted)
        if hit is None:
            return None
        with open(hit, 'rb') as f:
            return f.read()
    filesize = os.path.getsize(src)
    target = wanted.lower().replace('\\', '/')
    with open(src, 'rb') as f:
        _, _, entries = read_entries(f)
        check_complete(src, entries, filesize)
        for name, eflags, offset, size in entries:
            if name.lower().replace('\\', '/') != target:
                continue
            f.seek(offset)
            data = f.read(min(size + 16, filesize - offset))
            if eflags == 1:
                return zlib.decompress(data)
            if eflags == 2:
                return _decompress_lzma(data)
            return data[:size]
    return None


def list_entries(src):
    """Just the entry paths inside an .iro (original case, as stored), read
    from the directory listing only -- no decompression, no disk writes.
    Cheap enough to call for every mod on UI startup."""
    if is_folder_mod(src):
        return _folder_entries(src)
    with open(src, 'rb') as f:
        _, _, entries = read_entries(f)
    return [name for name, _eflags, _offset, _size in entries]


def extract(src, dest, progress=None, skip=None):
    """
    Extract an .iro. Skips files already present at the right size.

    `skip(name)` -> True excludes an entry BEFORE it is decompressed or
    written. It is there for payloads the build provably cannot use, where
    the cost of writing them out is not small: Cosmos Limit Break is 3.1 GB
    of which 3.0 GB is FFNx external textures this port has no loader for.
    The count of entries excluded that way is returned separately from
    `skipped` (which means "already on disk"), because the two want very
    different things said about them.
    """
    if is_folder_mod(src):
        # Already unpacked: a folder mod IS its own cache (build.Mod points
        # there and never extracts or deletes it).
        if os.path.realpath(src) != os.path.realpath(dest):
            raise ValueError('a folder mod is not extracted elsewhere')
        return 0, len(_folder_entries(src)), [], 0
    filesize = os.path.getsize(src)
    written = skipped = excluded = 0
    failures = []
    # BUILD 837: entries are decompressed and written on a pool of threads.
    # zlib and lzma release the GIL, so an LZMA mod (Cosmos Limit Break is
    # 3.1 GB of it, ~26 MB/s on one core) unpacks on every core instead of
    # one. The file is still READ in order by this thread alone, and the
    # work in flight is capped by bytes, so memory stays bounded. Each entry
    # has its own output path, so the result is the same files.
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import nxpaths
    workers = max(1, min(16, nxpaths.cpu_threads()))
    cap = 512 << 20                 # compressed bytes in flight, at most
    flight = [0]
    room = threading.Condition()
    lock = threading.Lock()
    made_dirs = set()

    def finish(name, eflags, size, out, data, held):
        try:
            if eflags == 1:
                data = zlib.decompress(data)
            elif eflags == 2:
                data = _decompress_lzma(data)
            else:
                data = data[:size]
            with open(out, 'wb') as o:
                o.write(data)
            return True
        except Exception as exc:                               # noqa: BLE001
            with lock:
                failures.append((name, str(exc)))
            return False
        finally:
            with room:
                flight[0] -= held
                room.notify_all()

    futures = []
    # BUILD 851: two entries whose names differ only in case are ONE file on
    # Windows and macOS. Written in parallel, which of them ends up on disk
    # would be down to timing (and two threads would share the file); the
    # later one waits for the earlier, so the last entry wins as it did when
    # extraction was sequential. None of the supported mods has such a pair.
    by_name = {}
    with open(src, 'rb') as f, ThreadPoolExecutor(max_workers=workers) as pool:
        _, _, entries = read_entries(f)
        check_complete(src, entries, filesize)
        for i, (name, eflags, offset, size) in enumerate(entries):
            if progress and i % 200 == 0:
                progress(i, len(entries))
            if skip is not None and skip(name):
                excluded += 1
                continue
            out = os.path.join(dest, name.replace('\\', os.sep))
            if eflags == 0 and os.path.exists(out) \
                    and os.path.getsize(out) == size:
                skipped += 1
                continue
            d = os.path.dirname(out)
            if d not in made_dirs:
                os.makedirs(d, exist_ok=True)
                made_dirs.add(d)
            f.seek(offset)
            data = f.read(min(size + 16, filesize - offset))
            held = len(data)
            with room:
                # one entry bigger than the cap still goes, alone
                room.wait_for(lambda: flight[0] == 0
                              or flight[0] + held <= cap)
                flight[0] += held
            same = by_name.get(out.lower())
            if same is not None:
                same.result()
            fu = pool.submit(finish, name, eflags, size, out, data, held)
            by_name[out.lower()] = fu
            futures.append(fu)
        written = sum(1 for fu in futures if fu.result())
    return written, skipped, failures, excluded


# ------------------------------------------------------------- manifest

# mod.xml files in the wild contain bare separator lines outside any tag,
# so they are not valid XML. Everything here is regex-based on purpose.

_TAG = r'<{0}\b[^>]*/?>'
_FIELD = re.compile(r'<(\w+)>([^<]*)</\1>')
def _dedupe_labels(values, previews):
    """Make repeated option labels distinguishable.

    Some manifests give two choices the same Name -- Ninostyle Chibi labels
    both world-map Chocobo options (and both Highwinds) just "NinoStyle" and
    expects the user to tell them apart by the preview picture, which our
    launcher does not show. Settings are stored by Value, so relabelling is
    display-only. A repeat gets a suffix taken from the words its PreviewFile
    has that the first one's lacks (NinoStyle_chocobo_alt.png -> "alt",
    NinoStyle_highwind2.png -> "2"), falling back to the option's Value.
    """
    first = {}
    for i, (_v, label) in enumerate(values):
        first.setdefault(label.lower(), i)
    out = []
    for i, (value, label) in enumerate(values):
        j = first[label.lower()]
        if j == i or sum(1 for _x, l in values if l.lower() == label.lower()) < 2:
            out.append((value, label))
            continue
        def words(name):
            stem = os.path.splitext(os.path.basename(name or ''))[0].lower()
            return [w for w in re.split(r'[^a-z0-9]+|(?<=[a-z])(?=[0-9])', stem) if w]
        base = set(words(previews[j] if j < len(previews) else ''))
        extra = [w for w in words(previews[i] if i < len(previews) else '')
                 if w not in base]
        tag = ' '.join(extra) if extra else 'option %d' % value
        if tag == 'alt':
            tag = 'alternate'
        elif tag.isdigit():
            tag = 'version %s' % tag
        out.append((value, '%s (%s)' % (label, tag)))
    return out


_CONFIG = re.compile(r'<ConfigOption>(.*?)</ConfigOption>', re.S)
_OPTION = re.compile(r'<Option\s+([^>]*?)/?>')
_ATTRS = re.compile(r'(\w+)\s*=\s*"([^"]*)"')

# A folder declaration is either self-closing:
#
#     <ModFolder Folder="X" ActiveWhen="opt = 1" />
#
# or a container whose gating sits in CHILD ELEMENTS rather than attributes:
#
#     <Conditional Folder="X">
#       <ActiveWhen><Or><Option>dwcloud = 1</Option></Or></ActiveWhen>
#       <Or><RuntimeVar Var="FieldID" Values="502" /></Or>
#     </Conditional>
#
# Matching only the opening tag -- which is what this used to do -- reads the
# second form as having no ActiveWhen at all. Ninostyle Chibi Fixes v2.5 has 25
# of them, and every one was being applied unconditionally with a meaningless
# synthesized On/Off toggle bolted onto it.
_FOLDER = re.compile(
    # BUILD 926: a quoted value may hold a bare '>' (ActiveWhen="x >= 1")
    r'<(ModFolder|Conditional)\s+((?:[^>"]|"[^"]*")*?)(?:/>|>(.*?)</\1\s*>)',
    re.S)
_ACTIVEWHEN = re.compile(r'<ActiveWhen\s*>(.*?)</ActiveWhen\s*>', re.S)
_RUNTIMEVAR = re.compile(r'<RuntimeVar\s+([^>]*?)/?>')
# BUILD 738. <FFNxConfig>: FFNx.toml keys 7th Heaven writes at launch, each
# gated on option values given as attributes (Cosmo Memory's
# `<external_sfx_always_centered Center="1">true</...>`).
_FFNX_BLOCK = re.compile(r'<FFNxConfig\s*>(.*?)</FFNxConfig\s*>', re.S | re.I)
_FFNX_FLAG = re.compile(r'<(\w+)((?:\s+\w+\s*=\s*"[^"]*")*)\s*>([^<]*)</\1\s*>')
_ORDER_TAG = re.compile(r'<(Before|After)\b[^>]*>([^<]+)</\1\s*>', re.I)
_COMPAT_REQUIRE = re.compile(r'<Require\s+([^>]*?)>', re.I)
_FORBID = re.compile(r'<Forbid\s+([^>]*?)(?:/\s*>|>.*?</Forbid\s*>)',
                     re.I | re.S)
# BUILD 926: mod text per app language (7th Heaven canary). The app is
# English: an untagged element wins, then lang="en".
_FIELD_EN = re.compile(r'<(\w+)\s+lang\s*=\s*"en(?:-\w+)?"\s*>([^<]*)</\1\s*>',
                       re.I)
_SETTING = re.compile(r'<Setting\b[^>]*>(.*?)</Setting\s*>', re.I | re.S)


GAME_LANGUAGES = ('EN', 'ANY', '*')   # BUILD 922: see _flatten_activewhen
# BUILD 922: the lowercase IDs of the mods enabled in the build being planned
# (build.build_plan sets it), for <Mod> conditions. A mod's own settings may
# add more under EXTRA_MODS_KEY (an integration that stands in for a mod).
ACTIVE_MOD_IDS = set()
EXTRA_MODS_KEY = '__extra_mods__'
# BUILD 926: {lowercase mod ID: {option id: value}} of those mods, defaults
# filled in (build.build_plan sets it), for <Option Mod="GUID"> conditions.
ACTIVE_MOD_OPTIONS = {}


def version_parts(text):
    """(1, 10) for '1.10', or None. 7th Heaven's ModVersionComparer: parts
    are whole numbers, so 1.10 comes after 1.9 and 1.3b is unreadable."""
    pieces = str(text or '').strip().replace(',', '.').split('.')
    if not all(p.isascii() and p.isdigit() for p in pieces):
        return None
    parts = [int(p) for p in pieces]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()                       # 1, 1.0 and 1.00 are one version
    return tuple(parts)


class CompatRule:
    """BUILD 926. One <Require>/<Forbid ModID="...">, with the versions of
    the other mod it names: `Versions` (a list, compared as decimals) and
    `MinVersion`/`MaxVersion` (inclusive; an unreadable bound is ignored)."""

    def __init__(self, attrs):
        self.mod_id = attrs.get('ModID', '').strip().lower()
        self.listed = []
        for v in attrs.get('Versions', '').split(','):
            try:
                self.listed.append(decimal.Decimal(v.strip()))
            except decimal.InvalidOperation:
                continue
        self.low_text = attrs.get('MinVersion', '').strip()
        self.high_text = attrs.get('MaxVersion', '').strip()
        self.low = version_parts(self.low_text)
        self.high = version_parts(self.high_text)

    def applies_to(self, version):
        """Is `version` of the other mod one this rule is about? A rule that
        names no version is about all of them."""
        ranged = self.low is not None or self.high is not None
        if not self.listed and not ranged:
            return True
        try:
            if decimal.Decimal(str(version).strip()
                               .replace(',', '.')) in self.listed:
                return True
        except decimal.InvalidOperation:
            pass
        have = version_parts(version)
        return (ranged and have is not None
                and (self.low is None or have >= self.low)
                and (self.high is None or have <= self.high))

    def versions_text(self):
        """' (1.3 or later)' for messages, '' when it names no version."""
        out = [str(v) for v in self.listed]
        if self.low is not None and self.high is not None:
            out.append('%s to %s' % (self.low_text, self.high_text))
        elif self.low is not None:
            out.append('%s or later' % self.low_text)
        elif self.high is not None:
            out.append('%s or earlier' % self.high_text)
        return ' (%s)' % ', '.join(out) if out else ''


def _flatten_activewhen(fragment, unknown=None):
    """
    Turn the nested <ActiveWhen> form into the same flat expression string the
    attribute form uses, so there is exactly one condition grammar downstream.

        <Or><Option>a = 1</Option><Option>b = 2</Option></Or>
            ->  '(a = 1 OR b = 2)'

    Returns None if the fragment contains something that cannot be decided at
    build time (a RuntimeVar), because "I could not evaluate this" and "this
    evaluated false" must not be the same answer.

    BUILD 926: a condition tag this build does not know is added to the set
    `unknown`, so the build log can name it.
    """
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring('<ActiveWhen>%s</ActiveWhen>' % fragment)
    except ET.ParseError:
        return None

    def walk(node):
        if node.tag == 'Option':
            spec = (node.text or '').strip()
            # BUILD 926: <Option Mod="GUID">Choice=2</Option> reads ANOTHER
            # mod's option. `MODOPT(guid|spec)` is one token, like MOD().
            other = (node.get('Mod') or '').strip().lower()
            if other and spec:
                return 'MODOPT(%s|%s)' % (other, spec)
            return spec or None
        if node.tag in ('Or', 'And', 'ActiveWhen'):
            parts = [walk(c) for c in node]
            if not parts or any(p is None for p in parts):
                return None
            if len(parts) == 1:
                return parts[0]
            joiner = ' OR ' if node.tag == 'Or' else ' AND '
            return '(%s)' % joiner.join(parts)
        # BUILD 579: <Not>. It used to fall through to None, and a folder
        # whose condition flattens to None is treated as having NO gate --
        # so a <Not> made its folder UNCONDITIONAL (then given a synthesized
        # default-On toggle). Cosmos Limit Break's "AA REMOVED" is gated
        # `LIMITBREAK = 2 AND NOT (ATA = 0)`; with the recommended
        # LIMITBREAK = 1 7th Heaven leaves it OFF, but we emplaced it, and its
        # per-palette static DDS then shadowed the palette-0 art FFNx
        # actually uses (mogu_1's fog, ghotel's). `NOT(x)` is one token so an
        # option id containing the word "not" can never be misread.
        # BUILD 922: <GameLanguage> (7th Heaven 4.6; 60/30 FPS 1.16 gates
        # Flevel60FPSFix on `<GameLanguage>EN</GameLanguage>`). Unknown, it
        # fell through to None, which means NO gate: the folder went in
        # whatever FPSMode / FlevelFix said. Every mod applies to the English
        # game files this build writes, so EN (and ANY) are true and any other
        # language is false.
        # BUILD 922: <Mod>GUID</Mod> (7th Heaven 4.6): true while that mod
        # is enabled in this build. Nitpick 1.84 gates its Diamond WEAPON
        # pair and its seven SYW background fixes on it; unknown, every one
        # of them went in unconditionally. `MOD(guid)` is one token, so no
        # option id can be misread as it.
        if node.tag == 'Mod':
            guid = (node.text or '').strip().lower()
            return 'MOD(%s)' % guid if guid else None
        if node.tag == 'GameLanguage':
            lang = (node.text or '').strip().upper()
            return 'TRUE' if lang in GAME_LANGUAGES else 'FALSE'
        if node.tag == 'Not':
            kids = [walk(c) for c in node]
            if len(kids) != 1 or kids[0] is None:
                return None
            return 'NOT(%s)' % kids[0]
        if unknown is not None and node.tag != 'RuntimeVar':
            unknown.add(str(node.tag))
        return None                       # RuntimeVar, anything else

    return walk(root)


class Option:
    def __init__(self, ident, name, values, default, previews=None):
        self.id = ident
        self.name = name
        self.values = values          # [(value:int, label:str), ...]
        self.default = default
        # BUILD 912: value -> its <Option PreviewFile="...">, the picture
        # 7th Heaven shows for it (a path inside the mod; may be missing)
        self.previews = dict(previews or {})

    def label_for(self, value):
        for v, label in self.values:
            if v == value:
                return label
        return str(value)


# Shipping defaults that are wrong for a Switch SD build, keyed by the mod's
# own <ID> GUID so this can never land on a different mod. Each entry names the
# option, the value, and the reason -- these are visible in the GUI and can be
# changed there; they only decide what the FIRST run comes up with.
DEFAULT_OVERRIDES = {
    # Ninostyle Chibi Fixes and Additions
    '3b25060c-c60e-426e-ac46-f85479e983e5': {
        # 'Facial Animation' Off. STILL THE RIGHT DEFAULT, BUT THE REASON THIS
        # ONCE GAVE WAS WRONG and it is worth correcting rather than leaving a
        # plausible story in place.
        #
        # It said the 851 MB of re-eyed models need Shinra Archaeology Cut,
        # which is not in this load order, so they "buy nothing". The mod's
        # own description does say "Compatibility with Shinra Archaeology
        # Cut" -- but SAC is not what supplies the art. This mod ships its own
        # complete set, restyled for chibi:
        #
        #   fb/flevel/   1,004 files, 137 MB -- 929 `eye_<MODEL>[r]_<n>.TEX`
        #                plus `mouth_<MODEL>_<n>` and `<char>_mouth_<n>`
        #   fb/char/     2,634 re-eyed models
        #   fb/high, fb/world, fb/chocobo
        #
        # What used to be missing was the RUNTIME. Those textures are read by
        # FFNx's `ff7_advanced_blinking` (`FFNx/src/ff7/field/model.cpp` and
        # `src/field.cpp`), which hooks the KAWAI opcode's EYETX subcode to
        # capture a mouth index and then rewrites
        # `polygon_set->hundred_data_group_array[1..3]` with textures it loads
        # by name. That is FFNx code, not game code, so for a long time an
        # index above 2 did nothing here at all.
        #
        # `ff7nx_facial` is that runtime, since build 461, and the two ship
        # together: the runtime is installed under this same flag because
        # without the art every name it builds is absent and it resolves to
        # the stock blink. This default stays 1 -- off -- because the art is
        # 851 MB and about 2,500 changed model entries, which is not something
        # to turn on for somebody by surprise. `SEVENTH_NX_FACIAL=1` flips it
        # to 0 (the mod's own default, "On"). See BUILD-461 and FINDINGS-441.
        'fb': 1,
    },
}

# Ninostyle Fixes' GUID, spelled once. The base Ninostyle Chibi mod uses the
# SAME option id `fb` for something completely different -- "Chibi Field and
# World Models", where 1 means On -- so anything touching this option has to
# be keyed on the mod, never on the id alone.
NINOSTYLE_FIXES_ID = '3b25060c-c60e-426e-ac46-f85479e983e5'
FACIAL_ENV = 'SEVENTH_NX_FACIAL'


def facial_animation_requested():
    """Has the build been asked to ship Ninostyle's facial-animation set?"""
    return os.environ.get(FACIAL_ENV, '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _overrides_for(mod_id):
    """
    DEFAULT_OVERRIDES for `mod_id`, with the facial-animation switch applied.

    Kept as a function rather than mutating the table at import time so the
    environment can change between builds in one process -- the GUI runs
    several -- and so a test can set it without leaving the module dirty.
    """
    out = dict(DEFAULT_OVERRIDES.get(mod_id, {}))
    if mod_id == NINOSTYLE_FIXES_ID and facial_animation_requested():
        # 0 is "On" for THIS mod's option. Dropping the override entirely
        # would also work today, since the mod's own default is 0 -- but
        # saying it explicitly means a future upstream default cannot quietly
        # change what this flag does.
        out['fb'] = 0
    return out


_DETAIL = r'<{0}>(.*?)</{0}>'


def _detail(head, tag):
    """One prose field of the mod.xml header, cleaned for display.

    7th Heaven reads these with XmlNode.InnerText, so entities and CDATA are
    decoded the same way here. Authors indent their text to line up with the
    XML, so the indent every line shares is removed (the first line, which
    usually follows the tag directly, does not count), deeper indents such
    as a changelog's continuation lines are kept, and runs of blank lines
    fold to one. '' when the tag is absent or blank (a lone space in <Link>
    is common)."""
    m = re.search(_DETAIL.format(tag), head, re.S)
    if not m:                                            # BUILD 926
        m = re.search(r'<%s\s+lang\s*=\s*"en(?:-\w+)?"\s*>(.*?)</%s\s*>'
                      % (tag, tag), head, re.S | re.I)
    if not m:
        return ''
    text = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', m.group(1), flags=re.S)
    text = html.unescape(text).replace('\r\n', '\n').replace('\r', '\n')
    lines = [line.expandtabs(4).rstrip() for line in text.split('\n')]
    lines[0] = lines[0].lstrip()
    common = min((len(x) - len(x.lstrip()) for x in lines[1:] if x),
                 default=0)
    lines[1:] = [x[common:] for x in lines[1:]]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


class Manifest:
    def __init__(self, path):
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
        self.raw = text
        head = text[:text.find('<ConfigOption')] if '<ConfigOption' in text \
            else text
        # FIRST occurrence wins (7th Heaven reads /ModInfo/Name with
        # SelectSingleNode). Idle Animations comments out only the TAGS of an
        # old ConfigOption, so its inner <Name>A-Pose Fix</Name> sits in the
        # header after the real name; last-wins showed the mod as
        # "A-Pose Fix". BUILD 619.
        fields = {}
        for k, v in _FIELD.findall(head):
            fields.setdefault(k, v)
        for k, v in _FIELD_EN.findall(head):             # BUILD 926
            fields.setdefault(k, v)
        self.mod_id = fields.get('ID', '').strip().lower()
        # 7th Heaven mod IDs are GUIDs. A stray <ID> from a half-commented
        # option block (Idle Animations' `A-Pose_Fix`) is not one.
        if not re.fullmatch(r'[0-9a-f]{8}(-?[0-9a-f]{4}){3}-?[0-9a-f]{12}',
                            self.mod_id):
            self.mod_id = ''
        self.name = fields.get('Name', '').strip()
        self.author = fields.get('Author', '').strip()
        self.version = fields.get('Version', '').strip()
        self.category = fields.get('Category', '').strip()

        # The text 7th Heaven shows in its mod preview panel. Read from the
        # same header, first occurrence, but with _DETAIL rather than _FIELD:
        # these are prose, so they may hold CDATA or escaped markup.
        self.folder = os.path.dirname(os.path.abspath(path))
        self.description = _detail(head, 'Description')
        self.release_notes = _detail(head, 'ReleaseNotes')
        self.release_date = _detail(head, 'ReleaseDate')
        self.link = _detail(head, 'Link')
        self.donation_link = _detail(head, 'DonationLink')

        # 7th Heaven uses these declarations to build a safe profile before
        # it maps a single replacement file. They are intentionally parsed
        # from the raw text rather than ElementTree: many real-world mod.xml
        # files contain decorative bare separator lines and are not XML.
        self.order_before, self.order_after = [], []
        for tag, value in _ORDER_TAG.findall(text):
            value = value.strip().lower()
            if value:
                (self.order_before if tag.lower() == 'before'
                 else self.order_after).append(value)
        self.order_before = list(dict.fromkeys(self.order_before))
        self.order_after = list(dict.fromkeys(self.order_after))

        self.compat_requires = []
        # BUILD 926: the same rules with the versions they name
        self.require_rules = [r for r in (
            CompatRule(dict(_ATTRS.findall(a)))
            for a in _COMPAT_REQUIRE.findall(text)) if r.mod_id]
        self.forbid_rules = [r for r in (
            CompatRule(dict(_ATTRS.findall(a)))
            for a in _FORBID.findall(text)) if r.mod_id]
        for attrs in _COMPAT_REQUIRE.findall(text):
            mod_id = dict(_ATTRS.findall(attrs)).get('ModID', '').strip().lower()
            if mod_id:
                self.compat_requires.append(mod_id)
        self.compat_requires = list(dict.fromkeys(self.compat_requires))

        self.compat_forbids = []
        for attrs in _FORBID.findall(text):
            mod_id = dict(_ATTRS.findall(attrs)).get('ModID', '').strip().lower()
            if mod_id:
                self.compat_forbids.append(mod_id)
        self.compat_forbids = list(dict.fromkeys(self.compat_forbids))

        # {my option/value -> another mod's exact required option/value}.
        # Empty/incomplete rules exist in a few manifests as UI hints; retain
        # only rules a static builder can enforce without guessing.
        self.compat_settings = []
        for block in _SETTING.findall(text):
            rule = dict(_FIELD.findall(block))
            mine = rule.get('MyID', '').strip()
            my_value = rule.get('MyValue', '').strip()
            mod_id = rule.get('ModID', '').strip().lower()
            theirs = rule.get('TheirID', '').strip()
            require = rule.get('Require', '').strip()
            if all((mine, my_value, mod_id, theirs, require)):
                self.compat_settings.append((mine, my_value, mod_id,
                                             theirs, require))

        self.options = []
        for block in _CONFIG.findall(text):
            fields = dict(_FIELD.findall(block))
            for k, v in _FIELD_EN.findall(block):        # BUILD 926
                fields.setdefault(k, v)
            ident = fields.get('ID', '').strip()
            if not ident:
                continue
            # A Bool ConfigOption conventionally ships its two <Option>s with
            # Name="" and lets the host draw a checkbox, so `a.get('Name', ...)`
            # returns an EMPTY STRING rather than falling back -- the default
            # only fires when the attribute is absent, and here it is present
            # and blank. Ninostyle Chibi Fixes' dwaeris/dwbarret/dwcid are all
            # Bool, which is why their dropdowns came up with two blank rows.
            kind = fields.get('Type', '').strip().lower()
            values = []
            previews = []
            for attrs in _OPTION.findall(block):
                a = dict(_ATTRS.findall(attrs))
                if 'Value' not in a:
                    continue
                value = int(a['Value'])
                label = a.get('Name', '').strip()
                if not label:
                    label = {0: 'Off', 1: 'On'}.get(value, str(value)) \
                        if kind == 'bool' else str(value)
                values.append((value, label))
                previews.append(a.get('PreviewFile', ''))
            values = _dedupe_labels(values, previews)
            try:
                default = int(fields.get('Default', '0').strip())
            except ValueError:
                default = 0
            self.options.append(
                Option(ident, fields.get('Name', ident).strip(),
                       values, default,
                       previews={v: p.strip() for (v, _l), p
                                 in zip(values, previews) if p.strip()}))

        self.folders = []
        # Folders declared with <Conditional> rather than <ModFolder>.
        #
        # 7th Heaven treats the two tags as different PRIORITY CLASSES, not
        # just different syntax. AppWrapper/Wrap.cs:173-201 registers, per
        # mod: every Conditional, THEN every ModFolder, THEN the mod root --
        # two separate loops -- and AppWrapper/VFile.cs:292 `MapFile` returns
        # the FIRST registered entry whose gate is currently true. So inside
        # one mod a <Conditional> always outranks a <ModFolder>, whatever
        # order they were declared in.
        #
        # See active_folders for how that is reproduced here.
        self.conditional_folders = set()
        # folder -> [RuntimeVar names] for folders 7th Heaven switches LIVE
        # (equipped weapon, current field, story progress). A static SD build
        # cannot honour those, so they are recorded rather than evaluated and
        # the caller decides what to do about it.
        self.folder_runtime = {}
        # folder -> parsed RuntimeVar condition (see
        # parse_runtime_condition). Evaluated by the caller,
        # which is the only party that has the exe.
        self.folder_conditions = {}
        self.unknown_conditions = set()                  # BUILD 926
        for _tag, attrs, body in _FOLDER.findall(text):
            a = dict(_ATTRS.findall(attrs))
            if 'Folder' not in a:
                continue
            folder = a['Folder'].replace('\\', os.sep)
            if _tag == 'Conditional':
                self.conditional_folders.add(folder)
            cond = html.unescape(a.get('ActiveWhen', '')).strip()
            body = body or ''
            if not cond:
                inner = _ACTIVEWHEN.search(body)
                if inner:
                    cond = _flatten_activewhen(
                        inner.group(1), self.unknown_conditions) or ''
            rt = [dict(_ATTRS.findall(x)).get('Var')
                  for x in _RUNTIMEVAR.findall(body)]
            rt = sorted({v for v in rt if v})
            if rt:
                self.folder_runtime.setdefault(folder, [])
                self.folder_runtime[folder] = sorted(
                    set(self.folder_runtime[folder]) | set(rt))
            parsed = parse_runtime_condition(body)
            if parsed is not None:
                have = self.folder_conditions.get(folder)
                # One folder can be declared more than once with alternative
                # gates -- Wizard Staff declares NTIcon twice, once for each
                # New Threat build. 7th Heaven treats the repeats as
                # alternatives, so OR them together.
                self.folder_conditions[folder] = (
                    parsed if have is None else ('or', [have, parsed]))
            self.folders.append((folder, cond))

        # A Conditional nested inside a declared ModFolder inherits that
        # folder's gate when it has none of its own. Ninostyle Chibi Fixes
        # declares <ModFolder Folder="Buster Sword Only" ActiveWhen="dwcloud =
        # 2"/> and then <Conditional Folder="Buster Sword Only\Cloud\
        # HardEdgeMotorbikeStory"> gated only on RuntimeVars -- without
        # inheritance that child is unconditional, so a Buster-Sword-Only
        # folder would be emplaced with Dynamic Weapons switched off entirely.
        # Longest ancestor wins, so the most specific gate applies.
        gates = {f: c for f, c in self.folders if c}
        inherited = []
        for folder, cond in self.folders:
            if not cond:
                anc = [g for g in gates
                       if folder.startswith(g + os.sep)]
                if anc:
                    cond = gates[max(anc, key=len)]
            inherited.append((folder, cond))
        self.folders = inherited

        # Some mods ship folders with no ActiveWhen -- always applied, with no
        # option to turn them off (NinoStyle Battle's Enemies and Summons are
        # like this). Synthesize a toggle for each so the user can exclude
        # them. Default On, to stay faithful to how the mod ships.
        existing = {o.id for o in self.options}
        self.synthesized = set()
        path_to_id = {}
        gated = []
        for folder, cond in self.folders:
            if cond:
                gated.append((folder, cond))
                continue
            if folder not in path_to_id:
                # Use the last TWO path components when there is a parent, so
                # a mod with six different "Field" folders does not produce six
                # toggles all called "Field".
                parts = [p for p in folder.split(os.sep) if p]
                label = ' / '.join(parts[-2:]) if len(parts) > 1 else \
                    (parts[-1] if parts else folder)
                ident = label
                n = 1
                while ident in existing:
                    ident = f'{label} {n}'
                    n += 1
                existing.add(ident)
                path_to_id[folder] = ident
                self.options.append(
                    Option(ident, label, [(0, 'Off'), (1, 'On')], 1))
                # Remember which toggles we invented. Switching one OFF is
                # not a choice the mod offers -- 7th Heaven applies these
                # folders unconditionally -- so turning one off silently can
                # remove the mod's core content and look like a packaging
                # bug. Cosmo Memory's `Base` is 996 .ogg files and a
                # config.toml mapping 720 of the game's 750 sound slots.
                # See `synthesized_off`.
                self.synthesized.add(ident)
            gated.append((folder, f'{path_to_id[folder]} = 1'))
        self.folders = gated

    def synthesized_off(self, settings):
        """
        Toggles WE invented that the user has switched off, as
        `[(option id, [folder, ...])]`.

        The mod declares these folders with no `ActiveWhen`, so 7th Heaven
        applies them unconditionally and offers no way to disable them. We
        add a switch anyway, which is useful -- and is also the one setting
        in the dialog whose "Off" removes content the mod's author never
        made optional. Cosmo Memory's `Base` is the case that found this:
        996 .ogg files and a config.toml mapping 720 of the game's 750 sound
        slots. With it off, essentially none of that mod's sound effects
        reach the game, and nothing said so.
        """
        out = []
        for ident in sorted(getattr(self, 'synthesized', ())):
            if str(settings.get(ident, 1)) == '0':
                folders = [f for f, cond in self.folders
                           if cond == '%s = 1' % ident]
                out.append((ident, folders))
        return out

    def ffnx_flags(self, settings):
        """
        {FFNx.toml key: value} this mod's <FFNxConfig> sets under `settings`.

        As 7th Heaven's GameLauncher does it: a flag applies when every
        attribute names an option whose value equals the attribute's (option
        ids compared without case, unset options at their default).
        """
        values = {str(k).casefold(): str(v) for k, v in self.defaults().items()}
        values.update({str(k).casefold(): str(v)
                       for k, v in (settings or {}).items()})
        out = {}
        for block in _FFNX_BLOCK.findall(self.raw):
            for key, attrs, value in _FFNX_FLAG.findall(block):
                gate = _ATTRS.findall(attrs)
                if all(values.get(k.casefold(), '').strip() == v.strip()
                       for k, v in gate):
                    out[key] = value.strip()
        return out

    def defaults(self):
        d = {o.id: o.default for o in self.options}
        d.update(_overrides_for(self.mod_id))
        return d


_TERM = re.compile(r'^\s*(.+?)\s*(<=|>=|!=|=|<|>)\s*(-?\d+)\s*$')

# BUILD 926. 7th Heaven compares `literal OP setting` (ProfileItem.
# IsConfigActive: `case 2: return val < conf.Value`, val being the number in
# the condition), so `Choice < 3` is true for a Choice ABOVE 3. Its docs read
# the other way; the code is what authors test against, so it is followed.
_COMPARE = {
    '=': lambda literal, have: literal == have,
    '!=': lambda literal, have: literal != have,
    '<': lambda literal, have: literal < have,
    '>': lambda literal, have: literal > have,
    '<=': lambda literal, have: literal <= have,
    '>=': lambda literal, have: literal >= have,
}


def _setting(settings, ident):
    """The value of option `ident` (exact, then without case), or None."""
    current = settings.get(ident)
    if current is None:
        low = ident.lower()
        current = next((v for k, v in settings.items()
                        if k.lower() == low), None)
    return current


def _compare(op, literal, have):
    if isinstance(have, str):             # an old saved profile
        try:
            have = int(have.strip())
        except ValueError:
            return op == '!='
    return _COMPARE[op](literal, have)


def _split_top(text, sep):
    """Split on `sep`, but only where it is not inside parentheses."""
    parts, depth, start, i, n = [], 0, 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
        elif depth == 0 and text.startswith(sep, i):
            parts.append(text[start:i])
            i += len(sep)
            start = i
            continue
        i += 1
    parts.append(text[start:])
    return parts


def _unwrap(text):
    """Strip one fully-enclosing pair of parentheses, if there is one."""
    text = text.strip()
    while len(text) > 1 and text[0] == '(' and text[-1] == ')':
        depth = 0
        for i, c in enumerate(text):
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0 and i != len(text) - 1:
                    return text            # ')' closes early: not enclosing
        text = text[1:-1].strip()
    return text


def evaluate(condition, settings):
    """
    Evaluate an ActiveWhen expression such as 'Barret = 1'.

    Grouping matters now that _flatten_activewhen() emits parenthesised
    subexpressions: '(a = 1 OR b = 1) AND c = 2' must not be split on the OR
    that lives inside the group, and AND binds tighter than OR.
    """
    if not condition:
        return True
    text = _unwrap(condition)
    parts = _split_top(text, ' OR ')
    if len(parts) > 1:
        return any(evaluate(p, settings) for p in parts)
    parts = _split_top(text, ' AND ')
    if len(parts) > 1:
        return all(evaluate(p, settings) for p in parts)
    if text in ('TRUE', 'FALSE'):          # BUILD 922: <GameLanguage>
        return text == 'TRUE'
    if text.startswith('MOD(') and text.endswith(')') and '(' not in text[4:]:
        guid = text[4:-1].strip().lower()  # BUILD 922: <Mod>
        extra = {str(g).lower() for g in (settings or {}).get(EXTRA_MODS_KEY, ())}
        return guid in ACTIVE_MOD_IDS or guid in extra
    if text.startswith('MODOPT(') and text.endswith(')') \
            and '(' not in text[7:]:      # BUILD 926: <Option Mod="GUID">
        guid, _, spec = text[7:-1].partition('|')
        theirs = ACTIVE_MOD_OPTIONS.get(guid.strip().lower())
        m = _TERM.match(spec)
        if theirs is None or not m:
            return False                  # that mod is not enabled
        have = _setting(theirs, m.group(1).strip())
        return have is not None and _compare(m.group(2), int(m.group(3)), have)
    if text.startswith('NOT(') and text.endswith(')') \
            and _unwrap(text[3:]) != text[3:]:
        return not evaluate(text[4:-1], settings)
    m = _TERM.match(text)
    if not m:
        return False
    ident, op, value = m.group(1).strip(), m.group(2), int(m.group(3))
    current = settings.get(ident)
    if current is None:
        # CASE-INSENSITIVE, because 7th Heaven's is:
        # `ProfileItem.IsConfigActive` matches the option id with
        # `StringComparison.InvariantCultureIgnoreCase`.
        #
        # Ninostyle Chibi declares the option as `Dynamic Weapons` and then
        # gates a folder on `dynamic weapons = 1`. An exact-match lookup read
        # that as "option missing" -> false, so the folder carrying the whole
        # Dynamic Weapons BASE MODEL SET -- the weapon bone on Cloud's field,
        # world and Highwind skeletons -- was silently dropped while its
        # sixteen <Conditional> siblings, spelled with capitals, were kept.
        low = ident.lower()
        for k, v in settings.items():
            if k.lower() == low:
                current = v
                break
    if current is None:
        return False
    return _compare(op, value, current)


# --------------------------------------------------------------------------
# <Conditional> RuntimeVar gates
#
# A `<Conditional Folder="X" ActiveWhen="opt = 1">` carries, as its BODY, a
# tree of `<RuntimeVar Var="Byte:0x914B1D" Values="00"/>` joined by
# `<And>/<Or>/<Not>`. 7th Heaven evaluates those against the RUNNING game's
# memory, which is how a mod detects that another mod is installed and serves
# a different set of files to suit it.
#
# [Tsunamods] Wizard Staff is the reason this exists here. It ships six
# variants of `kernel/kernel2.bin` -- MSN, "MSN DE", Icon, NT15, NT20,
# NTIcon -- all gated `ActiveWhen="Spells = 1"` and told apart ONLY by their
# RuntimeVars, which test for New Threat and for other Tsunamods UI mods.
# Ignoring the RuntimeVars makes all six active at once and the winner is
# whichever happens to be emplaced last: a New Threat spell table on a
# vanilla game.
#
# A static SD build has no running process, but these particular variables
# are BYTES IN THE EXE IMAGE -- the same flag block the HEXT patches and the
# 60 FPS compatibility flag live in -- so reading them out of the ff7 exe we
# are about to ship gives the same answer 7th Heaven would get on the first
# frame. That is exactly the question these gates are asking: which mods are
# installed. Variables that are not plain memory reads (Sys:, Counter:,
# Random:, and the live game state the equipped-weapon folders watch) cannot
# be answered and are reported as unknown, so the caller can leave those
# folders alone rather than guess.
#
# `Values` follows 7th Heaven's own parser: `0x`-prefixed is hex, everything
# else is DECIMAL, `a,b,c` is a set and `a..b` is an inclusive range.
_MEM_VAR = re.compile(r'^(Byte|Short|Int)\s*:\s*(0x[0-9A-Fa-f]+|\d+)$')


def _parse_values(text):
    def one(s):
        s = s.strip()
        return int(s[2:], 16) if s[:2].lower() == '0x' else int(s)
    if '..' in text:
        lo, hi = [one(p) for p in text.split('..') if p.strip()][:2]
        return ('range', (lo, hi))
    return ('set', {one(p) for p in text.split(',') if p.strip()})


def parse_runtime_condition(body):
    """
    The RuntimeVar tree of one <Conditional> body, or None if it has none.

    Shape: ('and'|'or'|'not', [children]) or ('var', spec, values, raw).
    """
    if not body or '<RuntimeVar' not in body:
        return None
    try:
        root = ET.fromstring('<r>%s</r>' % body)
    except ET.ParseError:
        return None

    def walk(node):
        tag = node.tag.lower()
        if tag == 'runtimevar':
            spec = (node.get('Var') or '').strip()
            raw = (node.get('Values') or '').strip()
            try:
                vals = _parse_values(raw)
            except ValueError:
                return None
            return ('var', spec, vals, raw)
        if tag in ('and', 'or', 'not'):
            kids = [k for k in (walk(c) for c in node) if k is not None]
            return (tag, kids) if kids else None
        return None

    kids = [k for k in (walk(c) for c in root) if k is not None]
    if not kids:
        return None
    return kids[0] if len(kids) == 1 else ('and', kids)


def runtime_vars(cond):
    """Every Var spec mentioned by a parsed condition."""
    if cond is None:
        return []
    if cond[0] == 'var':
        return [cond[1]]
    out = []
    for c in cond[1]:
        out += runtime_vars(c)
    return out


def evaluate_runtime(cond, read):
    """
    Evaluate a parsed RuntimeVar condition.

    `read(spec)` returns the current value of a `Byte:0x...` style variable,
    or None if it cannot be answered. Returns True, False, or None for
    "cannot tell" -- None propagates, so a condition that depends on even one
    unanswerable variable is unknown rather than quietly false.
    """
    if cond is None:
        return True
    if cond[0] == 'var':
        val = read(cond[1])
        if val is None:
            return None
        kind, want = cond[2]
        return (want[0] <= val <= want[1]) if kind == 'range' else (val in want)
    kids = [evaluate_runtime(c, read) for c in cond[1]]
    if cond[0] == 'not':
        return None if kids[0] is None else (not kids[0])
    if cond[0] == 'and':
        if any(k is False for k in kids):
            return False
        return None if any(k is None for k in kids) else True
    if any(k is True for k in kids):
        return True
    return None if any(k is None for k in kids) else False


def exe_var_reader(data, va_to_offset):
    """
    A `read` for evaluate_runtime backed by the ff7 exe image.

    Only `Byte:`, `Short:` and `Int:` at a literal address can be answered;
    anything else returns None.
    """
    sizes = {'byte': 1, 'short': 2, 'int': 4}

    def read(spec):
        m = _MEM_VAR.match(spec.strip())
        if not m:
            return None
        kind, addr = m.group(1).lower(), m.group(2)
        va = int(addr, 16) if addr[:2].lower() == '0x' else int(addr)
        try:
            off = va_to_offset(va)
        except Exception:                                      # noqa: BLE001
            return None
        n = sizes[kind]
        if off is None or off < 0 or off + n > len(data):
            return None
        return int.from_bytes(data[off:off + n], 'little')

    return read


def active_folders(manifest, settings, read=None, log=None):
    """
    Folders whose ActiveWhen passes, in 7TH HEAVEN'S PRECEDENCE ORDER.

    Callers emplace this list left to right with LAST WRITE WINNING, so the
    order returned here is the reverse of 7th Heaven's "first active match
    wins". 7th Heaven's order is:

        every <Conditional>, then every <ModFolder>, then the mod root

    (AppWrapper/Wrap.cs:173-201, and VFile.cs:292 returns the first entry
    whose gate is true). Reversed for last-write-wins, that is **ModFolders
    first, Conditionals last**.  The order *within* each class must also be
    reversed: a later declaration must not overwrite the earlier registration
    that 7th Heaven would have returned first.

    THIS USED TO RETURN PLAIN DECLARATION ORDER, and for Ninostyle Chibi that
    is the exact opposite of 7th Heaven: its sixteen `Dynamic Weapons\\Cloud`
    <Conditional>s are declared at positions 2..17 and `efryt\\fb`, a
    <ModFolder> that supplies the same `AAAE1.P`, at position 44. Declaration
    order gave Cloud's field sword to Efryt; 7th Heaven gives it to Dynamic
    Weapons. See FINDINGS-412.

    When `read` is given, a folder that also carries a RuntimeVar condition
    must satisfy it. A condition that cannot be answered (live game state, a
    variable outside the exe image) leaves the folder IN -- the previous
    behaviour -- because those gates pick between cosmetic variants far more
    often than they pick between right and wrong.
    """
    plain, conditional = [], []
    for folder, cond in manifest.folders:
        if not evaluate(cond, settings):
            continue
        rt = manifest.folder_conditions.get(folder)
        if read is not None and rt is not None:
            ok = evaluate_runtime(rt, read)
            if ok is False:
                if log:
                    log('    %s: skipped, its RuntimeVar gate does not match '
                        'this build (%s)'
                        % (folder, ', '.join(sorted(set(runtime_vars(rt))))))
                continue
            if ok is None and log:
                log('    %s: RuntimeVar gate could not be evaluated (%s) -- '
                    'kept' % (folder, ', '.join(sorted(set(runtime_vars(rt))))))
        # PROMOTED ONLY WHEN THE GATE IS KNOWN TO BE LIVE.
        #
        # 7th Heaven skips a <Conditional> whose gate is false and falls
        # through to the next candidate, so a conditional only outranks a
        # <ModFolder> while it is actually active. We cannot always tell: a
        # gate on the equipped weapon or on story progress has no answer at
        # build time, and those folders are KEPT (see above) because they
        # usually pick between cosmetic variants. Keeping them AND promoting
        # them would be a rule 7th Heaven does not have -- it would let a
        # folder we merely failed to rule out beat one the user switched on.
        #
        # MEASURED on the full mod set: promoting only the gates we can read
        # moves two entries (Cloud's `aaae1.p` and `bhjc1.p`, to Dynamic
        # Weapons, which is the point). Promoting the unreadable ones as well
        # also moved Cosmo Memory's `_opening.ogg` and `mkup.ogg` to folders
        # gated on a story-progress window that is not open.
        promote = (folder in getattr(manifest, 'conditional_folders', ())
                   and (rt is None or (read is not None
                                       and evaluate_runtime(rt, read) is True)))
        (conditional if promote else plain).append(folder)
    return list(reversed(plain)) + list(reversed(conditional))
