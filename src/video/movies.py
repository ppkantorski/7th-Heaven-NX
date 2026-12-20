"""
Movie conversion for the Switch port.

WHAT THE PORT PLAYS
===================
`exefs/main` asks for movies as

    %s/data/movies/%s.mp4

and the file it ships for `southmk` is:

    H.264 High profile, level 3.2, yuv420p, 1280x896, 15 fps, 242 frames
    AAC-LC 44100 Hz stereo, ~128 kbps
    mp4 container

PC FMV mods are not that. Cosmos FMV names its files `.avi`, but they are
actually WebM: VP8 video with Vorbis audio, because FFNx decodes movies with
its own ffmpeg build and does not care about the container. Handing one of
those to the Switch port gets you nothing -- there is no VP8 decoder and no
matroska demuxer in it.

So the mod's video has to be re-encoded into the shape the port already
plays. That is what this module does, using ffmpeg.

FRAME RATE
==========
Whatever the mod ships is what gets built. A 30 fps FMV pack is installed for
the 30 fps, and there is no setting to throw that away.

This was briefly a question because FF7 hands the current movie frame to game
code and the field module uses it to sync what it draws over a playing movie,
so a 30 fps replacement makes that counter run twice as fast. FFNx hit the
same thing and dealt with it in `ceil(movie_fps / 15.0f)`, which it applies to
the opening movie's music cue and its own widescreen keyframes -- and nowhere
else. It never divides the frame counter back down. High-fps movies have been
feeding FF7 doubled frame numbers on PC for years, so the game tolerates it.

QUALITY
=======
H.264 at the quality level the user picks. TRUE LOSSLESS IS NOT OFFERED, and
that is a hardware limit rather than a preference:

    $ x264 --profile high --crf 0
    x264 [error]: high profile doesn't support lossless

Lossless H.264 requires the High 4:4:4 Predictive profile. Encoding this
project's 16-second reference clip that way produces a 34.8 MB file in a
profile the Switch's video decoder does not handle, against 7.5 MB for the
file the port itself ships. It would not play.

WHERE THE PICTURE ACTUALLY LANDS  (measured out of exefs/main, 1.03_5)
=====================================================================
Movies are not blitted; they are a textured quad, and the port draws that
quad into a fixed-size surface. Every number below was read out of the
module -- the addresses are module offsets and `tests/test_movie_scale.py`
asserts the instruction words at each one, so a different build fails the
test instead of silently scaling to the wrong size.

    +0x10FB090   mov w0,#0x500   ; screen width   = 1280, HARDCODED
    +0x10FB0A0   mov w0,#0x2D0   ; screen height  =  720, HARDCODED

`gfx_drv_init` (+0x10D5150) manufactures a 4:3 logical width from that and
supersamples it by 1.5:

    logical width  = 720 * 4/3 = 960      (+0x10D5284 magic /240, +0x10D52A4)
    render target  = 960 * 1.5 = 1440     (+0x10D528C fmov s0,#1.5)
                     720 * 1.5 = 1080

So the scene render target is 1440x1080 and the panel is 1280x720.

There are TWO movie draw paths, and they draw into different surfaces:

  * IN-GAME (`fw_movie_update` +0x10F1590 -> +0x10DE7C0).  The quad is built
    in FF7's own 640x480 coordinate space:

        width  = 640.0                     (+0x10DE81C  mov w11,#0x44200000)
        height = 640.0 * h / w, capped at 480.0
                                           (+0x10DE82C  mov w10,#0x43F00000)

    `gfx_drv_setviewport` (+0x10D6760) scales that space onto the render
    target by 1440/640 = 1080/480 = 2.25, so the movie occupies

        1440 x min(1440 * h / w, 1080)     DEVICE PIXELS

  * FULL SCREEN (the port's own player, +0x6100 -> +0x10E0390).  This one
    binds the BACK BUFFER, not the render target, and fits the quad to the
    panel's aspect (+0x10E04CC reads screen w/h):

        720 * w/h  x  720                  DEVICE PIXELS

The largest a movie is ever drawn is therefore 1440x1080, and for the
1280x896 shape the port itself ships it is 1440x1008.

WHY THAT MATTERS -- THIS IS THE DOWNSCALE
=========================================
`romfs/shaders/video_p.glsl` does exactly ONE `texture()` fetch per plane.
There is no reconstruction filter and no mip chain anywhere in the movie
path, so a movie LARGER than the box above is minified by plain bilinear:
four texels per output pixel regardless of how many texels the pixel really
covers. At around 2x minification -- a 2880x2016 or even a 1920x1344 pack --
that discards most of the source and aliases what is left, which is exactly
the "the file is huge but it looks low resolution" complaint. The project's
own `hd_video` shader deliberately fades ITSELF out when minifying, for the
same reason, so nothing downstream recovers it.

Resampling on the PC with Lanczos and shipping the size the console actually
draws is strictly better than shipping more pixels for the GPU to throw away
with a box filter. `FIT_DEFAULT` does that; `fit='native'` restores the old
"whatever the mod ships" behaviour for A/B.

COLOUR
======
The port's shader hardcodes the BT.709 limited-range matrix. FF7's FMVs are
320x224 standard definition, i.e. BT.601, and an upscale pack made from them
is BT.601 or tagged unspecified (which ffmpeg treats as BT.601). Decoding
BT.601 through a BT.709 matrix costs up to 39/255 on saturated colour while
leaving grey exact, so it reads as weak saturation rather than as a colour
bug. The conversion belongs at encode time, once, not in a shader that also
serves the port's own already-BT.709 files -- see
`shaders/hd_video/README-hd-video.txt`, which reached the same
conclusion and asked for it here.

So the ladder below is the playable range, measured on that clip (SSIM against
the source with frames aligned; the source is VP8 at 1.5 Mbps and the port's
own mp4 is 7.5 MB):

    crf 10   12.0 MB   0.99768      the practical ceiling
    crf 14    7.0 MB   0.99647      about the bitrate the port itself uses
    crf 18    4.2 MB   0.99509
    crf 23    2.3 MB   0.99282

The x264 preset stays at `veryfast` for all of them. Preset trades encoding
TIME for SIZE, not quality: `slow` at crf 12 scored 0.99763 in 7.58s and 8.8
MB, while `veryfast` at crf 10 scored HIGHER (0.99768) in 1.90s. Quality comes
from the crf, so that is what the setting moves.

Licensed under GPLv3
Copyright (c) 2026 ppkantorski
"""

import hashlib
import json
import os
import re
import shutil
import subprocess

# Containers a PC FMV mod might ship. `.avi` is on this list because that is
# what Cosmos FMV calls its WebM files; the extension is not evidence of
# anything and the contents are probed, never assumed.
MOVIE_EXT = {'.avi', '.mp4', '.webm', '.mkv', '.mov', '.mpg', '.mpeg', '.m4v'}

MOVIE_DIR = 'data/movies'

