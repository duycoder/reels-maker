"""Writes an original little tune that follows the story: playful, sad, tender, windup, finale."""
import wave

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

SR = 48000
MOODS = ["playful", "sad", "tender", "windup", "finale"]
SOUNDS = ["none", "thud", "crash", "clang", "ding", "ring", "steps", "laugh"]


def beat_length(seed):
    return [.60, .58, .62, .56][seed % 4]


# name: (bass, second bass, chord)
CH = {"F": (41, 48, (57, 60, 65)), "D7": (38, 45, (57, 60, 66)), "C7": (36, 43, (58, 64, 67)), "F7": (41, 48, (57, 63, 65)), "Bb": (46, 41, (58, 62, 65)),
      "Bo": (47, 41, (56, 62, 65)), "Dm": (38, 45, (57, 62, 65)), "Gm": (43, 38, (58, 62, 65)), "Am": (45, 40, (57, 60, 64)),
      "Fm": (41, 48, (56, 60, 65)), "Db": (37, 44, (56, 61, 65)), "Bbm": (46, 41, (58, 61, 65)), "Cm": (36, 43, (58, 60, 64)), "Ab": (44, 39, (56, 60, 63))}
MAJOR = [["F", "Dm", "Gm", "C7"], ["F", "D7", "Gm", "C7"], ["F", "F7", "Bb", "C7"], ["F", "Am", "Bb", "C7"], ["Bb", "Bo", "F", "D7", "Gm", "C7"]]
MINOR = [["Fm", "Db", "Bbm", "Cm"], ["Fm", "Ab", "Db", "Cm"], ["Bbm", "Fm", "Db", "Cm"]]
TENDER = [["Db", "Bb", "C7", "C7"], ["Bb", "C7", "Dm", "Bb"], ["Bb", "Am", "Gm", "C7"]]
RHYTHM = [(0, .67, 1, 1.67, 2, 3), (0, 1, 1.67, 2, 2.67, 3), (0, .67, 1.67, 2, 3, 3.67), (0, .67, 1, 2, 2.67, 3.67), (0, 1, 1.67, 3, 3.67)]


