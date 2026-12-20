"""BUILD 926: data/tested_mods.json and the (Untested) notice."""
import os as _nx_os, sys as _nx_sys
_nx_root = _nx_os.path.dirname(_nx_os.path.dirname(_nx_os.path.abspath(__file__)))
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)
import io
import json

import pytest

import ff7nx_download as dl
import mark_tested


def doc(updated, **mods):
    return json.dumps({'updated': updated, 'mods': {
        k: {'name': k, 'version': v} for k, v in mods.items()}}).encode()


@pytest.fixture
def at(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, 'CATALOG_CACHE', str(tmp_path / 'c'))
    monkeypatch.setattr(dl, 'TESTED_JSON', str(tmp_path / 'shipped.json'))

    def online(data):
        def _open(url, *a, **k):
            assert url == dl.TESTED_URL
            if data is None:
                raise OSError('offline')
            return io.BytesIO(data)
        monkeypatch.setattr(dl, '_open', _open)
    online.shipped = tmp_path / 'shipped.json'
    return online


def test_untested_only_when_newer():
    assert dl.is_untested('2.03', '2.02')
    assert not dl.is_untested('2.02', '2.02')
    assert not dl.is_untested('2.01', '2.02')
    assert not dl.is_untested('2.03', None)
    assert not dl.is_untested('?', '2.02') and not dl.is_untested(None, '2')


def test_the_repository_wins_then_is_remembered_offline(at):
    at.shipped.write_bytes(doc('2026-01-01', a='1'))
    at(doc('2026-01-02', a='2'))
    assert dl.load_tested() == {'a': '2'}
    at(None)
    assert dl.load_tested() == {'a': '2'}


def test_a_version_can_be_withdrawn(at):
    at.shipped.write_bytes(doc('2026-01-01', a='2'))
    at(doc('2026-01-02', a='1'))
    assert dl.load_tested() == {'a': '1'}


def test_a_newer_shipped_list_beats_an_old_copy(at):
    at(doc('2026-01-01', a='1'))
    dl.load_tested()
    at.shipped.write_bytes(doc('2026-02-01', a='3'))
    at(None)
    assert dl.load_tested() == {'a': '3'}


@pytest.mark.parametrize('bad', [None, b'<html>404</html>', b'{}', b'[]'])
def test_no_list_means_no_notice(at, bad):
    at(bad)
    assert dl.load_tested() == {}


def test_shipped_list_names_every_supported_mod():
    with open(dl.TESTED_JSON, 'rb') as f:
        stamp, mods = dl._read_tested(f.read())
    assert stamp and set(mods) == {s['id'].lower() for s in dl.load_sources()}


def test_mark_tested(tmp_path, capsys):
    s = dl.load_sources()[0]
    d = tmp_path / 'mods' / s['file']
    d.mkdir(parents=True)
    (d / 'mod.xml').write_text('<ModInfo><ID>%s</ID><Version>9.5</Version>'
                               '</ModInfo>' % s['id'])
    out = tmp_path / 't.json'
    run = lambda *a: mark_tested.main(list(a), str(tmp_path / 'mods'), str(out))  # noqa: E731
    run('--check')
    assert not out.exists()
    run()
    assert json.loads(out.read_text())['mods'][s['id']]['version'] == '9.5'
    before = out.read_bytes()
    run()
    assert out.read_bytes() == before                # nothing changed