# --------------------------------------------------------------------------
# The port's movie geometry. Every constant here is MEASURED out of
# exefs/main -- see the module docstring for the address of each one, and
# tests/test_movie_scale.py for the assertions that keep them honest.
# --------------------------------------------------------------------------
SCREEN_W = 1280                 # +0x10FB090  mov w0,#0x500
SCREEN_H = 720                  # +0x10FB0A0  mov w0,#0x2D0
SUPERSAMPLE = 1.5               # +0x10D528C  fmov s0,#1.5
LOGICAL_W = SCREEN_H * 4 // 3   # 960  -- +0x10D5284 magic /240
TARGET_W = int(LOGICAL_W * SUPERSAMPLE)   # 1440  render target width
TARGET_H = int(SCREEN_H * SUPERSAMPLE)    # 1080  render target height
GAME_W, GAME_H = 640, 480       # +0x10DE81C / +0x10DE82C, the quad's space

# MEASURED ON HARDWARE, not derived. Four Atmosphere captures (two FMV, two
# field, 1280x720 each) all put the game's picture in exactly the same box:
#
#     x 160..1119   ->  960 wide     (a 4:3 pillarbox in a 1280 panel)
#     y  24..695    ->  672 tall     (FF7 draws 448 of its 480 rows)
#
# and a round-trip test -- resample the capture down to a candidate size and
# back up, and see what it costs -- found NO plateau below 960x672:
#
#     through  640x448   39-53 dB      so the frame is not a 640 upscale
#     through  800x560   42-56 dB
#     through  960x672   lossless      the frame is information-native here
#
# So the panel really is handed a 960x672 picture, and every FMV in the pack
# is 1280x896. 960*672 / (1280*896) = 0.5625: only 56% of the file's pixels
# can reach the screen, and the other 44% are discarded by video_p.glsl's
# single bilinear tap. THAT is "it does not look like the mp4".
#
# Nothing in the packer can widen this box -- it is 4:3 on a 720p panel.
# Only 16:9 would (1280x720 = 1.43x the pixels). What the packer CAN do is
# make the one resample that does happen a good one.
DISPLAY_W, DISPLAY_H = 960, 672

# Instruction words at the addresses above, as they are in the shipping
# module. The test reads these back; a build whose words differ has moved
# the geometry and must not be scaled to these numbers.
GEOMETRY_ASSERTS = {
    0x10FB090: 0x5280A000,      # mov w0, #0x500
    0x10FB0A0: 0x52805A00,      # mov w0, #0x2D0
    0x10D528C: 0x1E2F1000,      # fmov s0, #1.5
    0x10DE81C: 0x52A8840B,      # mov w11, #0x44200000   (640.0f)
    0x10DE82C: 0x52A87E0A,      # mov w10, #0x43F00000   (480.0f)
}

# Bump whenever the OUTPUT of an unchanged input changes. build.py puts this
# in the movie cache key. The 768px texture fix silently did nothing because
# its key carried the setting but not the code version; this is that lesson
# applied here.
# It is deliberately NOT bumped for the movie audio layers below. A movie
# with no layer is built by the same command with the same inputs and comes
# out byte for byte what it was, so bumping would re-encode the whole FMV set
# -- over a hundred files -- to produce the files already in the cache. What
# identifies a movie that DID gain a layer is the content hash of that layer,
# which build.py appends to the key only when there is one.
CONVERTER_VERSION = 'MOVIECONV-V2'


def audio_key_part(music=None, voice=None, balance=None):
    """
    The part of a movie's cache key that describes its audio layers.

    EMPTY when there are none, which is the point: the key of a movie nobody
    shipped audio for must be exactly the string it was before this existed,
    or introducing the feature re-encodes everything.
    """
    if not music and not voice:
        return ''
    if balance is None:
        balance = voice_balance_lu()
    return '|mu=%s|va=%s|lu=%g|lim=%g|prog=%g' % (
        source_key(music) if music else '-',
        source_key(voice) if voice else '-',
        balance if voice else 0.0,
        MOVIE_LIMITER_DB, MOVIE_PROGRAMME_LUFS)

# --------------------------------------------------------------------------
# THE MOVIE AUDIO LAYER
#
# FFNx does not only play a movie's own soundtrack. `ff7_prepare_movie`
# (src/movies.cpp) builds TWO audio paths beside the video file and
# `ff7_start_movie` plays both:
#
#     movies/<NAME>.ogg      replaces the movie's own audio entirely --
#                            `ffmpeg_prepare_movie(name, !has_ext_audio_file)`
#                            opens the video WITHOUT its audio stream when
#                            this file exists
#     movies/<NAME>_va.ogg   a voice layer, mixed on top, at volume 3.0f
#
# Both start with the picture and are stopped by `ff7_stop_movie`, so a track
# longer than its movie is simply cut off at the end.
#
# The Switch port has neither layer: it plays `data/movies/<name>.mp4` and
# whatever audio stream is inside it. So for as long as this packer has
# existed, every file under a mod's `movies/` folder has been counted as
# "FFNx audio with nowhere to go" and dropped -- which with Echo-S and Cosmo
# Memory installed is 15 voice tracks and 64 remastered soundtracks.
#
# There IS somewhere for them to go: the mp4 this module is building anyway.
# Muxing at build time is not an approximation of what FFNx does at play
# time, it is the same sum computed earlier, and it cannot drift in sync
# because there is only one clock left.
#
# THE VOICE LEVEL IS MEASURED, NOT COPIED.
#
# FFNx's 3.0f is a fixed gain into SoLoud's CLIP_ROUNDOFF soft clipper, and
# the tracks it is applied to are not uniform -- measured over Echo-S's own
# files the voice varies from -11.4 to -17.4 LUFS and the beds under them
# from -15.0 to -22.4 LUFS. A single constant on that spread is the same
# mistake the dialogue normalisation had to undo: it puts the voice 6 dB
# further forward in one scene than another for no reason but the recording.
#
# Also, the voice tracks already peak at 0 dBFS, so +9.5 dB of it is 12 dB of
# clipping. FFNx gets away with it because the soft clipper turns that into
# saturation rather than crackle, and the result is a voice that buries the
# movie.
#
# So instead the voice is placed a fixed number of LU ABOVE THAT MOVIE'S OWN
# AUDIO, measured per movie by EBU R128 -- whose gating means "the loudness
# of the speech", not of the silence between lines. For `southmk` that works
# out at +4.2 dB. The sum is then true-peak limited, because even at unity
# the two tracks together overshoot by 3.4 dB.
MOVIE_AUDIO_EXT = {'.ogg'}
VOICE_SUFFIX = '_va'
VOICE_BALANCE_ENV = 'SEVENTH_NX_MOVIE_VOICE_LU'
VOICE_BALANCE_LU = 6.0          # how far above the bed the voice sits
VOICE_MAX_GAIN_DB = 12.0        # never move a track further than this
# Two of the cutscenes Echo-S voices are SILENT -- `biskdead` and `monitor`
# have no audio stream in the mod's file or in the port's own. There is no
# bed to sit above, so the voice simply becomes the programme, and the level
# it should be at is the level the rest of the game's movies are at:
# 26 measurable movies out of the dump's own `data/movies` give
#
#     min -21.8   p25 -16.3   median -15.1   p75 -14.1   max -11.4 LUFS
#
# which is also, independently, where the dialogue and the music landed.
MOVIE_PROGRAMME_LUFS = -15.1
# The ceiling for the sum. `alimiter` limits SAMPLE peaks and an inter-sample
# peak runs higher, so this is not where the true peak lands. Measured over
# all 15 of Echo-S's cutscenes with their soundtracks under them:
#
#     limiter -1.0 dBFS    worst true peak  +0.2 dBTP   over full scale
#     limiter -2.0 dBFS    worst true peak  -0.8 dBTP   OK
#
# -2.0 it is. It is not held tighter than that because the material being
# mixed is already there: Cosmos' own `southmk` audio measures -0.8 dBTP and
# Echo-S's voice tracks peak at 0 dBFS. A mix quieter than both its sources
# would be a strange thing to insist on.
MOVIE_LIMITER_DB = -2.0


