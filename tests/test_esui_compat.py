"""BUILD 752: ESUI 2.968 pinned to the verified 2.966 layout. BUILD 925:
2.970, and a release whose HEXT and folders match a pinned one.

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
import hashlib, json, os, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import build, iro
import ff7nx_esui as E

# BUILD 922: 7th Heaven moves the replaced .iro to mods/.old_mods, and the
# newer release (2.968, 2.9691, ...) is the folder in mods/ itself
OLD = os.environ.get('ESUI_OLD') or next(
    (p for p in (os.path.join(ROOT, 'mods', 'Enhanced Stock UI-rel2.iro'),
                 os.path.join(ROOT, 'mods', '.old_mods', 'Enhanced Stock UI-rel2.iro'))
     if os.path.exists(p)), os.path.join(ROOT, 'mods', 'Enhanced Stock UI-rel2.iro'))
NEW = os.environ.get('ESUI_NEW') or next(
    (p for p in (os.path.join(os.path.dirname(ROOT), 'UPDATED_MODS', 'Enhanced Stock UI-rel2'),
                 os.path.join(ROOT, 'mods', 'Enhanced Stock UI-rel2'))
     if os.path.isdir(p)), '')
HAVE = os.path.exists(OLD) and os.path.isdir(NEW)


def state(path, opts):
    m = build.Mod(path, tempfile.mkdtemp())
    m._load_manifest()
    o = dict(m.manifest.defaults())
    o.update(opts)
    E.CURRENT = None
    for c in (E._HEXT_MEM, E._HEXT_SRC, E._SCREEN_PORTS, E._COMPAT):
        c.clear()
    logs = []
    E.CURRENT = E.plan_for(m, o, log=logs.append)
    ports = {s: E.screen_ports(s) for s in E.SCREENS}
    return dict(folders=[f.lower() for f in E.CURRENT['folders']],
                mem=E.hext_bytes(), data=E.esui_data(), widths=E.widths(),
                unc=E.uncovered(),
                ports=repr(sorted((k, sorted(v.items()) if v else v)
                                  for k, v in ports.items())),
                tex={n: {p: f.lower() for p, (f, _r) in v.items()}
                     for n, v in E.texture_sources().items()}), logs


@unittest.skipUnless(HAVE, 'needs ESUI 2.966 in mods/ and 2.968 beside the repo')
class EsuiCompat(unittest.TestCase):
    OPTS = {'enhanced': 1, 'icons': 2, 'menuwidth': 1, 'forcenoaddon': 0,
            'controller': 1, 'controllerorder': 1, 'controllerxinput': 0}

    def check(self, opts):
        a, _ = state(OLD, opts)
        b, logs = state(NEW, opts)
        for k in a:
            self.assertEqual(a[k], b[k], k)
        self.assertTrue(any('pinned to the verified 2.966' in l for l in logs))

    def test_users_layout_is_identical(self):
        self.check(self.OPTS)

    def test_saved_settings_are_identical(self):
        # BUILD 922: the options settings.json actually holds for ESUI
        path = os.path.join(ROOT, 'settings.json')
        if not os.path.exists(path):
            self.skipTest('no settings.json')
        opts = json.load(open(path)).get('Enhanced Stock UI-rel2', {}).get('options')
        if not opts:
            self.skipTest('no saved ESUI options')
        self.check(opts)

    def test_defaults_are_identical(self):
        self.check({})

    def test_the_new_release_is_pinned(self):
        # by its mod.xml, or (BUILD 925; 2.9701 is one) by its contents
        m = build.Mod(NEW, tempfile.mkdtemp())
        m._load_manifest()
        E._COMPAT.clear()
        prof = E.compat(m)
        self.assertIsNotNone(prof)
        self.assertEqual(prof['pinned_to'], E.VERIFIED_RELEASE)

    def _relabelled(self, hext_edit=False):
        """BUILD 925: NEW as a folder of file links with a different mod.xml
        (a later release that changed nothing the pin depends on), and
        optionally one HEXT file changed."""
        import shutil, subprocess
        d = tempfile.mkdtemp()
        dst = os.path.join(d, 'Enhanced Stock UI-rel2')
        subprocess.check_call(['cp', '-rs', os.path.abspath(NEW), dst])
        xml = iro.read_one(NEW, 'mod.xml').replace(
            b'</ModInfo>', b'<!-- a later release -->\n</ModInfo>')
        os.remove(os.path.join(dst, 'mod.xml'))
        open(os.path.join(dst, 'mod.xml'), 'wb').write(xml)
        if hext_edit:
            rel = next(n for n in iro.list_entries(dst)
                       if '/hext/' in n.replace('\\', '/').lower())
            p = os.path.join(dst, *rel.replace('\\', '/').split('/'))
            data = open(p, 'rb').read() + b'\n# changed\n'
            os.remove(p)
            open(p, 'wb').write(data)
        self.addCleanup(shutil.rmtree, d, True)
        return dst

    def test_an_unknown_mod_xml_with_the_same_hext_is_pinned(self):
        global NEW
        keep = NEW
        try:
            NEW = self._relabelled()
            a, _ = state(OLD, self.OPTS)
            b, logs = state(NEW, self.OPTS)
            for k in a:
                self.assertEqual(a[k], b[k], k)
            self.assertTrue(any('pinned to the verified 2.966' in l for l in logs))
            self.assertTrue(any('HEXT files and folders are exactly' in l for l in logs))
        finally:
            NEW = keep

    def test_an_unknown_mod_xml_with_changed_hext_is_not_pinned(self):
        p = self._relabelled(hext_edit=True)
        m = build.Mod(p, tempfile.mkdtemp())
        m._load_manifest()
        E._COMPAT.clear()
        self.assertIsNone(E.compat(m))

    def test_the_old_release_is_untouched(self):
        m = build.Mod(OLD, tempfile.mkdtemp())
        m._load_manifest()
        E._COMPAT.clear()
        self.assertIsNone(E.compat(m))


if __name__ == '__main__':
    unittest.main()
