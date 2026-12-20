"""BUILD 926: the mod.xml conditions 7th Heaven added in its canary builds:
<Option Mod="GUID">, < > <= >=, the "*" language, version ranges in
compatibility rules, and lang="..." text.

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
import types

import pytest

import build
import iro

A = '11111111-2222-3333-4444-555555555555'
B = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'


@pytest.fixture(autouse=True)
def restore():
    old = iro.ACTIVE_MOD_IDS, iro.ACTIVE_MOD_OPTIONS
    yield
    iro.ACTIVE_MOD_IDS, iro.ACTIVE_MOD_OPTIONS = old


def manifest(tmp_path, body, ident=B, name='<Name>Mine</Name>'):
    path = tmp_path / ('%s.xml' % ident[:4])
    path.write_text('<ModInfo><ID>%s</ID>%s<Version>1.0</Version>%s</ModInfo>'
                    % (ident, name, body), encoding='utf-8')
    return iro.Manifest(str(path))


def folder(cond):
    return '<ModFolder Folder="F"><ActiveWhen>%s</ActiveWhen></ModFolder>' % cond


OPT = ('<ConfigOption><Type>List</Type><Default>%d</Default><ID>Choice</ID>'
       '<Name>Choice</Name><Option Value="1" Name="a"/>'
       '<Option Value="2" Name="b"/></ConfigOption>')


def test_other_mods_option_is_not_my_own(tmp_path):
    m = manifest(tmp_path, folder('<Option Mod="%s">Choice=2</Option>'
                                  % A.upper()) + OPT % 1)
    iro.ACTIVE_MOD_OPTIONS = {}
    assert iro.active_folders(m, {'Choice': 2}) == []        # A not enabled
    iro.ACTIVE_MOD_OPTIONS = {A: {'choice': 2}}
    assert iro.active_folders(m, {'Choice': 1}) == ['F']
    iro.ACTIVE_MOD_OPTIONS = {A: {'choice': 1}}
    assert iro.active_folders(m, {'Choice': 2}) == []


def test_other_mods_option_inside_not_and_or(tmp_path):
    o = '<Option Mod="%s">Choice=2</Option>' % A
    m = manifest(tmp_path, folder(
        '<And><Mod>%s</Mod><Or><Not>%s</Not><Option>X=1</Option></Or></And>'
        % (A, o)))
    iro.ACTIVE_MOD_IDS = {A}
    for theirs, mine, want in ((2, 0, False), (2, 1, True), (1, 0, True)):
        iro.ACTIVE_MOD_OPTIONS = {A: {'Choice': theirs}}
        assert bool(iro.active_folders(m, {'X': mine})) is want


def test_other_mods_option_gates_none_of_my_options(tmp_path):
    m = manifest(tmp_path, folder('<Option Mod="%s">Choice=2</Option>' % A))
    assert 'Choice' not in build._cond_option_ids(m.folders[0][1])


def test_build_plan_collects_saved_values_and_defaults(tmp_path):
    other = manifest(tmp_path, OPT % 2, ident=A)
    mod = types.SimpleNamespace(
        manifest=other, filename='a.iro', display_name='A', cache=str(tmp_path),
        path=str(tmp_path / 'a.iro'), entries=lambda: [], files=lambda *a, **k: [])

    def collect(saved):
        iro.ACTIVE_MOD_OPTIONS = {}
        try:
            build.build_plan([mod], {'a.iro': saved}, {})
        except Exception:                                      # noqa: BLE001
            pass                    # the stand-in mod has no files to plan
        return iro.ACTIVE_MOD_OPTIONS[A]

    assert collect({})['Choice'] == 2                  # never set: default
    assert collect({'choice': 1}) == {'Choice': 1}     # saved, other case


@pytest.mark.parametrize('op,true_for', [
    ('=', {3}), ('!=', {2, 4}), ('<', {4}), ('>', {2}),
    ('<=', {3, 4}), ('>=', {2, 3})])
def test_comparisons_follow_7th_heavens_code(tmp_path, op, true_for):
    """ProfileItem.IsConfigActive compares `literal OP setting`."""
    esc = op.replace('<', '&lt;')
    nested = manifest(tmp_path, folder('<Option>X %s 3</Option>' % esc))
    attr = manifest(tmp_path, '<ModFolder Folder="F" ActiveWhen="X %s 3" />'
                    % esc)
    for m in (nested, attr):
        assert {v for v in (2, 3, 4)
                if iro.active_folders(m, {'X': v})} == true_for
        assert build._cond_option_ids(m.folders[0][1]) == {'X'}


def test_any_language_wildcards(tmp_path):
    for lang, want in (('EN', True), ('ANY', True), ('*', True), ('JA', False)):
        m = manifest(tmp_path, folder('<GameLanguage>%s</GameLanguage>' % lang))
        assert bool(iro.active_folders(m, {})) is want


def test_unknown_condition_is_recorded(tmp_path):
    assert manifest(tmp_path, folder('<Moon>full</Moon>')
                    ).unknown_conditions == {'Moon'}


@pytest.mark.parametrize('attrs,yes,no', [
    ('', ['1.0', '9'], []),
    ('Versions="1.0,1.2"', ['1.0', '1.00', '1.2'], ['1.1']),
    ('MinVersion="1.3"', ['1.3', '1.25', '2'], ['1.2']),
    ('MinVersion="2.0" MaxVersion="2.4"', ['2', '2.4'], ['1.9', '2.10']),
    ('Versions="1.0" MinVersion="2"', ['1.0', '2.1'], ['1.5']),
    ('MinVersion="1.3b"', ['0.1'], []),
])
def test_version_rules(tmp_path, attrs, yes, no):
    m = manifest(tmp_path, '<Compatibility><Require ModID="%s" %s>x</Require>'
                 '<Forbid ModID="%s" %s>x</Forbid></Compatibility>'
                 % (A, attrs, A, attrs))
    for rule in m.require_rules + m.forbid_rules:
        assert rule.mod_id == A
        assert all(rule.applies_to(v) for v in yes)
        assert not any(rule.applies_to(v) for v in no)
    assert len(m.require_rules) == len(m.forbid_rules) == 1


def test_translated_text_keeps_the_default_or_english(tmp_path):
    it = '<Name lang="it">Mia</Name>'
    assert manifest(tmp_path, '', name='<Name>Mine</Name>' + it).name == 'Mine'
    assert manifest(tmp_path, '', name=it + '<Name lang="en">Mine</Name>'
                    ).name == 'Mine'
