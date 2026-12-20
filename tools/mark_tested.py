#!/usr/bin/env python3
"""Record the mods now in mods/ as the tested versions (BUILD 926).

    python3 tools/mark_tested.py               every supported mod in mods/
    python3 tools/mark_tested.py nitpick echo  only the mods whose name matches
    python3 tools/mark_tested.py --check       list only, write nothing

Writes data/tested_mods.json. Commit that file to the main branch: Install
Mods reads it from there and marks anything newer "(Untested)".

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""
import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
import nxpaths                                                  # noqa: E402
nxpaths.install()
import ff7nx_download as dl                                     # noqa: E402

COMMENT = ('The newest version of each supported mod that was tested with '
           '7th Heaven NX. Install Mods reads this file from the main branch '
           'and marks a newer version (Untested). Written by '
           'tools/mark_tested.py; if you edit it by hand, also set "updated" '
           'to now (UTC).')


def installed(mods_dir, source):
    stem = dl._stem(source['file'])
    for name in (source['file'], stem, stem + '.iro'):
        path = os.path.join(mods_dir, name)
        if os.path.exists(path):
            m = dl._VER_RE.search(dl._manifest_text(path) or '')
            if m:
                return m.group(1)
    return None


def main(argv, mods_dir=None, path=None):
    mods_dir = mods_dir or os.path.join(ROOT, 'mods')
    path = path or dl.TESTED_JSON
    check = '--check' in argv
    names = [a.lower() for a in argv if not a.startswith('-')]
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)['mods']
    except (OSError, ValueError, KeyError):
        old = {}
    out, changed = {}, False
    for s in dl.load_sources():
        sid = s['id'].lower()
        was = old.get(sid, {}).get('version')
        pick = not names or any(n in s['name'].lower() for n in names)
        now = (installed(mods_dir, s) if pick else None) or was
        if now is None:
            print('  %-46s not installed, not listed' % s['name'])
            continue
        out[sid] = {'name': s['name'], 'version': now}
        if now != was:
            changed = True
            print('  %-46s %s -> %s' % (s['name'], was or 'new', now))
    if not changed:
        print('Nothing changed.')
    elif check:
        print('--check: nothing written.')
    else:
        stamp = datetime.datetime.now(datetime.timezone.utc)
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump({'_comment': COMMENT,
                       'updated': stamp.strftime('%Y-%m-%dT%H:%M:%SZ'),
                       'mods': out}, f, indent=1)
            f.write('\n')
        os.replace(path + '.tmp', path)
        print('Wrote %s -- commit it to main.' % os.path.relpath(path, ROOT))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