def voice_balance_lu():
    """The voice-over-bed offset in LU, overridable for a build."""
    raw = os.environ.get(VOICE_BALANCE_ENV)
    if raw is None or not raw.strip():
        return VOICE_BALANCE_LU
    try:
        value = float(raw)
    except ValueError:
        raise ValueError('%s=%r is not a number of LU'
                         % (VOICE_BALANCE_ENV, raw))
    if not -12.0 <= value <= 24.0:
        raise ValueError('%s=%g is outside the sane range'
                         % (VOICE_BALANCE_ENV, value))
    return value


def movie_audio_kind(filename):
    """
    `('voice'|'music', stem)` for a file under a mod's `movies/` folder, or
    None when it is not one of the two layers.

    A leading underscore is how these mods disable a file in place
    (`_OPENING.ogg`, `_BIKE.ogg`), and the game has no movie whose name
    begins with one, so those are not a layer.
    """
    stem, ext = os.path.splitext(os.path.basename(filename).lower())
    if ext not in MOVIE_AUDIO_EXT or not stem or stem.startswith('_'):
        return None
    if stem.endswith(VOICE_SUFFIX):
        stem = stem[:-len(VOICE_SUFFIX)]
        return ('voice', stem) if stem and not stem.startswith('_') else None
    return 'music', stem

# How the picture is sized.
#   fit      resample to the size the console actually draws (Lanczos, on the
#            PC) and never upscale -- the default, and the fix for "the file
#            is huge but it looks soft"
#   native   whatever the mod ships, which is what every build before V2 did
FIT_CHOICES = [
    ('screen', 'Fit to the displayed area — every pixel is a screen pixel'),
    ('fit',    'Fit to the render target'),
    ('native', 'Keep the mod’s resolution'),
]
FIT_DEFAULT = 'screen'
FIT_ENV = 'SEVENTH_NX_MOVIE_FIT'

# Colour matrix handling.
#   bt709    convert SD/untagged sources to BT.709 limited, which is what
#            romfs/shaders/video_p.glsl hardcodes -- the default
#   off      pass whatever the source carried through untouched (pre-V2)
COLOUR_CHOICES = [
    ('bt709', 'Convert to BT.709 — matches the port’s shader'),
    ('off',   'Leave the source’s colour alone'),
]
COLOUR_DEFAULT = 'bt709'
COLOUR_ENV = 'SEVENTH_NX_MOVIE_COLOUR'

# What ffprobe reports for a matrix that is BT.601 or is not tagged at all.
# ffmpeg treats unspecified SD content as BT.601, and so does the decoder in
# the port, so both land in the same bucket.
BT601_MATRICES = frozenset(('', 'bt470bg', 'smpte170m', 'smpte240m',
                            'unknown', 'unspecified', 'reserved', 'fcc'))


# Quality levels, best first. The numbers in the labels are what the 16-second
# reference clip encoded to, so the size implication is visible at the point of
# choosing rather than discovered after a 40-minute build.
QUALITY_LEVELS = [
    ('maximum',  10, 'Maximum \u2014 highest the console can play'),
    ('high',     14, 'High \u2014 matches the game\'s own bitrate'),
    ('balanced', 18, 'Balanced \u2014 about half the size'),
    ('small',    23, 'Smaller files'),
]
QUALITY_CRF = {name: crf for name, crf, _label in QUALITY_LEVELS}
QUALITY_DEFAULT = 'high'
QUALITY_ENV = 'SEVENTH_NX_MOVIE_QUALITY'
# Explicit tool paths, for a launcher that sanitises PATH. SEVENTH_NX_FFMPEG
# is already `audio_dat`'s supported override, so the movie converter reuses it
# rather than inventing a second name, and infers the adjacent ffprobe so a
# headless build uses one coherent toolchain.
FFMPEG_ENV = 'SEVENTH_NX_FFMPEG'
FFPROBE_ENV = 'SEVENTH_NX_FFPROBE'

# Target encode, taken from the port's own southmk.mp4 rather than invented.
TARGET_VCODEC = 'libx264'
TARGET_PROFILE = 'high'
TARGET_PIX_FMT = 'yuv420p'
TARGET_ACODEC = 'aac'
TARGET_ARATE = 44100
TARGET_ACHANNELS = 2
TARGET_ABITRATE = '128k'
# The port's file is level 3.2. Switch hardware decodes far above that, but a
# conversion that lands above this is a sign something is wrong with the
# source (an enormous resolution, a silly frame rate) and is worth saying out
# loud rather than shipping.
LEVEL_WARN_ABOVE = 41


class MissingFFmpeg(Exception):
    pass


def _tool(name):
    """Resolve an FFmpeg tool, honouring the explicit overrides above."""
    env_name = FFMPEG_ENV if name == 'ffmpeg' else FFPROBE_ENV
    explicit = os.environ.get(env_name)
    if explicit and os.path.isfile(explicit):
        return explicit
    if name == 'ffprobe':
        ffmpeg = os.environ.get(FFMPEG_ENV)
        if ffmpeg:
            sibling = os.path.join(os.path.dirname(ffmpeg),
                                   'ffprobe.exe' if os.name == 'nt'
                                   else 'ffprobe')
            if os.path.isfile(sibling):
                return sibling
    return shutil.which(name)


_CFR_FLAG = None


def _cfr_flag():
    """
    The constant-frame-rate flag this ffmpeg understands: `-fps_mode` or
    `-vsync`.

    `-vsync` is deprecated from FFmpeg 5 and REMOVED in FFmpeg 9; `-fps_mode`
    is its per-output replacement and does not exist before FFmpeg 5. Neither
    one is safe to hardcode, and getting it wrong is not a warning -- the
    conversion fails outright, or (worse, on an older build that ignores the
    unknown option) produces a variable-frame-rate mp4, which would make
    `get_movie_frame` mean something different every run.

    So it is asked, once, and cached. `-fps_mode` is preferred when both are
    available because that is the direction ffmpeg is moving.
    """
    global _CFR_FLAG
    if _CFR_FLAG is not None:
        return _CFR_FLAG
    _CFR_FLAG = '-vsync'
    ffmpeg = _tool('ffmpeg')
    if ffmpeg:
        try:
            helped = _run([ffmpeg, '-hide_banner', '-h', 'full'])
            text = (helped.stdout or '') + (helped.stderr or '')
            if '-fps_mode' in text:
                _CFR_FLAG = '-fps_mode'
        except OSError:
            pass
    return _CFR_FLAG


