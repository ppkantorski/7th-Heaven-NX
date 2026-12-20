#!/usr/bin/env python3
"""
ff7nx_packedromfs.py -- BUILD 926: the finished build as ONE packed RomFS, for
a Switch 2 running kaiHEN (GitHub issue 5). Off by default; sdout/ is never
touched, so Switch 1 / Atmosphere output is the same with it on or off.

kaiHEN keeps the list of a game's loose replacement files in a fixed 6 MiB.
A large mod set (about 22,700 files) does not fit, and the game then starts
with none of its RomFS mods. With an empty `romfs.replace` beside a
`romfs.bin`, kaiHEN serves that image INSTEAD of the game's RomFS, and the
number of files in it no longer matters. The image must then be complete:
the dump's romfs/ with the build's files laid over it.

    sdout_switch2/kaihen/contents/<title id>/
        exefs/            copied from sdout
        romfs.bin/00 ...  the image in 1 GiB parts (FAT32 cards)
        romfs.replace     empty

RomFS paths are case-sensitive and the mods are authored on Windows, so a
build file that differs from a dump file only by letter case replaces it
under the dump's spelling instead of becoming a second file.

The image is byte-identical to devkitPro's build_romfs.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

import os
import shutil
import struct

ENV = 'SEVENTH_NX_PACKED_ROMFS'
OUT_NAME = 'sdout_switch2'
PART_SIZE = 1 << 30
MAX_PARTS = 64                    # kaiHEN's limit
DATA_START = 0x200
NONE = 0xFFFFFFFF
SPARE = 1 << 30                   # free space left after packing


def enabled(env=None):
    env = os.environ if env is None else env
    return str(env.get(ENV, '') or '').strip().lower() in (
        '1', 'on', 'yes', 'true')


def _walk(root):
    """{relative path ('/'): absolute path}, hidden files left out."""
    out = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        for fn in sorted(files):
            if not fn.startswith('.'):
                p = os.path.join(base, fn)
                out[os.path.relpath(p, root).replace(os.sep, '/')] = p
    return out


def merge(dump_romfs, built_romfs):
    """({image path: source file}, files replaced, files added)."""
    files = _walk(dump_romfs)
    if not files:
        raise ValueError('the dump has no romfs files')
    spelled = {}                  # lowercase path -> the spelling used
    for rel in files:
        parts = rel.split('/')
        for n in range(1, len(parts) + 1):
            spelled.setdefault('/'.join(parts[:n]).lower(), '/'.join(parts[:n]))
    replaced = added = 0
    for rel, src in _walk(built_romfs).items():
        at = ''
        for part in rel.split('/'):
            want = at + '/' + part if at else part
            at = spelled.setdefault(want.lower(), want)
        if at in files:
            replaced += 1
        else:
            added += 1
        files[at] = src
    return files, replaced, added


def _align(n, to):
    return (n + to - 1) & ~(to - 1)


def _buckets(n):
    if n < 3:
        return 3
    if n < 19:
        return n | 1
    while any(n % p == 0 for p in (2, 3, 5, 7, 11, 13, 17)):
        n += 1
    return n


def _hash(parent, name):
    h = parent ^ 123456789
    for c in name:
        h = ((h >> 5) | (h << 27)) & 0xFFFFFFFF
        h ^= c
    return h


def layout(sizes):
    """{path: size} -> (header, tables, tables' offset, [(path, offset in the
    image, size)] in image order, total size)."""
    def key(path):
        return path.encode('utf-8')

    paths = sorted(sizes, key=key)
    dirs = {''}
    for p in paths:
        while '/' in p:
            p = p.rsplit('/', 1)[0]
            dirs.add(p)
    dirs = sorted(dirs, key=key)

    def split(path):
        head, _, tail = path.rpartition('/')
        return head, tail.encode('utf-8')

    dir_at, at = {}, 0
    for d in dirs:
        dir_at[d] = at
        at += 0x18 + _align(len(split(d)[1]), 4)
    dir_size, file_at, at = at, {}, 0
    for p in paths:
        file_at[p] = at
        at += 0x20 + _align(len(split(p)[1]), 4)
    file_size = at

    def siblings(items, offsets):
        first, nxt, last = {}, {}, {}
        for x in items:
            parent = split(x)[0]
            if parent in last:
                nxt[last[parent]] = offsets[x]
            else:
                first[parent] = offsets[x]
            last[parent] = x
        return first, nxt

    child, dir_next = siblings([d for d in dirs if d], dir_at)
    first_file, file_next = siblings(paths, file_at)
    dir_hash = [NONE] * _buckets(len(dirs))
    file_hash = [NONE] * _buckets(len(paths))

    dir_table = bytearray()
    for d in dirs:
        parent, name = split(d)
        up = dir_at[parent]
        b = _hash(up, name) % len(dir_hash)
        dir_table += struct.pack('<6I', up, dir_next.get(d, NONE),
                                 child.get(d, NONE), first_file.get(d, NONE),
                                 dir_hash[b], len(name))
        dir_table += name.ljust(_align(len(name), 4), b'\0')
        dir_hash[b] = dir_at[d]
    file_table, where, pos = bytearray(), [], 0
    for p in paths:
        parent, name = split(p)
        up = dir_at[parent]
        pos = _align(pos, 16)
        b = _hash(up, name) % len(file_hash)
        file_table += struct.pack('<2I2Q2I', up, file_next.get(p, NONE), pos,
                                  sizes[p], file_hash[b], len(name))
        file_table += name.ljust(_align(len(name), 4), b'\0')
        file_hash[b] = file_at[p]
        where.append((p, DATA_START + pos, sizes[p]))
        pos += sizes[p]
    assert len(dir_table) == dir_size and len(file_table) == file_size

    tables = [struct.pack('<%dI' % len(dir_hash), *dir_hash), bytes(dir_table),
              struct.pack('<%dI' % len(file_hash), *file_hash),
              bytes(file_table)]
    start = off = _align(DATA_START + pos, 4)
    head = [0x50]
    for t in tables:
        head += [off, len(t)]
        off += len(t)
    header = struct.pack('<10Q', *head, DATA_START)
    return header, b''.join(tables), start, where, off


class _Parts:
    """A write-only stream cut into part files."""

    def __init__(self, folder, part_size):
        self.folder, self.size = folder, part_size
        self.pos, self.f = 0, None

    def write(self, data):
        view = memoryview(data)
        while len(view):
            room = self.size - self.pos % self.size
            if self.pos % self.size == 0:
                self.close()
                self.f = open(os.path.join(
                    self.folder, '%02d' % (self.pos // self.size)), 'wb')
            n = min(room, len(view))
            self.f.write(view[:n])
            self.pos += n
            view = view[n:]

    def pad_to(self, offset):
        if offset < self.pos:
            raise ValueError('image layout went backwards')
        self.write(bytes(offset - self.pos))

    def close(self):
        if self.f is not None:
            self.f.close()
            self.f = None


def write_image(files, folder, part_size=PART_SIZE,
                progress=lambda *_: None):
    """Pack {image path: source file} into folder/00, 01, ... -> size."""
    sizes = {p: os.path.getsize(s) for p, s in files.items()}
    header, tables, tables_at, where, total = layout(sizes)
    while (total + part_size - 1) // part_size > MAX_PARTS:
        part_size *= 2
    if part_size >= 1 << 32:
        raise ValueError('the image is too large for %d FAT32 parts'
                         % MAX_PARTS)
    os.makedirs(folder)
    out = _Parts(folder, part_size)
    try:
        out.write(header)
        for path, offset, size in where:
            out.pad_to(offset)
            left = size
            with open(files[path], 'rb') as f:
                while left:
                    data = f.read(min(left, 1 << 22))
                    if not data:
                        break
                    out.write(data)
                    left -= len(data)
                if left or f.read(1):
                    raise ValueError('%s changed while it was packed' % path)
            progress(out.pos, total)
        out.pad_to(tables_at)
        out.write(tables)
    finally:
        out.close()
    if out.pos != total:
        raise ValueError('wrote %d bytes, expected %d' % (out.pos, total))
    return total


def build(sdout, dump_romfs, title_id, log=lambda *_: None,
          progress=lambda *_: None, part_size=PART_SIZE):
    """Write sdout_switch2/ beside sdout. Returns its path, or None. A
    failure leaves no half-written folder that could be copied."""
    sdout = os.path.abspath(sdout)
    title = os.path.join(sdout, 'atmosphere', 'contents', title_id)
    out = os.path.join(os.path.dirname(sdout), OUT_NAME)
    partial = out + '.partial'
    log('')
    log('Switch 2 packed RomFS (kaiHEN) ...')
    if not dump_romfs or not os.path.isdir(dump_romfs):
        log('! packed RomFS: needs the complete romfs/ of the game dump; '
            'skipped')
        return None
    try:
        files, replaced, added = merge(dump_romfs, os.path.join(title, 'romfs'))
        need = sum(os.path.getsize(s) for s in files.values()) + SPARE
        for old in (partial, out):           # ours alone; never both on disk
            if os.path.isdir(old):
                shutil.rmtree(old)
        free = shutil.disk_usage(os.path.dirname(sdout)).free
        if free < need:
            log('! packed RomFS: needs %.1f GB free, there is %.1f GB; skipped '
                '(sdout/ is complete)' % (need / 1e9, free / 1e9))
            return None
        dest = os.path.join(partial, 'kaihen', 'contents', title_id)
        os.makedirs(dest)
        exefs = os.path.join(title, 'exefs')
        for rel, src in _walk(exefs).items():
            to = os.path.join(dest, 'exefs', rel.replace('/', os.sep))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(src, to)
        total = write_image(files, os.path.join(dest, 'romfs.bin'), part_size,
                            progress)
        with open(os.path.join(dest, 'romfs.replace'), 'wb'):
            pass
        os.rename(partial, out)
    except Exception as exc:                                   # noqa: BLE001
        shutil.rmtree(partial, ignore_errors=True)
        log('! packed RomFS: %s: %s -- not written (sdout/ is complete)'
            % (type(exc).__name__, exc))
        return None
    log('  %d files (%d of the game\'s replaced, %d added), %.1f GB in %s/'
        % (len(files), replaced, added, total / 1e9, OUT_NAME))
    log('  Switch 2 with kaiHEN only: copy the contents of %s/ to the SD card '
        'instead of sdout/. Atmosphere does not read it.' % OUT_NAME)
    return out
