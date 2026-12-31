"""Music that follows the story. Claude writes a plan (chords, a tune, how full it is, where it stops); this plays it on recorded instruments."""
import functools
import json
import re
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, resample, sosfilt

import tune

SR = tune.SR
SOUNDS = Path(__file__).resolve().parent / "sounds"
PIANO = ["none", "single", "held", "flowing", "pulse", "bouncy"]
STRINGS = ["none", "soft", "full"]
LEADS = ["none", "piano", "violin", "cello"]
STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
KINDS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "m7": (0, 3, 7, 10), "maj7": (0, 4, 7, 11), "m9": (0, 3, 7, 10, 14), "maj9": (0, 4, 7, 11, 14), "add9": (0, 4, 7, 14), "madd9": (0, 3, 7, 14),
         "sus4": (0, 5, 7), "sus2": (0, 2, 7), "7sus4": (0, 5, 7, 10), "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9), "dim": (0, 3, 6), "dim7": (0, 3, 6, 9), "m7b5": (0, 3, 6, 10), "aug": (0, 4, 8), "9": (0, 4, 7, 10, 14)}


SILLY = {"laugh"}                               # scene sounds only for comic music: the laugh is a clarinet going wah-wah


class ScoreError(ValueError):
    pass


# ---------- reading the plan ----------
def pitch(name):
    """'C', 'F#', 'Bb' -> 0 to 11."""
    m = re.fullmatch(r"([A-G])([#b♯♭]?)", name)
    if not m:
        raise ScoreError(f"{name!r} isn't a note")
    return (STEP[m[1]] + {"": 0, "#": 1, "♯": 1, "b": -1, "♭": -1}[m[2]]) % 12


def chord(name):
    """'Bbmaj7/D' -> (bass 2, [10, 2, 5, 9])."""
    m = re.fullmatch(r"([A-G][#b♯♭]?)([^/]*)(?:/([A-G][#b♯♭]?))?", name.strip())
    kind = m and {"min": "m", "-": "m", "min7": "m7", "M7": "maj7", "Δ": "maj7", "sus": "sus4", "2": "sus2", "ø": "m7b5", "°": "dim", "+": "aug", "m(add9)": "madd9", "(add9)": "add9", "maj": ""}.get(m[2], m[2])
    if not m or kind not in KINDS:
        raise ScoreError(f"{name!r} isn't a chord this app can play")
    root = pitch(m[1])
    return pitch(m[3]) if m[3] else root, [(root + k) % 12 for k in KINDS[kind]]


def midi(name):
    m = re.fullmatch(r"([A-G][#b♯♭]?)(-?\d)", str(name).strip())
    if not m:
        raise ScoreError(f"{name!r} isn't a note such as A4")
    n = 12 * (int(m[2]) + 1) + pitch(m[1])
    return n - 12 if m[1] in ("Cb", "C♭") else n + 12 if m[1] in ("B#", "B♯") else n


def read(plan, beats):
    """Check Claude's plan against the scenes and bring it into shape. Small slips are mended; a missing scene or an unknown chord is an error."""
    got = {int(s.get("scene") or 0): s for s in plan.get("scenes") or [] if isinstance(s, dict)}
    scenes = []
    for i, n in enumerate(beats, 1):
        s = got.get(i)
        if not s:
            raise ScoreError(f"scene {i} has no music")
        chords, at = [], 0.0
        for c in s.get("chords") or []:
            d = min(max(.5, float(c.get("beats") or 0)), n - at)
            if d <= 0:
                break
            try:
                chord(c["name"])
            except ScoreError as e:
                raise ScoreError(f"scene {i}: {e}")
            chords.append((at, d, c["name"].strip()))
            at += d
        if not chords:
            raise ScoreError(f"scene {i} has no chords")
        a, d, name = chords[-1]
        chords[-1] = (a, n - a, name)
        notes = []
        for t in s.get("tune") or []:
            a, d = float(t.get("at") or 0), float(t.get("beats") or 1)
            if 0 <= a < n:
                try:
                    notes.append((a, max(.25, min(d, n - a + 1)), midi(t["note"])))
                except ScoreError as e:
                    raise ScoreError(f"scene {i}: {e}")
        stop = float(s.get("stop") or 0)
        choose = lambda k, allowed, other: s.get(k) if s.get(k) in allowed else other
        scenes.append(dict(chords=chords, tune=sorted(notes), piano=choose("piano", PIANO, "held"), strings=choose("strings", STRINGS, "none"), lead=choose("lead", LEADS, "none"),
                           level=max(.05, min(1.0, float(s.get("level") or .4))), stop=stop if 0 < stop < n else 0))
    return dict(scenes=scenes, ticks=max(0.0, min(1.0, float(plan.get("ticks") or 0))), cartoon=bool(plan.get("cartoon")))