def have_ffmpeg():
    return bool(_tool('ffmpeg') and _tool('ffprobe'))


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe(path):
    """
    Return what actually matters about a video file, or None if it is not one.

        {'vcodec', 'acodec', 'width', 'height', 'fps' (Fraction-ish float),
         'fps_exact' ('15/1'), 'nb_frames', 'duration', 'has_audio',
         'profile', 'level', 'pix_fmt'}
    """
    ffprobe = _tool('ffprobe')
    if not ffprobe:
        raise MissingFFmpeg('ffprobe not found')
    p = _run([ffprobe, '-v', 'error', '-print_format', 'json',
              '-show_format', '-show_streams', path])
    if p.returncode != 0:
        return None
    try:
        data = json.loads(p.stdout)
    except ValueError:
        return None
    v = next((s for s in data.get('streams', ())
              if s.get('codec_type') == 'video'), None)
    if v is None:
        return None
    a = next((s for s in data.get('streams', ())
              if s.get('codec_type') == 'audio'), None)
    rate = v.get('r_frame_rate') or '0/1'
    try:
        num, den = (int(x) for x in rate.split('/'))
        fps = num / den if den else 0.0
    except ValueError:
        fps = 0.0
    dur = data.get('format', {}).get('duration') or v.get('duration')
    try:
        dur = float(dur)
    except (TypeError, ValueError):
        dur = None
    nb = v.get('nb_frames')
    try:
        nb = int(nb)
    except (TypeError, ValueError):
        nb = None
    def _dur(stream):
        try:
            return float(stream.get('duration'))
        except (TypeError, ValueError):
            return None

    return {
        'vcodec': v.get('codec_name'),
        'acodec': a.get('codec_name') if a else None,
        'width': v.get('width'),
        'height': v.get('height'),
        'fps': fps,
        'fps_exact': rate,
        'nb_frames': nb,
        'duration': dur,
        'has_audio': a is not None,
        'profile': v.get('profile'),
        'level': v.get('level'),
        'pix_fmt': v.get('pix_fmt'),
        'container': data.get('format', {}).get('format_name', ''),
        'vdur': _dur(v),
        'adur': _dur(a) if a else None,
        # Colour tags. Absent is the normal case for a mod's files and is
        # NOT the same as "correct" -- see colour_plan().
        'color_space': (v.get('color_space') or '').lower(),
        'color_range': (v.get('color_range') or '').lower(),
        'color_primaries': (v.get('color_primaries') or '').lower(),
        'color_transfer': (v.get('color_transfer') or '').lower(),
    }


def already_target(info, fit=None, colour=None):
    """
    True if a file is already exactly what the port plays, so copying it is
    better than re-encoding it (re-encoding is always a quality loss).

    `fit` and `colour` are the settings in force. They are part of the
    question: a 2560x1792 H.264/mp4 is the right CONTAINER and the wrong
    PICTURE, and copying it as-is was how a mod's oversized files reached
    the card untouched and got bilinear-minified on the console.
    """
    if info and fit is not None:
        if encode_size(info['width'], info['height'], fit)[2] != 'native':
            return False
    if info and colour is not None and colour_plan(info, colour)[2]:
        return False
    return bool(info
                and info['vcodec'] == 'h264'
                and info['pix_fmt'] == TARGET_PIX_FMT
                and (info['profile'] or '').lower() in ('high', 'main',
                                                        'baseline',
                                                        'constrained baseline')
                and 'mp4' in (info['container'] or '')
                and (not info['has_audio'] or info['acodec'] == 'aac'))


# x264 preset. Fixed, and deliberately not a second dial: preset trades
# encoding TIME for SIZE, not picture quality. Measured on the reference clip,
# `slow` at crf 12 scored SSIM 0.99763 in 7.58s, while `veryfast` at crf 10
# scored higher (0.99768) in 1.90s. Quality is the crf's job.
TARGET_PRESET = 'veryfast'


# --------------------------------------------------------------------------
# The opening movie's frame cue
#
# FF7's field loop reads the current movie frame every tick and, on the
# OPENING FIELD ONLY, compares it against a hardcoded constant:
#
#   0063C296  call 0x418613            ; get_movie_frame()
#   0063C29B  mov  word [0xCC0E10], ax ; current_movie_frame = it
#   0063C2A3  mov  cx, [0xCFF468]      ; field id
#   0063C2AA  cmp  ecx, 0x74           ; the opening field
#   0063C2AD  jne  skip
#   0063C2AF  movsx edx, word [0xCC0E10]
#   0063C2B6  cmp  edx, 0x6E0          ; <-- 1760, immediate at 0x63C2B8
#   0063C2BC  jne  skip
#                                      ; ...hand over to the field
#
# `get_movie_frame` returns the DECODED FRAME INDEX -- on Switch it is a
# native stub, `mov w0,#0xB00B0005; b 0xA510`, and on PC FFNx's replacement
# returns `movie_frame_counter` verbatim. Either way a 30 fps opening reaches
# frame 1760 in half the wall-clock time it takes at 15, and the field takes
# over while the movie is still running: the train scene appears over the top
# of a cutscene that has another minute to go.
#
# 1760 frames at 15 fps is 117.3 seconds, which is right at the end of the
# vanilla opening -- so the constant is a "the movie is nearly done" cue, and
# scaling it with the frame rate restores it to the same MOMENT.
#
# This is the only such constant in the executable: current_movie_frame has
# exactly two references in .text, the write above and this one comparison.
# FFNx patches the same value for the same reason
# (`opening_movie_music_start_frame * ceil(movie_fps / 15.0f)`).
#
# The address is DERIVED, never hardcoded -- see opening_cue_address() -- so
# it holds for both the Steam exe and the Switch 1.03_5 exe.
# The rate every movie is built at when 30 FPS FMV support is on. The game's
# movie frame counter is divided to match (ff7nx_dispatch.build_movie_frame_
# cave), and that divider is unconditional -- so a movie left at 15 fps would
# have its counter halved and desync the other way. Everything goes to 30.
NORMALISED_FPS = 30
NORMALISED_RATIO = 2          # 30 / VANILLA_MOVIE_FPS

OPENING_FIELD_ID = 0x74
OPENING_CUE_VANILLA = 1760
VANILLA_MOVIE_FPS = 15.0
OPENING_CUE_DERIVATION = ('main_loop -> field_main_loop -> '
                          'field_loop_sub_63C17F + 0x139')


def display_footprint(width, height):
    """
    (w, h) of the box the PANEL actually shows, measured (see DISPLAY_W).

    The picture area is a fixed 960x672 and a movie is aspect-fitted into
    it, so this is the largest number of real screen pixels a movie of this
    shape can ever occupy. Encoding to exactly this means every pixel in the
    file is a pixel on the panel and the GPU resamples nothing.
    """
    if not width or not height:
        return DISPLAY_W, DISPLAY_H
    ar = width / float(height)
    box_ar = DISPLAY_W / float(DISPLAY_H)
    if ar >= box_ar:
        return DISPLAY_W, int(round(DISPLAY_W / ar))
    return int(round(DISPLAY_H * ar)), DISPLAY_H


