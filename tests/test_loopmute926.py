#!/usr/bin/env python3
"""BUILD 926: a movie the game loops is built without sound (lastmap)."""
import os as _nx_os, sys as _nx_sys  # BUILD 755: find src/ and put its modules on sys.path
_nx_root = _nx_os.path.dirname(_nx_os.path.abspath(__file__))
while not _nx_os.path.isfile(_nx_os.path.join(_nx_root, '7th_heaven_nx.py')) and _nx_root != _nx_os.path.dirname(_nx_root):
    _nx_root = _nx_os.path.dirname(_nx_root)
_nx_sys.path.insert(0, _nx_os.path.join(_nx_root, 'src'))
import nxpaths  # noqa: E402
nxpaths.install(tools=True)

import os
import subprocess
from types import SimpleNamespace

import pytest

import build
import movies

pytestmark = pytest.mark.skipif(not movies.have_ffmpeg(),
                                reason='needs ffmpeg')


def _clip(path, sound, freq=440):
    cmd = ['ffmpeg', '-y', '-nostdin', '-loglevel', 'error', '-f', 'lavfi',
           '-i', 'testsrc=size=320x224:rate=30:duration=1']
    if sound:
        cmd += ['-f', 'lavfi', '-i', 'sine=frequency=%d:duration=1' % freq,
                '-c:a', 'aac']
    subprocess.run(cmd + ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)],
                   check=True)
    return str(path)


def _pictures(path):
    r = subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-i',
                        str(path), '-map', '0:v', '-f', 'md5', '-'],
                       check=True, capture_output=True, text=True)
    return r.stdout


def _build(tmp, plan_movies, audio=None):
    sdout = tmp / 'sdout'
    romfs = sdout / 'romfs'
    os.makedirs(romfs, exist_ok=True)
    plan = SimpleNamespace(movies=plan_movies, movie_audio=audio or {},
                           opening_fps=None, opening_dims=None)
    lines, produced = [], []
    build._emplace_movies(plan, str(romfs), str(sdout), None, lines.append,
                          lambda *a: None, produced)
    out = {os.path.splitext(os.path.basename(p))[0]: p for p in produced}
    return out, lines


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv(build.MOVIE_CACHE_ENV, str(tmp_path / 'mcache'))
    monkeypatch.delenv(movies.LOOP_SOUND_ENV, raising=False)


def test_looped_movie_loses_its_sound_and_nothing_else(tmp_path):
    src = _clip(tmp_path / 'a.mp4', True)
    out, log = _build(tmp_path, {'lastmap': (src, 'm'), 'fallpl': (src, 'm')})
    assert not movies.probe(out['lastmap'])['has_audio']
    assert movies.probe(out['fallpl'])['has_audio']
    assert any('lastmap' in l and 'sound left out' in l for l in log)
    assert not any('fallpl' in l and 'sound left out' in l for l in log)


def test_the_picture_is_the_same_with_and_without_the_sound(tmp_path):
    src = _clip(tmp_path / 'a.mp4', True)
    for mute in (False, True):
        movies.convert(src, str(tmp_path / ('o%d.mp4' % mute)), target_fps=30,
                       mute=mute)
    assert movies.probe(str(tmp_path / 'o0.mp4'))['has_audio']
    assert not movies.probe(str(tmp_path / 'o1.mp4'))['has_audio']
    assert _pictures(tmp_path / 'o0.mp4') == _pictures(tmp_path / 'o1.mp4')


def test_old_cached_file_with_sound_is_not_reused(tmp_path, monkeypatch):
    src = _clip(tmp_path / 'a.mp4', True)
    monkeypatch.setenv(movies.LOOP_SOUND_ENV, '1')       # what v1.1.8 built
    out, _ = _build(tmp_path, {'lastmap': (src, 'm')})
    assert movies.probe(out['lastmap'])['has_audio']
    monkeypatch.delenv(movies.LOOP_SOUND_ENV)
    out, _ = _build(tmp_path, {'lastmap': (src, 'm')})
    assert not movies.probe(out['lastmap'])['has_audio']


def test_silent_loop_keeps_its_cache_entry(tmp_path, monkeypatch):
    src = _clip(tmp_path / 'a.mp4', False)
    monkeypatch.setenv(movies.LOOP_SOUND_ENV, '1')
    _build(tmp_path, {'white2': (src, 'm')})
    before = sorted(os.listdir(tmp_path / 'mcache'))
    monkeypatch.delenv(movies.LOOP_SOUND_ENV)
    _build(tmp_path, {'white2': (src, 'm')})
    assert sorted(os.listdir(tmp_path / 'mcache')) == before


def test_a_soundtrack_layer_is_not_added_to_a_loop(tmp_path):
    # the reported case: Cosmos' silent lastmap with Cosmo Memory's layer
    src = _clip(tmp_path / 'a.mp4', False)
    ogg = _clip(tmp_path / 'b.mp4', True, 600)
    layer = {(s, 'music'): (ogg, 'm') for s in ('lastmap', 'fallpl')}
    out, log = _build(tmp_path, {'lastmap': (src, 'm'), 'fallpl': (src, 'm')},
                      layer)
    assert not movies.probe(out['lastmap'])['has_audio']
    assert movies.probe(out['fallpl'])['has_audio']
    assert any('lastmap' in l and 'sound left out' in l for l in log)


def test_the_list_is_what_the_game_loops():
    assert set(movies.LOOPING_STEMS) == {'last4_2', 'last4_3', 'lastmap',
                                         'white2'}