class Band:
    def __init__(s, beats, seed):
        s.r = np.random.default_rng(seed * 977 + 5)
        s.B, s.len = beat_length(seed), int(beats * beat_length(seed) * SR)
        s.shift = int(s.r.integers(-3, 4))
        s.dry, s.wet = np.zeros((2, s.len + SR * 4)), np.zeros((2, s.len + SR * 4))
        s.hiss = butter(4, [2500, 9000], "band", fs=SR, output="sos")

    def f(s, m):
        return 440 * 2 ** ((m + s.shift - 69) / 12)

    def put(s, x, beat, gain, pan=0, wet=.3, late=0.0):
        i = int((beat * s.B + late) * SR)
        n = min(len(x), s.dry.shape[1] - i)
        if n <= 0 or i < 0:
            return
        side = np.array([np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)])[:, None]
        s.dry[:, i:i + n] += x[:n] * gain * side
        s.wet[:, i:i + n] += x[:n] * gain * wet * side

    # instruments
    def t(s, d):
        return np.arange(int(d * SR)) / SR

    def noise(s, n):
        return sosfilt(s.hiss, s.r.normal(0, 1, n))

    def piano(s, m, d, v=.5):
        t, f0 = s.t(d), s.f(m)
        k, x = 2.2 + (m - 50) * .045, np.zeros(int(d * SR))
        for h in range(1, 9):
            fh = f0 * h * np.sqrt(1 + .0004 * h * h)
            if fh > 9000:
                break
            for det in (-.35, .35):
                x += np.sin(2 * np.pi * (fh + det * h * .25) * t + h) * np.exp(-t * (k * .55 + h * .75)) * v ** (.35 * h) / h ** 1.25 * .5
        a, e = int(.006 * SR), min(int(.12 * SR), len(x) // 2)
        x[:a] *= np.linspace(0, 1, a)
        x[-e:] *= np.linspace(1, 0, e)
        return x

    def pluck(s, m, d=.9):
        t, f0 = s.t(d), s.f(m)
        x = sum(np.sin(2 * np.pi * f0 * h * t) * np.exp(-t * (3.2 + h * 1.6)) / h ** 1.3 for h in range(1, 7))
        x[:192] *= np.linspace(0, 1, 192)
        return x

    def toy(s, m, d=1.4):
        t = s.t(d)
        return sum(g * np.sin(2 * np.pi * s.f(m) * q * t) * np.exp(-t * k) for q, g, k in ((1, 1, 4.5), (3, .35, 9), (5.8, .14, 16)))

    def clarinet(s, m, d, slide=0, vib=1):
        n = int((d + .08) * SR)
        t = np.arange(n) / SR
        bend = slide * np.exp(-t * 14) + .10 * vib * np.clip((t - .18) / .2, 0, 1) * np.sin(2 * np.pi * 5.4 * t)
        ph = 2 * np.pi * np.cumsum(s.f(m + bend)) / SR
        x = sum(g * np.sin(h * ph) for h, g in ((1, 1), (2, .10), (3, .42), (4, .05), (5, .20), (7, .09)))
        return (x + .05 * s.noise(n)) * np.minimum(t / .022, 1) * np.clip((d + .07 - t) / .07, 0, 1) * (1 - .25 * np.minimum(t / max(d, .1), 1))

    def pad(s, notes, d):
        t, x = s.t(d), np.zeros(int(d * SR))
        for m in notes:
            for det in (-.6, 0, .55):
                for h, a in ((1, 1), (2, .32), (3, .12)):
                    x += a * np.sin(2 * np.pi * (s.f(m) + det) * h * t + s.r.random() * 6)
        a = min(int(1.1 * SR), len(x) // 2)
        e = np.ones_like(x)
        e[:a] = np.sin(np.linspace(0, np.pi / 2, a)) ** 2
        e[-a:] *= np.cos(np.linspace(0, np.pi / 2, a)) ** 2
        return x * e

    def brush(s, d, k):
        t = s.t(d)
        return s.noise(len(t)) * np.minimum(t / .02, 1) * np.exp(-t * k)

    def pen(s, d):
        t = s.t(d)
        return s.noise(len(t)) * (.35 + .65 * np.abs(np.sin(2 * np.pi * 7.5 * t + s.r.random() * 3))) * np.sin(np.pi * t / d) ** .5

    def pop(s, k):
        t, f0 = s.t(.09), (620, 740, 680, 830)[k % 4]
        return np.sin(2 * np.pi * f0 * (t + .012 * (1 - np.exp(-t * 90)))) * np.exp(-t * 62) * np.minimum(t / .002, 1)

    # small sounds that go with something seen: `late` seconds into the scene that starts at beat b
    def hit(s, kind, b, late):
        def sweep(d, lo, hi):
            n = int(d * SR)
            x, u = s.noise(n), np.linspace(0, 1, n)
            low, high = (sosfilt(butter(2, f, btype="band", fs=SR, output="sos"), x) for f in ((lo, lo * 2.2), (hi, hi * 2.2)))
            return (low * (1 - u) + high * u) * np.sin(np.pi * u) ** 1.5
        if kind in ("whoosh", "swish"):
            s.put(sweep(.34 if kind == "whoosh" else .8, 350, 1800), b, .16 if kind == "whoosh" else .3, 0, .2, late=late)
        elif kind == "close":
            s.put(s.clarinet(70, .5, slide=9, vib=0), b, .07, 0, .3, late=late)
        elif kind == "boing":
            t = s.t(.5)
            s.put(np.sin(2 * np.pi * np.cumsum(230 + 190 * t + 26 * np.sin(2 * np.pi * 17 * t)) / SR) * np.exp(-t * 8) * np.minimum(t / .004, 1), b, .13, .1, .25, late=late)
        elif kind == "plink":
            s.put(s.toy(86, .7), b, .06, .2, .4, late=late)
            s.put(s.toy(91, .9), b, .06, .2, .4, late=late + .13)
        elif kind == "grumble":
            t = s.t(.55)
            s.put(np.sign(np.sin(2 * np.pi * (74 + 9 * np.sin(2 * np.pi * 6 * t)) * t)) * .5 * np.sin(np.pi * t / .55) ** .7, b, .05, .3, .15, late=late)
        elif kind == "scratch":
            for k in range(3):
                s.put(s.pen(.13), b, .13, -.1, .1, late=late + k * .16)
        elif kind == "poof":
            s.put(s.brush(.25, 16), b, .16, 0, .2, late=late)

    # sound effects
    def effect(s, kind, b):
        if kind in ("thud", "crash"):
            t = s.t(.3)
            low = np.sin(2 * np.pi * (62 * t + (1 - np.exp(-t * 26)))) * np.exp(-t * 13)
            s.put(low + .25 * sosfilt(butter(2, 700, fs=SR, output="sos"), s.r.normal(0, 1, len(t))) * np.exp(-t * 45), b, .7, 0, .15)
        if kind in ("crash", "clang"):
            d, n = (1.1, 13) if kind == "crash" else (.5, 3)
            x = np.zeros(int(d * SR))
            for _ in range(n):
                i, t = int(s.r.beta(1, 2.4) * (d - .35) * SR), s.t(.33)
                x[i:i + len(t)] += s.r.uniform(.12, .3) * sum(np.sin(2 * np.pi * s.r.uniform(700, 4200) * t + s.r.random() * 6) * np.exp(-t * s.r.uniform(14, 34)) for _ in range(5))
            s.put(x, b, .22, .2, .35)
        if kind == "ding":
            s.put(s.toy(98, 1.6), b + .6, .07, .3, .7)
        if kind == "ring":
            for j in range(2):
                for k in range(9):
                    s.put(s.toy(100, .35) + .7 * s.toy(104, .35), b + j * .45, .035, .4, .3, late=k * .032)
        if kind == "steps":
            t = s.t(.08)
            clop = (np.sin(2 * np.pi * 950 * t) + .6 * np.sin(2 * np.pi * 1430 * t)) * np.exp(-t * 75)
            for k in range(8):
                s.put(clop, b + k * .5, .07 if k % 2 else .11, -.3, .2)
        if kind == "laugh":
            for k, m in enumerate((84, 81, 79, 77, 84, 81, 79, 77)):
                s.put(s.clarinet(m, .2, slide=.8, vib=0), b + .3 + k * .333 + (.34 if k > 3 else 0), .075, .18)

    # playing together
    def comp(s, b, name, g=1.0, swing=True):
        r1, r2, ch = CH[name]
        s.put(s.pluck(r1), b, .42 * g, -.1, .12)
        for j, q in enumerate(ch):
            s.put(s.piano(q, .5), b + 1, .12 * g, -.3 + .12 * j, .25, late=.005 * j)
        if swing:
            s.put(s.brush(.16, 20), b + 1, .12 * g, .3, .15)
            s.put(s.brush(.30, 10), b, .05 * g, .3, .2)
            s.put(s.brush(.07, 40), b + 1.67, .055 * g, .3, .1)


def small_sounds(lines, seed, b, pops=1.0):
    """Only the small sounds of the scenes, for music that comes from somewhere else (score.py). b: seconds per beat. -> stereo."""
    s = Band(sum(l["beats"] for l in lines), seed)
    at = 0
    for l in lines:
        s.effect(l.get("sound", "none"), at)
        for p in l.get("pen", []):
            s.put(s.pen(.33), at, .10, -.05, .12, late=p)
        for k, p in enumerate(l.get("pops", [])):
            s.put(s.pop(k), at, .085 * pops, -.15 + .3 * (k % 2), .12, late=p)
        for t, kind in l.get("hits", []):
            s.hit(kind, at, t)
        at += l["beats"]
    return (s.dry + .5 * s.wet).T[: s.len]


def compose(lines, seed, out):
    total = sum(l["beats"] for l in lines)
    s = Band(total, seed)
    pick = lambda bank: bank[int(s.r.integers(len(bank)))]
    major, minor, tender = pick(MAJOR), pick(MINOR), pick(TENDER)
    motif = [(b, int(h)) for b, h in zip(pick(RHYTHM), s.r.integers(76, 88, 6))]        # the tune of this reel, reused all the way through
    answer = [(b, int(h)) for b, h in zip(pick(RHYTHM), s.r.integers(74, 86, 6))]

    def near(name, target):
        notes = [c + o for c in CH[name][2] for o in (12, 24)]
        return min(notes, key=lambda n: abs(n - target))

    def melody(b0, beats, chords, voice):
        """Lay the motif over the chords; four beats at a time, second half answers."""
        for q in range(0, beats, 4):
            for b, h in (motif if (q // 4) % 2 == 0 else answer):
                if q + b < beats - .2:
                    name = chords[int((q + b) // 2) % len(chords)]
                    voice(b0 + q + b, near(name, h), .6)

    at, turn = 0, 0
    lead = False
    gloomy = sum(l["mood"] in ("sad", "tender") for l in lines[:-1]) * 2 > len(lines) - 1     # a sad story doesn't end on a jolly tune
    for i, l in enumerate(lines):
        n, mood, last = l["beats"], l["mood"], i == len(lines) - 1
        if last:
            mood = "farewell" if gloomy else "finale"
        if mood == "farewell":                                                            # slow and soft, the tune once more, a quiet last chord
            body = max(2, n - 2)
            chords = [tender[k % len(tender)] for k in range(body // 2)]
            for k, c in enumerate(chords):
                r1, _, ch = CH[c]
                s.put(s.piano(r1 + 12, 2.2, .3), at + 2 * k, .13, -.1, .6)
                s.put(s.pad((r1 + 12, *ch), 2 * s.B + .9), at + 2 * k, .009, 0, .5)
            for k, (b, h) in enumerate(motif[: max(2, body // 2)]):
                if .5 + k * 1.3 < body - .4:
                    s.put(s.toy(near(chords[int((.5 + k * 1.3) // 2) % len(chords)], h)), at + .5 + k * 1.3, .07, .25, .5)
            for j, m in enumerate((41, 53, 57, 60, 65)):
                s.put(s.piano(m, 3.0, .3), at + body, .11, -.3 + .1 * j, .6, late=.06 * j)
            s.put(s.pad((53, 57, 60, 65), 3.2), at + body, .008, 0, .6)
        elif mood == "sad":
            chords = [minor[(turn + k) % len(minor)] for k in range(n // 2)]
            for k, c in enumerate(chords):
                s.comp(at + 2 * k, c, .62, False)
            for b, h in motif[::2]:
                for q in range(0, n, 4):
                    if q + b < n - .5:
                        s.put(s.clarinet(near(chords[int((q + b) // 2) % len(chords)], h) - 12, 1.1 * s.B, slide=-.6), at + q + b, .095, -.2, .4)
        elif mood == "tender":
            chords = [tender[k % len(tender)] for k in range(n // 2)]
            for k, c in enumerate(chords):
                r1, _, ch = CH[c]
                s.put(s.piano(r1 + 12, 2.2, .35), at + 2 * k, .15, -.1, .6)
                s.put(s.pad((r1 + 12, *ch), 2 * s.B + .9), at + 2 * k, .011, 0, .5)
            for k, (b, h) in enumerate(motif[: max(2, n // 2)]):                          # the same tune, slowly
                if .5 + k * 1.1 < n - .4:
                    s.put(s.toy(near(chords[int((.5 + k * 1.1) // 2) % len(chords)], h)), at + .5 + k * 1.1, .085, .25, .45)
        elif mood == "windup":
            for k in range(n * 2):
                s.put(s.pluck(36 + k // 2 % 5 + (k % 2) * 12, .45), at + k * .5, .24 + .02 * k * 4 / n, -.1, .1)
                s.put(s.brush(.10, 30), at + k * .5, .05 + .04 * k / n, .3, .12)
            for k, m in enumerate((67, 70, 72, 74, 76, 79)[-min(6, n + 2):]):
                s.put(s.clarinet(m, .42 * s.B, vib=0), at + k * .5 * n / 4, .06, .18)
            for k, m in enumerate((72, 74, 76, 77, 79, 81, 82, 84)):
                s.put(s.piano(m, .7), at + n - .75 + k * .093, .10, .2, .5)
        else:
            bank = major
            chords = [bank[(turn + k) % len(bank)] for k in range(n // 2)]
            if mood == "finale" and last:
                chords = [bank[k % len(bank)] for k in range(n // 2 - 1)] + ["F"]
                if len(chords) > 2:
                    chords[-2] = "C7"
            body = n - 2 if last else n
            for k, c in enumerate(chords[: body // 2]):
                s.comp(at + 2 * k, c, 1.05 if last else 1)
            melody(at, body, chords, lambda b, m, d: s.put(s.toy(m), b, .105, .25, .45))
            if lead or last:                                                              # clarinet joins after the opening
                melody(at, body, chords, lambda b, m, d: s.put(s.clarinet(m if last else m - 12, .5 * s.B), b, .075 if last else .05, .18, .35))
            lead = True
            if last:
                for j, m in enumerate((41, 53, 57, 60, 65, 69)):
                    s.put(s.piano(m, 1.5, .6), at + body, .17, -.3 + .1 * j, .5, late=.012 * j)
                s.put(s.clarinet(77, 1.0, slide=-4), at + body, .08, .18, .4)
                s.put(s.toy(89, 1.6), at + body, .11, .3, .6)
        s.effect(l.get("sound", "none"), at)
        for p in l.get("pen", []):
            s.put(s.pen(.33), at, .10, -.05, .12, late=p)
        for k, p in enumerate(l.get("pops", [])):                                         # a soft tock as each word lands
            s.put(s.pop(k), at, .085, -.15 + .3 * (k % 2), .12, late=p)
        for t, kind in l.get("hits", []):
            s.hit(kind, at, t)
        at, turn = at + n, turn + n // 2

    room = lambda: sosfilt(butter(1, 4200, fs=SR, output="sos"), s.r.normal(0, 1, int(2.6 * SR)) * np.exp(-np.arange(int(2.6 * SR)) / SR * 2.5))
    y = np.empty((s.len, 2))
    for c in (0, 1):
        ir = room()
        y[:, c] = (s.dry[c] + .85 * fftconvolve(s.wet[c], ir / np.sqrt((ir ** 2).sum()))[: s.dry.shape[1]])[: s.len]
    fade = min(int(1.2 * SR), s.len)
    y[-fade:] *= np.cos(np.linspace(0, np.pi / 2, fade))[:, None] ** 1.5
    y = np.tanh(y / max(np.abs(y).max(), 1e-6) * 1.25) * .8
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((y * 32767).astype("<i2").tobytes())
    return s.len / SR