def device_footprint(width, height):
    """
    (w, h) in DEVICE PIXELS that a `width` x `height` movie covers on the
    console, taking the larger of the two draw paths per axis.

    In-game (`fw_movie_update` -> +0x10DE7C0) builds the quad in FF7's
    640x480 space as 640 x min(640*h/w, 480) and `gfx_drv_setviewport`
    scales that onto the 1440x1080 render target by 2.25.

    Full screen (+0x10E0390) fits the quad to the 1280x720 back buffer at
    full height.

    A movie may be played through either path -- `opening` goes through the
    field, `ending2` through the port's own player -- so the file has to
    satisfy the bigger of the two.
    """
    if not width or not height:
        return TARGET_W, TARGET_H
    ar = width / float(height)
    ingame_w = TARGET_W
    ingame_h = min(TARGET_W / ar, float(TARGET_H))
    fullscreen_h = float(SCREEN_H)
    fullscreen_w = SCREEN_H * ar
    return (int(round(max(ingame_w, fullscreen_w))),
            int(round(max(ingame_h, fullscreen_h))))


def _even(n):
    """Nearest even integer >= 2. yuv420p cannot represent an odd axis."""
    n = int(round(n))
    if n % 2:
        n += 1
    return max(2, n)


def encode_size(width, height, fit=FIT_DEFAULT):
    """
    The size to encode at.

    NEVER UPSCALES. Adding pixels the source does not have costs bitrate and
    buys nothing -- the reconstruction that magnifies a small movie belongs
    in `hd_video/video_p.glsl`, on the GPU, where it can see the real output
    footprint. This only ever removes pixels the console is going to throw
    away anyway, and it removes them with Lanczos instead of with the
    shader's single bilinear fetch.

    Returns (w, h, reason) where reason is 'native', 'fit' or 'odd'.
    """
    if not width or not height:
        return width, height, 'native'
    ew, eh = _even(width), _even(height)
    if fit not in ('fit', 'screen'):
        return ew, eh, ('odd' if (ew, eh) != (width, height) else 'native')
    dw, dh = (display_footprint(width, height) if fit == 'screen'
              else device_footprint(width, height))
    if width <= dw and height <= dh:
        return ew, eh, ('odd' if (ew, eh) != (width, height) else 'native')
    # One scale factor for both axes: the aspect ratio is the one thing the
    # draw path derives everything else from, so it must not move.
    k = min(dw / float(width), dh / float(height))
    ow, oh = _even(width * k), _even(height * k)

    # ALIGNMENT GUARD -- this is why the aspect ratio is not merely a
    # cosmetic concern.
    #
    # Movies are not always fullscreen. FF7 plays them UNDER a live field:
    # 3D models walk about on top of a playing movie and the scene has to cut
    # between the two without the picture jumping. The quad the port builds
    # is
    #
    #     640 x min(640 * h / w, 480)          (+0x10DE7C0)
    #
    # anchored at y = 0. Its HEIGHT is derived from h/w, so any change to the
    # aspect ratio moves the movie's bottom edge relative to the field drawn
    # over it. Rounding each axis to even independently can do that by itself
    # on a source whose dimensions are not both divisible by the scale.
    #
    # So: measure the shift the resample would cause, in the game's own
    # units, and refuse the resample rather than introduce it. Half a game
    # unit is about one device pixel, which is the point at which a hard edge
    # in the movie stops landing on the same row as the field's.
    shift = abs(GAME_W * (oh / float(ow)) - GAME_W * (height / float(width)))
    if shift > 0.25:
        return _even(width), _even(height), 'native'
    return ow, oh, 'fit'


def colour_plan(info, colour=COLOUR_DEFAULT):
    """
    (in_matrix, in_range, convert) for swscale, or (None, None, False).

    `romfs/shaders/video_p.glsl` hardcodes BT.709 limited range. A source
    that is BT.601 or untagged decodes through the wrong matrix; a source
    that is full range decodes through the wrong range. Both are fixed here,
    once, rather than in a shader that also serves the port's own files.
    """
    if colour != 'bt709' or not info:
        return None, None, False
    space = info.get('color_space') or ''
    rng = info.get('color_range') or ''
    in_matrix = 'bt709' if space == 'bt709' else 'bt601'
    in_range = 'pc' if rng in ('pc', 'full') else 'tv'
    convert = (in_matrix != 'bt709') or (in_range != 'tv')
    return in_matrix, in_range, convert


def video_filter(info, fit=FIT_DEFAULT, colour=COLOUR_DEFAULT):
    """
    The -vf argument, and the (w, h, reason) it resolves to.

    There is always exactly one `scale`, so there is exactly one resample:
    chaining a size change and a colour change through two scale filters
    would resample twice for no reason.
    """
    w, h, reason = encode_size(info['width'], info['height'], fit)
    in_matrix, in_range, convert = colour_plan(info, colour)
    opts = ['%d' % w, '%d' % h]
    if reason == 'fit':
        # Lanczos, because this is a real minification. bilinear/bicubic at
        # 0.75x and below start losing the detail the whole exercise is
        # about, and the GPU is already the thing doing a bad job of it.
        opts.append('flags=lanczos')
    if convert:
        opts.append('in_color_matrix=%s' % in_matrix)
        opts.append('out_color_matrix=bt709')
        opts.append('in_range=%s' % in_range)
        opts.append('out_range=tv')
    return 'scale=' + ':'.join(opts), (w, h, reason)


def crf_for(quality):
    """crf for a quality name, falling back to the default rather than
    raising: an unrecognised value in settings.json should not stop a build."""
    return QUALITY_CRF.get(quality, QUALITY_CRF[QUALITY_DEFAULT])


_LOUDNESS_I = re.compile(r'"input_i"\s*:\s*"(-?[0-9.]+)"')


def loudness(path, stream=None):
    """
    EBU R128 integrated loudness of one audio track, in LUFS, or None.

    `stream` picks an input's audio when the file also has video. Returns
    None for anything that cannot be measured or is effectively silent, and
    the caller then leaves the level alone rather than guessing.
    """
    tool = _tool('ffmpeg')
    if not tool or not path or not os.path.exists(path):
        return None
    cmd = [tool, '-hide_banner', '-nostdin', '-i', path]
    if stream:
        cmd += ['-map', stream]
    cmd += ['-af', 'loudnorm=print_format=json', '-f', 'null', '-']
    probe = subprocess.run(cmd, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True)
    if probe.returncode:
        return None
    found = _LOUDNESS_I.search(probe.stderr)
    if not found:
        return None
    try:
        value = float(found.group(1))
    except ValueError:
        return None
    return None if value <= -60.0 else value


def voice_gain_db(bed_lufs, voice_lufs, balance=None):
    """
    How far to move a voice track so it sits `balance` LU above its bed.

    Either measurement missing means the level is left exactly as the mod
    recorded it: an unmeasurable track is still a track, and a guessed gain
    on it would be worse than none. See THE MOVIE AUDIO LAYER above.
    """
    if bed_lufs is None or voice_lufs is None:
        return 0.0
    if balance is None:
        balance = voice_balance_lu()
    wanted = (bed_lufs + balance) - voice_lufs
    return max(-VOICE_MAX_GAIN_DB, min(VOICE_MAX_GAIN_DB, wanted))