# ---------- the instruments ----------
def ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def decode(path, more=()):
    p = subprocess.run([ffmpeg(), "-loglevel", "error", "-i", str(path), *more, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"], capture_output=True)
    if p.returncode or not p.stdout:
        raise ScoreError(f"Can't read the sound file {Path(path).name}")
    return np.frombuffer(p.stdout, "<f4").reshape(-1, 2).astype(np.float64)


@functools.lru_cache(8)
def recordings(which):
    index = json.loads((SOUNDS / "index.json").read_text(encoding="utf-8"))[which]
    x = decode(SOUNDS / f"{which}.ogg") * index["gain"]
    return [(n["note"], n["layer"], x[n["at"]:n["at"] + n["n"]]) for n in index["notes"]]


@functools.lru_cache(512)
def note(which, m, layer):
    """One note: the nearest recording, moved to the right pitch."""
    all_ = recordings(which)
    layer = layer if any(l == layer for _, l, _ in all_) else 1
    base, _, x = min((r for r in all_ if r[1] == layer), key=lambda r: abs(r[0] - m) + (.1 if r[0] < m else 0))
    return x if base == m else resample(x, int(len(x) / 2 ** ((m - base) / 12)))


class Hall:
    """Two tracks, dry and to the hall, that instruments are laid on."""

    def __init__(s, seconds, seed):
        s.r = np.random.default_rng(seed * 31 + 7)
        s.n = int(seconds * SR)
        s.dry, s.wet = np.zeros((2, s.n + SR * 9, 2))

    def lay(s, x, t, gain, pan=0.0, wet=.3):
        i = int(max(0, t) * SR)
        n = min(len(x), len(s.dry) - i)
        side = np.sqrt(2) * np.array([np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)])
        s.dry[i:i + n] += x[:n] * gain * side
        s.wet[i:i + n] += x[:n] * gain * wet * side

    def piano(s, m, t, hold, v, wet=.28):
        """v: how hard, 0 to 1. The note rings until the pedal is lifted after `hold` seconds."""
        x = note("piano", int(m), 2 if v > .62 else 1)
        n = min(len(x), int((hold + .45) * SR))
        x = x[:n].copy()
        e = min(int(.45 * SR), n)
        x[-e:] *= np.cos(np.linspace(0, np.pi / 2, e))[:, None] ** 2
        if v < .62:                                                    # soft: the felt takes the edge off
            x = sosfilt(butter(1, 1500 + 6500 * v, fs=SR, output="sos"), x, axis=0)
        s.lay(x, t + s.r.normal(0, .007), .16 + 1.1 * v ** 1.5, np.clip((m - 62) / 60, -.45, .45), wet)

    def bow(s, which, m, t, hold, level, pan=0.0, wet=.5, attack=.35, release=.7, layer=1):
        """A bowed note as long as needed: longer than the recording, it changes bow with a crossfade."""
        x, at, end = note(which, int(m), layer), 0.0, hold + release
        most = len(x) / SR - .9
        while at < end - .05:
            d = min(most, end - at)
            y = x[:int(d * SR)].copy()
            a = min(int((attack if at == 0 else .8) * SR), len(y) // 2)
            y[:a] *= np.sin(np.linspace(0, np.pi / 2, a))[:, None] ** (1 if at else 1.4)
            r = min(int((release if at + d >= end - .01 else .8) * SR), len(y) // 2)
            y[-r:] *= np.cos(np.linspace(0, np.pi / 2, r))[:, None]
            g = level((t + at + np.arange(0, len(y), 480) / SR)) if callable(level) else np.full(len(range(0, len(y), 480)), level)
            y *= np.interp(np.arange(len(y)), np.arange(0, len(y), 480), g)[:, None]
            s.lay(y, t + at, 1, pan, wet)
            if at + d >= end - .01:
                break
            at += d - .8

    def mix(s):
        """The room: a warm hall of about two and a half seconds, high sounds die away sooner."""
        n, t = int(2.8 * SR), np.arange(int(2.8 * SR)) / SR
        out = s.dry[:s.n].copy()
        for c in (0, 1):
            w = s.r.normal(0, 1, (3, n))
            ir = (sosfilt(butter(2, 500, fs=SR, output="sos"), w[0]) * np.exp(-t * 2.3) * 1.5 + sosfilt(butter(1, [500, 2500], "band", fs=SR, output="sos"), w[1]) * np.exp(-t * 2.9)
                  + sosfilt(butter(1, [2500, 7000], "band", fs=SR, output="sos"), w[2]) * np.exp(-t * 5.5) * .5) * np.minimum(t / .02, 1)
            ir = np.concatenate([np.zeros(int(.022 * SR)), ir / np.sqrt((ir ** 2).sum())])
            out[:, c] += .9 * fftconvolve(sosfilt(butter(1, 140, "high", fs=SR, output="sos"), s.wet[:, c]), ir)[:s.n]
        return out


# ---------- playing the plan ----------
def close_voices(pcs, before, low, high):
    """Notes for a chord between low and high that move as little as possible from the notes before."""
    out, free = [], list(dict.fromkeys(pcs))
    for b in before:
        best = min(((abs(12 * o + p - b), 12 * o + p) for p in (free or pcs) for o in range(1, 9) if low <= 12 * o + p <= high), default=None)
        if best:
            out.append(best[1])
            if best[1] % 12 in free:
                free.remove(best[1] % 12)
    return sorted(set(out))


def play(plan, beats, b, seed):
    """-> stereo sound of the whole reel. b: seconds per beat."""
    starts = np.concatenate([[0], np.cumsum(beats)]) * b
    h = Hall(starts[-1], seed)
    sc = plan["scenes"]
    # how loud, over time: every scene grows or falls towards the next one
    xs, ys = [0.0], [sc[0]["level"]]
    for i, s in enumerate(sc):
        xs.append((starts[i] + starts[i + 1]) / 2)
        ys.append(s["level"])
    level = lambda t: np.interp(t, xs, ys)

    spans = [(starts[i] + a * b, d * b, name, i) for i, s in enumerate(sc) for a, d, name in s["chords"]]
    quiet = lambda i, t: sc[i]["stop"] and t >= starts[i] + sc[i]["stop"] * b - .01
    limit = lambda i, t, d: min(d, starts[i] + sc[i]["stop"] * b - t) if sc[i]["stop"] else d

    # strings: four voices, a voice that keeps its note keeps its bow
    voices = [48, 57, 62, 69]
    going = [[] for _ in range(4)]
    for t, d, name, i in spans:
        bass, pcs = chord(name)
        if sc[i]["strings"] == "none" or quiet(i, t):
            continue
        d = limit(i, t, d)
        low = min((36 + bass, 48 + bass), key=lambda n: abs(n - voices[0]) + (4 if n < 38 else 0))
        upper = close_voices([p for p in pcs if p != bass] + [bass], voices[1:], 53, 79)
        upper = (upper + [upper[-1]] * 3)[:3]                          # two voices on one note is fine
        voices = [low, *upper[:3]]
        for k, m in enumerate(voices):
            full = sc[i]["strings"] == "full"
            if going[k] and going[k][-1][2] == m and going[k][-1][3] == full and abs(sum(going[k][-1][:2]) - t) < .02:
                going[k][-1][1] += d
            else:
                going[k].append([t, d, m, full])
    for k, part in enumerate(going):
        which = "cello" if k < 2 else "violins"
        for t, d, m, full in part:
            g = (.42, .26, .24, .27)[k] * (1.0 if full else .72)
            h.bow(which, m, t - .16, d + .16, lambda x, g=g: g * (.25 + .9 * level(x)), (.3, .12, -.18, -.38)[k], .55, attack=.55, release=.8, layer=2 if full else 1)
            if full and k in (0, 3):                                   # the octave below and above makes it wide
                h.bow(which, m - 12 if k == 0 and m >= 48 else m, t - .12, d + .12, lambda x, g=g: .5 * g * level(x), (.35, 0, 0, -.5)[k], .6, attack=.6, release=.8, layer=1)

    # the piano's left and right hand
    before = [57, 60, 65]
    for j, (t, d, name, i) in enumerate(spans):
        how, (bass, pcs) = sc[i]["piano"], chord(name)
        before = (close_voices(pcs, before, 55, 74) or before)
        before = (before + [before[-1] + 12])[:3] if len(before) < 3 else before
        if how == "none" or quiet(i, t):
            continue
        d = limit(i, t, d)
        v = lambda x, s=1.0: float(np.clip((.16 + .55 * level(x)) * s * (1 + h.r.normal(0, .05)), .08, .95))
        root = 36 + bass if bass >= 4 else 48 + bass
        ring = d + .12
        if how == "single":
            h.piano(root, t, ring, v(t, .85))
        elif how == "held":
            h.piano(root, t, ring, v(t))
            for k, m in enumerate(before):
                h.piano(m, t + .035 * (k + 1), ring, v(t, .72))
            if d > 2.9 * b:                                            # a soft answer in the middle of a long chord
                h.piano(before[1], t + 2 * b, ring - 2 * b, v(t, .5))
                h.piano(before[-1], t + 2 * b + .03, ring - 2 * b, v(t, .5))
        elif how == "flowing":
            fifth = root + 7 if (root + 7) % 12 in pcs else root + 12
            up = [root, fifth, *[m for m in before]]
            order = [0, 1, 2, 3, 4, 3, 2, 3]
            for k in range(int(round(d / b * 2))):
                x = t + k * b / 2
                h.piano(up[order[k % 8]], x, max(.5, t + ring - x), v(x, (1.0, .62, .66, .7, .74, .66, .6, .62)[k % 8]))
        elif how == "pulse":
            h.piano(root, t, ring, v(t))
            for k in range(int(round(d / b))):
                for m in before:
                    h.piano(m, t + k * b, b * 1.05, v(t + k * b, .6 if k % 2 else .7))
        elif how == "bouncy":
            for k in range(int(round(d / b))):
                x = t + k * b
                if k % 2 == 0:
                    h.piano(root if k % 4 == 0 else root + 7, x, b * .5, v(x))
                else:
                    for m in before:
                        h.piano(m, x, b * .28, v(x, .75))

    # the tune
    for i, s in enumerate(sc):
        for k, (a, d, m) in enumerate(s["tune"] if s["lead"] != "none" else []):
            t = starts[i] + a * b
            if quiet(i, t):
                continue
            end = i == len(sc) - 1 and k == len(s["tune"]) - 1
            if s["lead"] == "piano":
                h.piano(np.clip(m, 40, 96), t + .008, limit(i, t, d * b) + (3 if end else .5), float(np.clip(.36 + .5 * level(t) + h.r.normal(0, .025), .2, .95)), .34)
            else:
                lo, hi = (55, 88) if s["lead"] == "violin" else (38, 72)
                while m > hi:
                    m -= 12
                while m < lo:
                    m += 12
                swell = lambda x, t=t, d=d * b: (.34 + .55 * level(x)) * (.72 + .28 * np.sin(np.pi * np.clip((x - t) / max(d, .3), 0, 1))) * (1.4 if s["lead"] == "violin" else 1.25)
                h.bow(s["lead"], m, t - .10, limit(i, t, d * b) + .10, swell, -.08 if s["lead"] == "violin" else .1, .6, attack=.22, release=.35 if not end else 1.6)
    return h.mix()


def loudness(x):
    """Rough loudness over the parts that aren't quiet (the broadcast way: 400 ms windows, high-passed, gated), in dB."""
    y = sosfilt(butter(2, 100, "high", fs=SR, output="sos"), x, axis=0)
    n = int(.4 * SR)
    p = (y[:len(y) // n * n].reshape(-1, n, 2) ** 2).mean(1).sum(1) + 1e-12
    p = p[p > 1e-7]
    if not len(p):
        return -70.0
    p = p[p > p.mean() * .1]
    return float(10 * np.log10(p.mean()) - .7)


def master(x, target=-16.0):
    """To an even level for a phone, keeping the quiet moments quiet. Only the highest peaks are rounded off."""
    for _ in range(2):
        x = x * 10 ** ((target - loudness(x)) / 20)
        over = np.abs(x) > .7
        x = np.where(over, np.sign(x) * (.7 + .22 * np.tanh((np.abs(x) - .7) / .22)), x)
    return x


def compose(lines, b, seed, out, plan=None, track=None, start=0.0):
    """Write the sound of the reel: the plan played by the instruments, or a music file of the page owner, plus the small sounds of the scenes."""
    beats = [l["beats"] for l in lines]
    n = int(sum(beats) * b * SR)
    if track:
        music = decode(track, ("-ss", str(max(0.0, start)), "-t", str(n / SR)))
        music = np.concatenate([music, np.zeros((max(0, n - len(music)), 2))])[:n]
        ticks, cartoon = .5, True
        a = int(.4 * SR)
        music[:a] *= np.linspace(0, 1, a)[:, None]
    else:
        plan = read(plan, beats)
        music, ticks, cartoon = play(plan, beats, b, seed), plan["ticks"], plan["cartoon"]
    music = master(music)
    small = tune.small_sounds([dict(l, pops=l.get("pops", []) if ticks else [], sound=l.get("sound", "none") if cartoon or l.get("sound") not in SILLY else "none",
                                    hits=l.get("hits", []) if cartoon else [k for k in l.get("hits", []) if k[1] in ("whoosh", "swish")]) for l in lines], seed, b, pops=ticks)
    x = music + small[:n] * .55
    fade = min(int(1.6 * SR), n)
    x[-fade:] *= np.cos(np.linspace(0, np.pi / 2, fade))[:, None]
    x = np.clip(x, -.97, .97)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return n / SR