def source_key(path, extra=''):
    """
    Cache identity for a source file: its CONTENT, not its timestamp.

    Extracting an .iro again rewrites every file with a new mtime, which under
    an mtime-based key would throw away a whole FMV pack's worth of encoding
    for files that are byte-for-byte what they were. Hashing costs about
    0.03s for a 7.5 MB movie against seconds to re-encode it.
    """
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    h.update(('|' + extra).encode())
    return h.hexdigest()[:20]


def convert(src, dest, vanilla=None, quality=QUALITY_DEFAULT,
            preset=TARGET_PRESET, target_fps=None, fit=FIT_DEFAULT,
            colour=COLOUR_DEFAULT, music=None, voice=None,
            voice_balance=None, mute=False, log=lambda *_: None):
    """
    Write `dest` (.mp4) from `src`, in the shape the Switch port plays.

    `vanilla` is the port's own file for this movie, when there is one. It is
    used as an audio donor when the mod's file is silent but the original was
    not -- an FMV pack may rebuild the picture only, and a replacement that
    arrived without its soundtrack would be a silent cutscene.

    `music` and `voice` are FFNx's two movie-audio layers, if the mods
    shipped them: `music` REPLACES this movie's soundtrack and `voice` is
    mixed on top at a measured level. See THE MOVIE AUDIO LAYER.

    `mute` writes the picture only, whatever sound the inputs have. See
    MOVIES THE GAME LOOPS HAVE NO SOUND.

    Returns a dict describing what happened, or raises.
    """
    if not have_ffmpeg():
        raise MissingFFmpeg('ffmpeg and ffprobe are required to convert movies')

    info = probe(src)
    if info is None:
        raise ValueError('%s is not a video file ffprobe understands' % src)
    van = probe(vanilla) if vanilla and os.path.exists(vanilla) else None

    # `target_fps` forces the output rate. It is used by 30 FPS FMV support
    # to bring the WHOLE movie set to one rate: a mod's 30 fps files pass
    # through untouched, and a 15 fps file is frame-doubled -- duplicate
    # frames cost almost nothing in H.264 (the reference clip went 7.53 MB at
    # 15 fps to 6.64 MB at 30) and the running time is unchanged.
    fps = str(target_fps) if target_fps else info['fps_exact']
    crf = crf_for(quality)

    # `music` REPLACES the movie's own audio, exactly as FFNx does by opening
    # the video without its audio stream. So it also settles the borrow: a
    # picture-only mod file that has been given a soundtrack does not need
    # the original's.
    if music and not os.path.exists(music):
        music = None
    if voice and not os.path.exists(voice):
        voice = None
    if mute:
        music = voice = None
    borrow_audio = (not info['has_audio']) and van is not None \
        and van['has_audio'] and not music and not mute

    # Which input is the BED -- the thing the voice is balanced against and
    # the thing that is heard when there is no voice.
    inputs = [src]
    if borrow_audio:
        inputs.append(vanilla)
        # The third element is the map used to MEASURE the bed, and the
        # measurement opens that file on its own -- so it is stream 0 of it,
        # not the index this command gives it.
        bed = ('1:a:0', vanilla, '0:a:0')
    elif music:
        bed = (None, music, None)      # index filled in below
    elif info['has_audio'] and not mute:
        bed = ('0:a:0', src, '0:a:0')
    else:
        bed = None
    if music:
        inputs.append(music)
        bed = ('%d:a:0' % (len(inputs) - 1), music, None)
    voice_index = None
    if voice and bed is not None:
        inputs.append(voice)
        voice_index = len(inputs) - 1
    solo_voice = False
    if voice and bed is None:
        # A SILENT cutscene with a voice track: `biskdead` and `monitor` have
        # no audio stream in the mod's file or in the port's own. There is
        # nothing to sit above, so the voice becomes the programme -- and is
        # levelled to where the rest of the game's movies are, rather than
        # left wherever it was recorded. `monitor`'s track is at -26.8 LUFS,
        # which would be a whispered line in an otherwise silent scene.
        inputs.append(voice)
        bed = ('%d:a:0' % (len(inputs) - 1), voice, '0:a:0')
        solo_voice = True

    gain = 0.0
    bed_lufs = voice_lufs = None
    if solo_voice:
        voice_lufs = loudness(voice)
        if voice_lufs is not None:
            gain = max(-VOICE_MAX_GAIN_DB,
                       min(VOICE_MAX_GAIN_DB,
                           MOVIE_PROGRAMME_LUFS - voice_lufs))
    elif voice_index is not None:
        bed_lufs = loudness(bed[1], bed[2])
        voice_lufs = loudness(voice)
        gain = voice_gain_db(bed_lufs, voice_lufs, voice_balance)

    vf, (want_w, want_h, fit_reason) = video_filter(info, fit, colour)
    colour_convert = colour_plan(info, colour)[2]

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + '.part.mp4'

    cmd = [_tool('ffmpeg'), '-y', '-nostdin', '-loglevel', 'error']
    for path in inputs:
        cmd += ['-i', path]
    cmd += ['-map', '0:v:0']
    if voice_index is not None:
        # amix with normalize=0 SUMS; the default divides by the number of
        # inputs, which would quietly halve the movie. `duration=longest`
        # plus the `-shortest` below is FFNx's behaviour exactly: both start
        # with the picture and whichever outlasts it is cut off at the end.
        #
        # Both legs are forced to the SAME rate and layout before the mix.
        # Two of Echo-S's voice tracks are mono (`BRGNVL_VA`, `JENOVA_E_VA`)
        # and they are all 48 kHz over 44.1 kHz movies, so leaving the
        # conversion to whatever ffmpeg inserts would make the result depend
        # on which file happened to be first.
        shape = 'aresample=%d,aformat=sample_fmts=fltp:channel_layouts=%s' % (
            TARGET_ARATE, 'stereo' if TARGET_ACHANNELS == 2 else 'mono')
        filtergraph = (
            '[%s]%s[bed];'
            '[%d:a:0]volume=%.2fdB,%s[vo];'
            '[bed][vo]amix=inputs=2:duration=longest:dropout_transition=0'
            ':normalize=0,alimiter=limit=%.6f:level=disabled,'
            'asetpts=N/SR/TB[aout]'
            % (bed[0], shape, voice_index, gain, shape,
               10.0 ** (MOVIE_LIMITER_DB / 20.0)))
        cmd += ['-filter_complex', filtergraph, '-map', '[aout]']
    elif bed is not None:
        cmd += ['-map', bed[0]]
    else:
        cmd += ['-an']

    cmd += ['-c:v', TARGET_VCODEC,
            '-profile:v', TARGET_PROFILE,
            '-pix_fmt', TARGET_PIX_FMT,
            '-preset', preset,
            '-crf', str(crf),
            '-r', fps,
            # CFR, so the frame count is exactly duration * fps and the port's
            # frame numbering is predictable. A variable-frame-rate mp4 would
            # make `get_movie_frame` mean something different every run.
            _cfr_flag(), 'cfr',
            # One scale filter, doing all of: even dimensions (yuv420p
            # cannot represent an odd axis), the fit to the console's drawn
            # size, and the colour matrix. See video_filter().
            '-vf', vf]
    if colour_convert:
        # Tag the result as what it now is. The port's shader does not read
        # these, but ffprobe does, and "check the built file" is how this
        # gets verified without a hardware test.
        cmd += ['-colorspace', 'bt709', '-color_primaries', 'bt709',
                '-color_trc', 'bt709', '-color_range', 'tv']
    if bed is not None:
        cmd += ['-c:a', TARGET_ACODEC, '-b:a', TARGET_ABITRATE,
                '-ar', str(TARGET_ARATE), '-ac', str(TARGET_ACHANNELS),
                # Rebuild the audio timeline from the sample count.
                #
                # Not cosmetic. A mod's audio arrives with whatever timebase
                # its encoder chose -- a 30 fps VP8/Vorbis source carried its
                # audio on a 32/11025 timebase -- and re-encoding straight
                # from that produced an mp4 whose AAC track claimed 77
                # SECONDS of presentation time for 16 seconds of samples.
                # The picture was perfect and the file looked normal in a
                # directory listing; the sound would have come apart from it
                # within a second.
                #
                # `asetpts=N/SR/TB` discards the incoming timestamps and
                # derives each one from the output sample index instead,
                # which is exactly right here because the audio is never
                # sped up or slowed down -- even the retime option changes
                # only which video frames are kept, not the running time.
                #
                # `aresample=async=1` is the usual reach for this and is
                # deliberately NOT used: on the file above it left the
                # broken timeline in place (77.18s), and putting it in front
                # of asetpts reintroduced the fault, because asetpts then
                # works in the timebase aresample chose.
                #
                # When a voice layer is being mixed the same `asetpts` is the
                # last link of the filter_complex instead: `-af` cannot be
                # applied to a stream that came out of one.
                ]
        if voice_index is None:
            chain = 'asetpts=N/SR/TB'
            if solo_voice and gain:
                # The lone voice track, levelled to programme loudness. The
                # limiter is the same one the mix uses and for the same
                # reason: these tracks already peak at full scale.
                chain = ('volume=%.2fdB,alimiter=limit=%.6f:level=disabled,%s'
                         % (gain, 10.0 ** (MOVIE_LIMITER_DB / 20.0), chain))
            cmd += ['-af', chain]
        # Do not let a shorter audio track extend the video, or a longer one
        # pad it: the picture decides the length. This is also what cuts a
        # voice track that outlasts its movie, which is what FFNx's
        # `ff7_stop_movie` does to it.
        cmd += ['-shortest']
    cmd += ['-map_metadata', '-1', '-movflags', '+faststart', tmp]

    p = _run(cmd)
    if p.returncode != 0 or not os.path.exists(tmp):
        if os.path.exists(tmp):
            os.remove(tmp)
        raise RuntimeError('ffmpeg failed on %s:\n%s'
                           % (os.path.basename(src), p.stderr.strip()[-800:]))

    out = probe(tmp)
    if out is None or out['vcodec'] != 'h264':
        os.remove(tmp)
        raise RuntimeError('conversion of %s did not produce H.264'
                           % os.path.basename(src))
    # The picture is authoritative; the sound has to agree with it. A track
    # whose timestamps say something wildly different from the video is the
    # failure described above, and it must not reach an SD card silently.
    if out['adur'] and out['vdur'] and abs(out['adur'] - out['vdur']) > 1.0:
        os.remove(tmp)
        raise RuntimeError(
            'converted %s has %0.2fs of video but an audio track timestamped '
            'at %0.2fs -- the source audio timeline could not be normalised'
            % (os.path.basename(src), out['vdur'], out['adur']))
    # A log line saying a size was requested is not evidence the encoder
    # produced it. Check the artifact.
    if (out['width'], out['height']) != (want_w, want_h):
        os.remove(tmp)
        raise RuntimeError(
            'converted %s came out %dx%d but %dx%d was requested -- the '
            'scale filter did not do what the command said'
            % (os.path.basename(src), out['width'], out['height'],
               want_w, want_h))
    if out['level'] and out['level'] > LEVEL_WARN_ABOVE:
        log('    ! %s encoded at H.264 level %.1f (the game\'s own files are '
            '3.2) -- check it plays' % (os.path.basename(dest),
                                        out['level'] / 10.0))
    os.replace(tmp, dest)

    return {
        'src': info, 'out': out, 'vanilla': van,
        'fps': fps, 'quality': quality, 'crf': crf,
        'doubled': bool(target_fps) and info['fps'] < target_fps - 0.01,
        'borrowed_audio': borrow_audio,
        'muted': bool(mute) and info['has_audio'],
        'music': music, 'voice': voice,
        'voice_gain': gain if (voice_index is not None or solo_voice)
        else None,
        'voice_is_programme': solo_voice,
        'bed_lufs': bed_lufs, 'voice_lufs': voice_lufs,
        'fit': fit, 'fit_reason': fit_reason,
        'colour': colour, 'colour_converted': colour_convert,
        'drawn': device_footprint(info['width'], info['height']),
    }


def describe_drawn(info):
    """One line for the build log: what the console will actually draw."""
    if not info or not info['width']:
        return 'unknown'
    dw, dh = device_footprint(info['width'], info['height'])
    ratio = info['width'] / float(dw)
    if ratio > 1.02:
        verdict = 'minified %.2fx by the GPU unless it is resampled' % ratio
    elif ratio < 0.98:
        verdict = 'magnified %.2fx (hd_video shader reconstructs it)' \
            % (1.0 / ratio)
    else:
        verdict = '1:1'
    return '%dx%d drawn, %s' % (dw, dh, verdict)


def describe_source(info):
    """One line for the build log."""
    if not info:
        return 'unreadable'
    a = ('%s %dch' % (info['acodec'], 0)) if False else (info['acodec'] or 'no audio')
    return '%s/%s %dx%d @%.6g fps, %s' % (
        re.sub(r',.*', '', info['container'] or '?'), info['vcodec'],
        info['width'] or 0, info['height'] or 0, info['fps'], a)


# ---------------------------------------------------------------------------
# BUILD 618z6/7. THE LOOP POINT OF last4_2 / last4_3.
#
# These two are the background-movie loops of las4_2 / las4_3 (BGMOVIE 1).
# The port's own files are 20 frames (every other movie on the cartridge is
# 15 fps). Cosmos FMV (30 fps) interpolated them to 2N-1 = 39 frames: every
# vanilla frame k is its frame 2k, with a new frame between each pair --
# EXCEPT between the last frame and the first, because the source is not a
# loop to the interpolator. Played as a loop, that wrap is one step twice as
# large as every other step (4.9 against ~2.7 per frame in last4_2's file).
#
# 618z6 appended the missing in-between as a 40th frame. Hardware 10-05
# (build 390), every captured frame identified against the movie's frames:
# each picture is held exactly two 60 Hz frames, frames 0..38 play in order,
# and frame 39 is NEVER shown -- the engine restarts the loop after decoded
# frame 38 whatever the file's length (the 39-frame file also showed 39
# pictures a loop). The loop is 39 frames long, so the fix has to be INSIDE
# 39 frames.
#
# 618z7: the 39 frames are re-timed so they cover one whole cycle evenly:
# frame j is the picture at t = j * 40/39 along the closed 40-step cycle
# (C0..C38, the wrap in-between, back to C0). Wrap step 4.9 -> 2.7
# (last4_2), 10.6 -> 6.3 (last4_3).
#
# 618z8 (no redistributed video): the re-timed loop is MADE AT BUILD TIME
# from the user's own Cosmos file, with ffmpeg alone (no shipped asset, no
# OpenCV). The source's first two frames are appended after it, the
# timestamps put the appended C0 two steps after C38 (pts = N, +1 from frame
# 39 on: the wrap is the one double step), and ffmpeg's motion-compensated
# interpolation (minterpolate, mci / aobmc / bidir) samples the cycle at
# 39 fps on a 40-per-second clock, i.e. t = j * 40/39; the first 39 frames
# are kept and re-stamped at 30 fps. Measured against 618z7's optical-flow
# frames: PSNR 49-56 dB (last4_2), 36-56 dB (last4_3); wrap step 10.9 /
# 23.8 against 10.6 / 25.3 (10-bit luma), the loop's median step ~9.7 /
# 22.7. The result is cached next to the movie cache, keyed by the
# source's SHA-1; it is only made when the source is the Cosmos FMV30 file
# measured on hardware (SHA-1 below, 39 frames). SEVENTH_NX_NO_LOOP_CLOSE=1
# disables.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# BUILD 926. MOVIES THE GAME LOOPS HAVE NO SOUND.
#
# Report (a player, lastmap, the floating party before Bizarro Sephiroth):
# every few seconds the picture and the voices stop for a few seconds, at
# even intervals, while the music or effects carry on.
#
# The movie opener (x86 0x40AFE5) asks the player to LOOP five movie numbers:
# disc 2's 0x2A and disc 3's 0x14, 0x15, 0x17, 0x1C -- white2, last4_2,
# last4_3, lastmap. In the game's own files all four are silent, and so are
# Cosmos FMV30's. Cosmo Memory has a soundtrack for lastmap, which the movie
# audio layer muxed in: the only one of the four to reach the console with
# sound.
#
# What the port's player does at a loop (read in the module, not measured on
# hardware): the end is state 9, set when the end-of-sound flag (+0x4CC) and
# the end-of-picture flag (+0x4CD) are both up (+0x112C88C / +0x112C8AC). A
# silent movie has +0x4CC up from the start, so only the last picture ends
# it. Neither flag is cleared by the restart (+0x112C580), only when a movie
# is prepared, so from the second pass on a movie WITH sound ends as soon as
# its sound is queued, while pictures are still in the decoder. The restart
# empties the picture list (+0x11319B0) before it flushes the decoder, so a
# late picture can be left at the head of the new pass; it is not due until
# the clock gets there (+0x11311B8), and fw_movie_update waits for it on the
# main thread. lastmap is 7.8 s long.
#
# So a looping movie is built as the game ships it: picture only.
# SEVENTH_NX_LOOP_MOVIE_SOUND=1 keeps the sound.
# ---------------------------------------------------------------------------
LOOPING_STEMS = ('last4_2', 'last4_3', 'lastmap', 'white2')
LOOP_SOUND_ENV = 'SEVENTH_NX_LOOP_MOVIE_SOUND'
LOOP_MUTE_TAG = 'loopmute1'


def loop_mute_wanted(stem):
    on = os.environ.get(LOOP_SOUND_ENV, '').strip().lower() in (
        '1', 'true', 'yes', 'on')
    return (not on) and stem.lower() in LOOPING_STEMS


LOOP_CLOSE_STEMS = ('last4_2', 'last4_3')
LOOP_CLOSE_ENV = 'SEVENTH_NX_NO_LOOP_CLOSE'
LOOP_CLOSE_TAG = 'loopclose3'
LOOP_CLOSE_SOURCES = {
    'last4_2': '9b8ff5d4c3dd34e78b6656b8de0a7f18849f7350',
    'last4_3': 'b2e299d6220f933551f1ced6759730e5e00e206e',
}
LOOP_CLOSE_FILTER = (
    "[0:v]split[a][b];[b]trim=end_frame=2,setpts=PTS-STARTPTS[c];"
    "[a][c]concat=n=2:v=1,settb=1/40,setpts='N+gte(N\\,39)',"
    "minterpolate=fps=39:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
    "trim=end_frame=39,settb=1/30,setpts=N")


def loop_close_wanted(stem):
    off = os.environ.get(LOOP_CLOSE_ENV, '').strip().lower() in (
        '1', 'true', 'yes', 'on')
    return (not off) and stem.lower() in LOOP_CLOSE_STEMS


def _sha1(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def loop_close(src, dest_dir=None, log=lambda *_: None, stem=None):
    """Path of the re-timed 39-frame loop for `src` (made with ffmpeg into
    `dest_dir`, once per source), or None when `src` is not the Cosmos file
    the fix is measured for or anything fails (the movie is then converted
    as it is)."""
    stem = (stem or os.path.splitext(os.path.basename(src))[0]).lower()
    want = LOOP_CLOSE_SOURCES.get(stem)
    ffmpeg = _tool('ffmpeg')
    if not want or not ffmpeg:
        return None
    if _sha1(src) != want:
        log('  %s: source is not the Cosmos FMV30 file the loop fix is made '
            'for -- left as it is' % stem)
        return None
    dest_dir = dest_dir or os.path.dirname(os.path.abspath(src))
    out = os.path.join(dest_dir, '%s.%s.%s.mkv' % (stem, LOOP_CLOSE_TAG,
                                                   want[:12]))
    if not os.path.exists(out):
        tmp = out + '.part.mkv'
        r = _run([ffmpeg, '-y', '-nostdin', '-loglevel', 'error', '-i', src,
                  '-filter_complex', LOOP_CLOSE_FILTER, '-an', '-r', '30',
                  '-c:v', 'ffv1',
                  '-pix_fmt', 'yuv420p10le', tmp])
        info = probe(tmp) if r.returncode == 0 else None
        n = _count_frames(tmp) if info else 0
        if not info or n != 39 or abs(info['fps'] - 30.0) > 0.01:
            log('  ! %s: loop re-time failed (%s) -- left as it is'
                % (stem, (r.stderr or 'frames %d' % n).strip()[:100]))
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
        os.replace(tmp, out)
    log('  %s: loop re-timed at build time (39 frames over one whole cycle, '
        'even step at the wrap)' % stem)
    return out


def _count_frames(path):
    ffprobe = _tool('ffprobe')
    if not ffprobe:
        return 0
    r = _run([ffprobe, '-v', 'error', '-count_frames', '-select_streams',
              'v:0', '-show_entries', 'stream=nb_read_frames', '-of',
              'default=nw=1:nk=1', path])
    try:
        return int((r.stdout or '').strip().splitlines()[0])
    except (ValueError, IndexError):
        return 0
