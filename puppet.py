"""Brings a drawing to life: cuts it into jointed parts and moves them, and animates the caption word by word.

What moves comes from acting/1.json, acting/2.json... in claude-video, one file per scene (Claude writes them, GUIDE explains them). Check one scene with:
  python puppet.py <reel folder> look            pictures with a grid, to read coordinates from
  python puppet.py <reel folder> look 3 --box 480,850,700,1050       a close-up of that part of picture 3
  python puppet.py <reel folder> parts all       the outlines and pivots drawn on the pictures
  python puppet.py <reel folder> sheet 3,4       frames of scenes 3 and 4, a sheet for each
"""
import json, math, re, sys
from pathlib import Path

import cv2
import numpy as np

PI2 = 2 * math.pi
REST = dict(turn=0.0, x=0.0, y=0.0, sx=1.0, sy=1.0, show=1.0)
EASES = ["smooth", "snap", "fast", "linear", "hold"]
EFFECTS = ["dirt", "sweat", "tears", "zzz", "surprise", "sparkle", "leaves", "puff", "hearts", "exclaim", "question", "scribble"]
ENTERS = ["pop", "drop", "rise", "slide", "spin", "write"]
STRESS = ["shake", "swell", "crack", "hang", "hop", "wave", "underline", "circle", "grow"]
LEAVES = ["cut", "whip", "iris"]                                  # how a scene gives way to the next one

GUIDE = f"""acting/N.json holds scene N of brief.json. Coordinates are page pixels (1080 wide, 1920 high), read from look/N.png. Times are seconds from the start of that scene.
A scene file:
{{
 "story": "one sentence: what the viewer sees happen",
 "parts": [
  {{"name": "torso", "bend": true, "outline": [[x,y], ...], "pivot": [x,y], "sway": [{{"turn": 1.2, "every": 3}}]}},
  {{"name": "head", "on": "torso", "outline": [[x,y], ...], "pivot": [x,y], "keys": [{{"t": 0.4, "turn": 0}}, {{"t": 0.7, "turn": -9, "ease": "snap"}}]}},
  {{"name": "arm", "on": "torso", "outline": [...], "pivot": [...], "sway": [{{"turn": 7, "every": 0.7, "from": 0.8, "until": 2.6}}]}}
 ],
 "eyes": [{{"on": "head", "outline": [[x,y], ...], "blinks": [0.9, 2.4], "closed": []}}],
 "effects": [{{"kind": "dirt", "at": [x,y], "t": 0.9}}],
 "camera": [{{"t": 0, "zoom": 1, "at": [540, 1200]}}, {{"t": 2, "zoom": 1.08}}],
 "words": {{"enter": "pop", "stress": [{{"word": "dug", "do": "shake"}}]}}
}}
parts, two kinds:
- A cut part ("bend" left out) is cut out along its outline and moves stiffly around its pivot, like a paper puppet on a pin. What was behind it is filled in. Use it for a head, a forearm with its hand and what it holds, a whole small animal, a pupil, a jaw, a prop.
- A bend part ("bend": true) is not cut out. The drawing curves smoothly: nothing at the pivot, the full movement at the far end. Use it for a torso (pivot at the hips), a tail (pivot at its root), hair, ears, a plant, a cat breathing. Keep it to about 8 degrees, a tail to 20.
- "outline" goes around the part, 10 to 40 points, just outside its ink line. At the joint, cut straight across the limb. It must not take in ink of anything that shouldn't move along. Paper around it doesn't matter.
- "pivot" is the joint: neck, shoulder, elbow, hip, root of the tail. "on" names the part it is attached to; it then follows that part. List a part after the one it is on. Later parts are drawn in front.
- "keys" are poses: turn (degrees, + is clockwise), x and y (pixels, + is right and down), sx and sy (stretch from the pivot, 1 = as drawn), show (0 to 1). As drawn is all zeros (1 for sx, sy, show), and that is where a part is until its first key; to start in another pose, give a key at t 0. ease: {', '.join(EASES)} (how it gets to that key; snap overshoots a little).
- "sway" repeats: how far to each side, "every" so many seconds, with optional "from", "until" and "phase" (0 to 1).
- Cut parts look right up to about 25 degrees. Further shows the filled-in hole.
- "behind": "paper" on a cut part says that only bare paper is behind it. Set it on a part that leaves its place or grows from nothing (a plant that shoots up, a paw in the air).
eyes: outline just inside the eye's edge. The lid closes at each time in "blinks", or for the spans in "closed": [[from, until], ...]. To make eyes look around, make each pupil a cut part on the head and move it a few pixels.
effects, drawn in ink: {', '.join(EFFECTS)}. "at" is where they start; "until" keeps zzz, sweat, tears, leaves, sparkle and hearts going.
camera: optional, zoom 1 to 1.12. The caption stays put.
words: the caption appears word by word. enter: {', '.join(ENTERS)}. stress: one or two words that act out what they mean: {', '.join(STRESS)}. "t" is optional, the time the stress starts.
leave: optional, how this scene gives way to the next: {{"how": "whip"}} (the page is swept aside, for a jump in time or a sudden "but"), {{"how": "iris", "at": [x,y]}} (the old cartoon circle closes around that spot, for an ending of a chapter), or a plain cut when left out."""

CLIP_NOTE = ("This scene is a moving clip already: look/N.png shows 8 moments of it with their times. Leave parts and eyes out. Around the clip you add, always with something seen in it as the reason: "
             "words. "
             "camera, up to zoom 1.45 here: 2 to 4 keys with t, zoom and at (the spot that stays in place while everything grows around it, for example the cat's face), and ease smooth or snap. "
             "Begin wide at zoom 1 until the caption is there, then move in on what matters: a slow push while somebody looks at something, or one snap on a reaction. Hold it. One move per scene, two at most, and in one or two scenes none at all. "
             "effects, one or two per scene, in the right place at the right moment (read both from look/N.png): exclaim or surprise above a head that gets a shock, question above a puzzled one, scribble (an angry knot of ink) above the grumpy one, "
             "sweat beside a worried face, dirt where a hand digs, puff where something lands, zzz above a sleeper, sparkle around a happy ending. Keep them clear of the caption. "
             "leave: at most three scenes in the whole reel get one, the others cut. Check with sheet.")


class ActingError(ValueError):
    pass


def smooth(u):
    u = np.clip(u, 0, 1)
    return u * u * (3 - 2 * u)


def _ease(kind, u):
    u = min(1.0, max(0.0, u))
    if kind == "hold":
        return 1.0 if u >= 1 else 0.0
    if kind == "linear":
        return u
    if kind == "fast":
        return u ** 2.4
    if kind == "snap":
        return 1 + 2.4 * (u - 1) ** 3 + 1.4 * (u - 1) ** 2
    return u * u * (3 - 2 * u)


def pose(part, t):
    """Where a part is at time t: its keys, plus everything that repeats."""
    p = dict(REST)
    for name in REST:
        keys = [k for k in part["keys"] if name in k]
        if keys:
            if keys[0]["t"] > 0:
                keys = [{"t": 0.0, name: REST[name]}] + keys
            v = keys[0][name]
            for a, b in zip(keys, keys[1:]):
                if t >= a["t"]:
                    v = a[name] + (b[name] - a[name]) * _ease(b.get("ease", "smooth"), (t - a["t"]) / max(1e-6, b["t"] - a["t"]))
            p[name] = v
    for s in part["sway"]:
        on = smooth((t - s.get("from", -9)) / .2) * smooth((s.get("until", 1e9) - t) / .2)
        a = math.sin(PI2 * (t / s["every"] + s.get("phase", 0))) * float(on)
        for name in ("turn", "x", "y"):
            p[name] += s.get(name, 0) * a
        for name in ("sx", "sy"):
            p[name] *= 1 + s.get(name, 0) * a
    return p


# ---------- reading what Claude wrote ----------
def _num(v, where):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ActingError(f"{where} must be a number, not {v!r}")
    return float(v)


def _point(v, where):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ActingError(f"{where} must be [x, y]")
    return [_num(v[0], where), _num(v[1], where)]


def _outline(v, where):
    if not isinstance(v, list) or len(v) < 3:
        raise ActingError(f"{where}: outline needs at least 3 points")
    pts = np.float32([_point(p, where + " outline") for p in v])
    if cv2.contourArea(pts) < 12:
        raise ActingError(f"{where}: the outline has no area")
    if pts[:, 0].max() < 0 or pts[:, 1].max() < 0 or pts[:, 0].min() > 1080 or pts[:, 1].min() > 1920:
        raise ActingError(f"{where}: the outline is off the page")
    return pts


def _choice(v, allowed, where):
    if v not in allowed:
        raise ActingError(f"{where}: {v!r} isn't one of {', '.join(allowed)}")
    return v


def read_scene(s, n):
    """Check one scene and fill in what was left out. Raises ActingError with words Claude can act on."""
    w0 = f"scene {n}"
    if not isinstance(s, dict):
        raise ActingError(f"{w0} must be an object")
    parts, names = [], {}
    for p in s.get("parts") or []:
        name = str(p.get("name") or "")
        w = f"{w0}, part {name or len(parts) + 1}"
        if not name or name in names:
            raise ActingError(f"{w}: every part needs its own name")
        if p.get("on") and p["on"] not in names:
            raise ActingError(f"{w}: it is on {p['on']!r}, which isn't listed before it")
        q = dict(name=name, on=p.get("on") or None, bend=bool(p.get("bend")), behind=_choice(p.get("behind", "auto"), ["auto", "paper"], w + " behind"), outline=_outline(p.get("outline"), w), pivot=_point(p.get("pivot"), w + " pivot"), keys=[], sway=[])
        for k in p.get("keys") or []:
            key = {x: _num(k[x], f"{w} key {x}") for x in REST if x in k}
            key["t"] = _num(k.get("t"), w + " key t")
            key["ease"] = _choice(k.get("ease", "smooth"), EASES, w + " ease")
            q["keys"].append(key)
        q["keys"].sort(key=lambda k: k["t"])
        sways = p.get("sway") or []
        for y in [sways] if isinstance(sways, dict) else sways:
            sw = {x: _num(y[x], f"{w} sway {x}") for x in ("turn", "x", "y", "sx", "sy", "from", "until", "phase") if y.get(x) is not None}
            sw["every"] = max(.08, _num(y.get("every", 2.5), w + " sway every"))
            q["sway"].append(sw)
        names[name] = q
        parts.append(q)
    eyes = []
    for k, e in enumerate(s.get("eyes") or [], 1):
        w = f"{w0}, eye {k}"
        if e.get("on") and e["on"] not in names:
            raise ActingError(f"{w}: there is no part {e['on']!r}")
        eyes.append(dict(on=e.get("on") or None, outline=_outline(e.get("outline"), w), blinks=[_num(b, w + " blinks") for b in e.get("blinks") or []],
                         closed=[_point(c, w + " closed") for c in e.get("closed") or []]))
    effects = [dict(kind=_choice(e.get("kind"), EFFECTS, f"{w0}, effect"), at=_point(e.get("at"), f"{w0}, effect at"), t=_num(e.get("t", 0), f"{w0}, effect t"),
                    until=None if e.get("until") is None else _num(e["until"], f"{w0}, effect until")) for e in s.get("effects") or []]
    camera, at = [], [540.0, 1200.0]
    for c in s.get("camera") or []:
        at = _point(c["at"], f"{w0}, camera at") if c.get("at") else at
        camera.append(dict(t=_num(c.get("t", 0), f"{w0}, camera t"), ease=_choice(c.get("ease", "smooth"), EASES, f"{w0}, camera ease"), zoom=min(1.45, max(1.0, _num(c.get("zoom", 1), f"{w0}, camera zoom"))), at=at))
    camera.sort(key=lambda c: c["t"])
    ws = s.get("words") or {}
    words = dict(enter=_choice(ws.get("enter", "pop"), ENTERS, f"{w0}, words enter"),
                 stress=[dict(word=str(x.get("word") or ""), do=_choice(x.get("do"), STRESS, f"{w0}, words stress"), t=None if x.get("t") is None else _num(x["t"], f"{w0}, stress t"))
                         for x in ws.get("stress") or []])
    v = s.get("leave") or {}
    v = {"how": v} if isinstance(v, str) else v
    leave = dict(how=_choice(v.get("how", "cut"), LEAVES, f"{w0}, leave"), at=_point(v["at"], f"{w0}, leave at") if v.get("at") else [540.0, 1250.0])
    return dict(parts=parts, eyes=eyes, effects=effects, camera=camera, words=words, leave=leave)


def read(folder, n):
    """Scene n of a reel, checked."""
    p = Path(folder) / "claude-video" / "acting" / f"{n}.json"
    if not p.exists():
        raise ActingError(f"scene {n}: acting/{n}.json isn't there")
    try:
        return read_scene(json.loads(p.read_text(encoding="utf-8")), n)
    except ValueError as e:
        raise e if isinstance(e, ActingError) else ActingError(f"scene {n}: acting/{n}.json isn't valid JSON: {e}")
    except (AttributeError, TypeError, KeyError) as e:
        raise ActingError(f"scene {n} doesn't have the right shape: {e}")


# ---------- the puppet ----------
def _about(pivot, p):
    """3x3 matrix: stretch, turn and shift around a pivot."""
    a = math.radians(p["turn"])
    c, s = math.cos(a), math.sin(a)
    m = np.array([[c * p["sx"], -s * p["sy"], 0], [s * p["sx"], c * p["sy"], 0], [0, 0, 1.0]])
    px, py = pivot
    m[0, 2] = px + p["x"] - m[0, 0] * px - m[0, 1] * py
    m[1, 2] = py + p["y"] - m[1, 0] * px - m[1, 1] * py
    return m


def drawn_area(ink):
    """The ink and everything it encloses; paper that connects to the edge of the page is left out."""
    shut = cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, lab = cv2.connectedComponents((shut == 0).astype(np.uint8), connectivity=4)
    outside = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    outside = outside[outside > 0]
    out = np.isin(lab, outside)
    return cv2.dilate((~out).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0


def fill_hole(im, hole, paper_only=False):
    """Paint over what was cut away, from what is around it."""
    ys, xs = np.nonzero(hole)
    if not len(ys):
        return im
    H, W = hole.shape
    y0, y1, x0, x1 = max(0, ys.min() - 24), min(H, ys.max() + 25), max(0, xs.min() - 24), min(W, xs.max() + 25)
    crop, m = im[y0:y1, x0:x1], hole[y0:y1, x0:x1].astype(np.uint8)
    s = max(1, round(max(crop.shape[:2]) / 260))
    small = cv2.resize(crop, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA)
    sm = cv2.dilate((cv2.resize(m, small.shape[1::-1], interpolation=cv2.INTER_NEAREST) > 0).astype(np.uint8), np.ones((3, 3), np.uint8))
    got = cv2.resize(cv2.inpaint(small, sm, 5, cv2.INPAINT_TELEA), crop.shape[1::-1], interpolation=cv2.INTER_CUBIC).astype(np.float32)
    # where mostly bare paper is around, use clean paper: stray ink at the cut must not smear into it
    g = small.astype(np.float32).mean(2)
    known, light = (sm == 0).astype(np.float32), im[::8, ::8].mean(2)
    bare = np.percentile(light, 60) - 22
    paper = known * (g > bare)
    wide = max(3.0, 26 / s)
    blur = lambda v, k: cv2.GaussianBlur(v, (0, 0), k) + 1e-6
    share = blur(paper, wide) / blur(known, wide)
    clean = cv2.GaussianBlur(small.astype(np.float32) * paper[..., None], (0, 0), wide * 2) / blur(paper, wide * 2)[..., None]
    if (light > bare).mean() > .5:                                   # a drawing on paper: deep inside a big hole there is only paper
        share = share + cv2.distanceTransform(sm, cv2.DIST_L2, 5) * s / 36
    if paper_only and paper.any():
        share = share + 9
    size = crop.shape[1::-1]
    mix = cv2.resize(smooth((share - .42) / .2).astype(np.float32), size)[..., None]
    got = got * (1 - mix) + cv2.resize(clean, size) * mix
    got += np.random.default_rng(2).normal(0, 1.6, crop.shape[:2] + (1,))
    a = np.minimum(1, cv2.GaussianBlur(m.astype(np.float32), (0, 0), 1.2) * m * 1.6)[..., None]
    out = im.copy()
    out[y0:y1, x0:x1] = (crop * (1 - a) + got * a).clip(0, 255).astype(np.uint8)
    return out


class Layer:
    """One cut-out piece (or the page itself): its pixels at rest, and the eyes and bends that belong to it."""
    PAD = 70

    def __init__(self, im, alpha=None):
        H, W = im.shape[:2]
        if alpha is None:
            self.x0 = self.y0 = 0
            self.rgb, self.a = im, None
        else:
            ys, xs = np.nonzero(alpha > 0)
            if not len(ys):
                raise ActingError("a part has nothing drawn inside its outline")
            self.x0, self.y0 = max(0, xs.min() - self.PAD), max(0, ys.min() - self.PAD)
            x1, y1 = min(W, xs.max() + self.PAD), min(H, ys.max() + self.PAD)
            self.rgb, self.a = im[self.y0:y1, self.x0:x1].copy(), alpha[self.y0:y1, self.x0:x1].copy()
        self.eyes, self.bends = [], []


class Puppet:
    def __init__(self, im, ink, acting, grey=False):
        self.grey, self.acting, self.H, self.W = grey, acting, im.shape[0], im.shape[1]
        self.parts = {p["name"]: p for p in acting["parts"]}
        area = drawn_area(ink)
        self.page = Layer(im.copy())
        self.layers = {None: self.page}
        masks = {}
        for p in acting["parts"]:
            if p["bend"]:
                continue
            m = np.zeros((self.H, self.W), np.uint8)
            cv2.fillPoly(m, [np.round(p["outline"]).astype(np.int32)], 1)
            masks[p["name"]] = (m > 0) & area if ((m > 0) & area).sum() > 20 else m > 0
        self.take_crumbs(masks, ink)
        # front parts first: each is lifted off, and the hole is filled in on the piece behind it
        flat = im.copy()
        for p in reversed([p for p in acting["parts"] if not p["bend"]]):
            m = masks[p["name"]]
            try:
                self.layers[p["name"]] = Layer(flat, cv2.GaussianBlur(m.astype(np.float32), (3, 3), 0) * m)
            except ActingError as e:
                raise ActingError(f"part {p['name']}: {e}")
            flat = fill_hole(flat, cv2.erode(m.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0, p["behind"] == "paper")      # not under the soft edge: at rest nothing may show
        self.page.rgb = flat
        self.order = [p for p in acting["parts"] if not p["bend"]]
        for p in acting["parts"]:
            if p["bend"]:
                self.layers[self.piece(p["on"])].bends.insert(0, self.bend_map(p, self.layers[self.piece(p["on"])]))
        for e in acting["eyes"]:
            self.layers[self.piece(e["on"])].eyes.append(self.eye(e, self.layers[self.piece(e["on"])], im))

    @staticmethod
    def take_crumbs(masks, ink):
        """A bit of ink just outside an outline (a missed hair, the edge of a line) goes along with the part it touches."""
        every = np.zeros(ink.shape, bool)
        for m in masks.values():
            every |= m
        n, lab, st, _ = cv2.connectedComponentsWithStats((ink & ~every).astype(np.uint8), connectivity=8)
        small = st[:, cv2.CC_STAT_AREA] < 420
        small[0] = False
        for name, m in masks.items():
            edge = (cv2.dilate(m.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & ~m
            found = [k for k in np.unique(lab[edge]) if small[k]]
            if found:
                small[found] = False
                masks[name] = m | (cv2.dilate(np.isin(lab, found).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & ~every

    def piece(self, name):
        """The cut piece a part belongs to: itself, or the first cut one it hangs on. None is the page."""
        while name and self.parts[name]["bend"]:
            name = self.parts[name]["on"]
        return name or None

    # --- bending
    def bend_map(self, p, layer):
        h, w = layer.rgb.shape[:2]
        pts = p["outline"] - np.float32([layer.x0, layer.y0])
        px, py = p["pivot"][0] - layer.x0, p["pivot"][1] - layer.y0
        x0, y0 = (int(v) for v in np.maximum(pts.min(0) - 80, 0))
        x1, y1 = int(min(w, pts[:, 0].max() + 80)), int(min(h, pts[:, 1].max() + 80))
        if x1 - x0 < 4 or y1 - y0 < 4:
            raise ActingError(f"part {p['name']}: it lies outside the part it is on")
        m = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(m, [np.round(pts - [x0, y0]).astype(np.int32)], 1)
        away = cv2.distanceTransform(1 - m, cv2.DIST_L2, 5)
        Y, X = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        reach = float(np.hypot(pts[:, 0] - px, pts[:, 1] - py).max())
        far = np.clip(np.hypot(X - px, Y - py) / max(reach, 1), 0, 1)
        edge = np.minimum(np.minimum(X - x0, x1 - 1 - X), np.minimum(Y - y0, y1 - 1 - Y))
        weight = far ** 1.25 * (1 - smooth(away / 46)) * np.clip(edge / 12, 0, 1)
        return dict(part=p, box=(x0, y0, x1, y1), w=weight.astype(np.float32), X=X, Y=Y, pivot=(px, py), reach=reach)

    @staticmethod
    def moves(q):
        return abs(q["turn"]) >= .01 or abs(q["x"]) + abs(q["y"]) >= .05 or abs(q["sx"] - 1) + abs(q["sy"] - 1) >= 5e-4

    def bend_layer(self, rgb, a, b, q):
        """Curve part of a layer, on `rgb` and `a` themselves."""
        (x0, y0, x1, y1), w, (px, py) = b["box"], b["w"], b["pivot"]
        X, Y = b["X"] - px - w * q["x"], b["Y"] - py - w * q["y"]
        ang = -np.radians(q["turn"]) * w
        c, s = np.cos(ang), np.sin(ang)
        mx = (c * X - s * Y) / (1 + (q["sx"] - 1) * w) + px
        my = (s * X + c * Y) / (1 + (q["sy"] - 1) * w) + py
        mx, my = mx.astype(np.float32) - x0, my.astype(np.float32) - y0          # everything it needs lies in its own box
        rgb[y0:y1, x0:x1] = cv2.remap(rgb[y0:y1, x0:x1].copy(), mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        if a is not None:
            a[y0:y1, x0:x1] = cv2.remap(a[y0:y1, x0:x1].copy(), mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)

    # --- where things are
    def follow(self, name, point, t):
        """How something fixed to `name` at `point` moves."""
        if not name:
            return np.eye(3)
        p = self.parts[name]
        q = pose(p, t)
        if not p["bend"]:
            return self.follow(p["on"], p["pivot"], t) @ _about(p["pivot"], q)
        reach = float(np.hypot(*(p["outline"] - np.float32(p["pivot"])).T).max())
        w = min(1.0, math.hypot(point[0] - p["pivot"][0], point[1] - p["pivot"][1]) / max(reach, 1)) ** 1.25
        some = dict(turn=q["turn"] * w, x=q["x"] * w, y=q["y"] * w, sx=1 + (q["sx"] - 1) * w, sy=1 + (q["sy"] - 1) * w)
        there = _about(p["pivot"], some) @ np.array([*point, 1.0])
        stiff = dict(some, sx=1.0, sy=1.0, x=there[0] - point[0], y=there[1] - point[1])       # the joint moves along, the part keeps its size
        return self.follow(p["on"], point, t) @ _about(point, stiff)

    def shown(self, name, t):
        v = 1.0
        while name:
            v *= min(1.0, max(0.0, pose(self.parts[name], t)["show"]))
            name = self.parts[name]["on"]
        return v

    # --- eyes
    def eye(self, e, layer, im):
        m = np.zeros((self.H, self.W), np.uint8)
        cv2.fillPoly(m, [np.round(e["outline"]).astype(np.int32)], 1)
        ring = (cv2.dilate(m, np.ones((25, 25), np.uint8)) > 0) & (cv2.dilate(m, np.ones((9, 9), np.uint8)) == 0)
        around = im[ring].astype(np.float32) if ring.any() else np.float32([[235, 240, 240]])
        light = around.mean(1)
        skin = np.median(around[light >= np.percentile(light, 35)], 0)
        h, w = layer.rgb.shape[:2]
        m = m[layer.y0:layer.y0 + h, layer.x0:layer.x0 + w]
        ys = np.nonzero(m)[0]
        if not len(ys):
            raise ActingError("an eye lies outside the part it is on")
        xs = np.nonzero(m)[1]
        spot = (max(0, int(xs.min()) - 3), min(w, int(xs.max()) + 4), max(0, int(ys.min()) - 3), min(h, int(ys.max()) + 4))
        return dict(e, box=spot, mid=(xs.min() + xs.max()) / 2, half=max(1, (xs.max() - xs.min()) / 2), m=cv2.GaussianBlur(m.astype(np.float32), (3, 3), 0), top=int(ys.min()), bottom=int(ys.max()) + 1, skin=skin,
                    line=np.float32([20, 21, 24]) if skin.mean() > 90 else skin * .35)

    @staticmethod
    def shut(e, t):
        c = 0.0
        for b in e["blinks"]:
            d = t - b
            if 0 <= d < .22:
                c = max(c, min(1, d / .07) if d < .13 else 1 - (d - .13) / .09)
        for a, b in e["closed"]:
            c = max(c, float(smooth((t - a) / .12 + (1 if a <= 0 else 0)) * smooth((b - t) / .12)))
        return c

    def lids(self, rgb, eyes, t):
        """Close the eyelids, on `rgb` itself."""
        for e in eyes:
            c = self.shut(e, t)
            if c <= .02:
                continue
            x0, x1, y0, y1 = e["box"]
            m, crop = e["m"][y0:y1, x0:x1], rgb[y0:y1, x0:x1].astype(np.float32)
            y = np.arange(y0, y1, dtype=np.float32)[:, None]
            u = np.clip((np.arange(x0, x1) - e["mid"]) / e["half"], -1, 1)[None]
            tall = e["bottom"] - e["top"]
            low = e["top"] + tall * c * (1 - .42 * u ** 2)
            thick = max(1.6, tall * .07)
            fill = (np.clip(low - y, 0, 1) * m)[..., None]
            line = (np.clip(thick - np.abs(low - y) + .5, 0, 1) * m)[..., None]
            crop = crop * (1 - fill) + e["skin"] * fill
            rgb[y0:y1, x0:x1] = (crop * (1 - line) + e["line"] * line).astype(np.uint8)

    # --- one frame
    def dressed(self, name, t):
        layer = self.layers[name]
        bends = [(b, q) for b, q in ((b, pose(b["part"], t)) for b in layer.bends) if self.moves(q)]
        rgb = layer.rgb.copy() if name is None or bends or layer.eyes else layer.rgb
        a = layer.a.copy() if bends and layer.a is not None else layer.a
        self.lids(rgb, layer.eyes, t)
        for b, q in bends:                                        # what hangs on a bend first, then the bend itself
            self.bend_layer(rgb, a, b, q)
        return rgb, a

    def frame(self, t):
        out = self.dressed(None, t)[0]
        for p in self.order:
            show = self.shown(p["name"], t)
            if show <= .004:
                continue
            layer = self.layers[p["name"]]
            m = self.follow(p["name"], p["pivot"], t)
            if abs(np.linalg.det(m[:2, :2])) < 1e-5:
                continue
            rgb, a = self.dressed(p["name"], t)
            h, w = a.shape
            corners = m @ np.array([[layer.x0, layer.x0 + w, layer.x0, layer.x0 + w], [layer.y0, layer.y0, layer.y0 + h, layer.y0 + h], [1, 1, 1, 1.0]])
            x0, y0 = max(0, int(corners[0].min())), max(0, int(corners[1].min()))
            x1, y1 = min(self.W, int(corners[0].max()) + 2), min(self.H, int(corners[1].max()) + 2)
            if x1 <= x0 or y1 <= y0:
                continue
            g = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1.0]]) @ m @ np.array([[1, 0, layer.x0], [0, 1, layer.y0], [0, 0, 1.0]])
            size = (x1 - x0, y1 - y0)
            how = cv2.INTER_AREA if abs(np.linalg.det(m[:2, :2])) < .3 else cv2.INTER_LINEAR
            c = cv2.warpAffine(rgb, g[:2], size, flags=how, borderMode=cv2.BORDER_REPLICATE)
            k = (cv2.warpAffine(a, g[:2], size, flags=how) * show)[..., None]
            part = out[y0:y1, x0:x1]
            out[y0:y1, x0:x1] = (part * (1 - k) + c * k + .5).astype(np.uint8)
        for n, e in enumerate(self.acting["effects"]):
            draw_effect(out, e, t, n, self.grey)
        return out

    def view(self, t):
        return camera_at(self.acting["camera"], t, (self.W / 2, self.H * .62))


def camera_at(cam, t, middle):
    """(zoom, x, y): the picture is enlarged around x, y."""
    if not cam:
        return 1.0, *middle
    a = cam[0]
    z, at = a["zoom"], a["at"]
    for a, b in zip(cam, cam[1:]):
        if t >= a["t"]:
            u = _ease(b.get("ease", "smooth"), (t - a["t"]) / max(1e-6, b["t"] - a["t"]))
            # from wide the new spot counts at once: only the zoom moves, and nothing slides sideways
            z, at = a["zoom"] + (b["zoom"] - a["zoom"]) * u, b["at"] if a["zoom"] <= 1.001 else [p + (q - p) * u for p, q in zip(a["at"], b["at"])]
    return max(1.0, z), at[0], at[1]


# ---------- ink effects ----------
INK = (20, 21, 24)


def _stroke(im, pts, wide, col=INK, a=1.0):
    pts = np.round(np.float32(pts) * 16).astype(np.int32)
    if a >= .98:
        cv2.polylines(im, [pts], False, col, max(1, round(wide)), cv2.LINE_AA, 4)
        return
    x0, y0 = np.maximum(pts.min(0) // 16 - 12, 0)
    x1, y1 = pts.max(0) // 16 + 12
    crop = im[y0:y1, x0:x1]
    if crop.size:
        top = crop.copy()
        cv2.polylines(top, [pts - [x0 * 16, y0 * 16]], False, col, max(1, round(wide)), cv2.LINE_AA, 4)
        im[y0:y1, x0:x1] = cv2.addWeighted(top, a, crop, 1 - a, 0)


def _shape(im, pts, fill, wide=4, a=1.0):
    pts = np.float32(pts)
    x0, y0 = np.maximum(pts.min(0) - 10, 0).astype(int)
    x1, y1 = (pts.max(0) + 10).astype(int)
    crop = im[y0:y1, x0:x1]
    if crop.size:
        q = np.round((pts - [x0, y0]) * 16).astype(np.int32)
        top = crop.copy()
        cv2.fillPoly(top, [q], fill, cv2.LINE_AA, 4)
        if wide:
            cv2.polylines(top, [q], True, INK, wide, cv2.LINE_AA, 4)
        im[y0:y1, x0:x1] = cv2.addWeighted(top, a, crop, 1 - a, 0)


def _ring(cx, cy, rx, ry, n=14, wob=0, seed=0):
    r = np.random.default_rng(seed)
    a = np.arange(n) * PI2 / n
    k = 1 + r.uniform(-wob, wob, n)
    return np.stack([cx + np.cos(a) * rx * k, cy + np.sin(a) * ry * k], 1)


def _drop(x, y, s):
    a = np.linspace(-.5 * math.pi + .55, 1.5 * math.pi - .55, 14)
    return np.vstack([[x, y - 2.1 * s], np.stack([x + np.cos(a) * s, y + np.sin(a) * s], 1)])


def draw_effect(im, e, t, n, grey=False):
    t0, kind, (x, y) = e["t"], e["kind"], e["at"]
    d = t - t0
    if d < 0:
        return
    r = np.random.default_rng(n * 31 + 7)
    step = int(t * 8)                                             # redrawn 8 times a second, like the lines
    end = e["until"]
    going = lambda life: (end if end is not None else t0 + life) - t0
    if kind == "dirt" and d < 1.1:
        for k in range(13):
            ang, v, s = r.uniform(-2.7, -.45), r.uniform(330, 720), r.uniform(4, 11)
            px, py = x + math.cos(ang) * v * d, y + math.sin(ang) * v * d + 1250 * d * d
            if py < y + 30:
                _shape(im, _ring(px, py, s, s * .8, 7, .3, k), (38, 45, 52), 2, min(1, (1.1 - d) * 4))
    elif kind in ("sweat", "tears"):
        life, gap, last = .75, .42, going(1.3)
        for k in range(int(last / gap) + 1):
            q = d - k * gap
            if 0 <= q < life:
                u, side = q / life, (-1) ** k
                if kind == "sweat":
                    px, py = x + side * (18 + 80 * u) + r.uniform(-8, 8), y - 60 * math.sin(math.pi * min(1, u * 1.1)) + 50 * u * u
                else:
                    px, py = x, y + 190 * u * u
                _shape(im, _drop(px, py, 9), (240, 232, 214), 3, min(1, (1 - u) * 3))
    elif kind == "zzz":
        life, gap = 2.0, .62
        for k in range(int(going(3) / gap) + 1):
            q = d - k * gap
            if 0 <= q < life:
                u = q / life
                s, px, py = 13 + 30 * u, x + 95 * u + 14 * math.sin(4 * u + k), y - 210 * u
                a = min(1, u * 6) * min(1, (1 - u) * 3)
                _stroke(im, [(px - s, py - s), (px + s, py - s), (px - s, py + s), (px + s, py + s)], 5 + 2 * u, a=a)
    elif kind == "surprise" and d < .9:
        g = _ease("snap", d / .16)
        jig = np.random.default_rng(step)
        for k in range(7):
            a = -math.pi / 2 + (k - 3) * .42 + jig.uniform(-.03, .03)
            q0, q1 = 26 + 30 * g, 26 + (78 + 22 * (k % 2)) * g
            _stroke(im, [(x + math.cos(a) * q0, y + math.sin(a) * q0), (x + math.cos(a) * q1, y + math.sin(a) * q1)], 7, a=min(1, (.9 - d) * 5))
    elif kind in ("exclaim", "question") and d < going(1.5):
        g, a = _ease("snap", d / .2), min(1, (going(1.5) - d) * 5)
        jig = np.random.default_rng(step).uniform(-.05, .05)
        c, sn, s = math.cos(.12 + jig), math.sin(.12 + jig), 1.25 * max(.05, g)
        if kind == "exclaim":
            mark = np.float32([(0, -105), (-1, -62), (-2, -28)])
        else:
            u = np.linspace(-1.02 * math.pi, .42 * math.pi, 18)
            mark = np.vstack([np.stack([26 * np.cos(u), -80 + 26 * np.sin(u)], 1), [(0, -42), (0, -26)]])
        turn = lambda p: np.float32(p) @ np.float32([[c, sn], [-sn, c]]) * s + [x, y]
        _stroke(im, turn(mark), 15 * s, a=a)
        _shape(im, turn(_ring(0, -2, 8, 8, 10, .1, step)), INK, 2, a)
    elif kind == "scribble" and d < going(1.9):
        u = np.linspace(0, 1, 160)[:max(4, int(160 * min(1, d / .7)))]
        j = np.random.default_rng(step)
        r0 = 8 + 36 * np.abs(np.sin(u * 23 + 1))                     # in and out of the middle: a knot, not a halo
        _stroke(im, np.stack([x + np.cos(u * 41) * r0 * 1.5 + 14 * np.sin(u * 17) + j.uniform(-2, 2, len(u)), y + np.sin(u * 37) * r0 + 6 * np.cos(u * 13) + j.uniform(-2, 2, len(u))], 1), 5, a=min(1, (going(1.9) - d) * 5))
    elif kind == "sparkle":
        last = going(1.4)
        for k in range(int(last / .22) + 1):
            q = d - k * .22
            if 0 <= q < .7:
                rr = np.random.default_rng(n * 97 + k)
                px, py, s = x + rr.uniform(-110, 110), y + rr.uniform(-100, 90), rr.uniform(24, 42) * math.sin(math.pi * q / .7)
                a = np.arange(8) * math.pi / 4 + rr.uniform(-.2, .2)
                rad = np.where(np.arange(8) % 2 == 0, s, s * .32)
                if s > 7:
                    _shape(im, np.stack([px + np.cos(a) * rad, py + np.sin(a) * rad], 1), (238, 243, 246) if grey else (120, 214, 250), 2)
    elif kind == "hearts":
        for k in range(int(going(1.4) / .38) + 1):
            q = d - k * .38
            if 0 <= q < 1.3:
                u, a = q / 1.3, np.linspace(0, PI2, 22, endpoint=False)
                s = 1.5 * min(1, u * 6)
                px, py = x + 34 * math.sin(k * 2.1) + 14 * math.sin(u * 7 + k), y - 190 * u
                _shape(im, np.stack([px + s * 16 * np.sin(a) ** 3, py - s * (13 * np.cos(a) - 5 * np.cos(2 * a) - 2 * np.cos(3 * a) - np.cos(4 * a))], 1), (120, 122, 126) if grey else (78, 76, 214), 3, min(1, (1 - u) * 3))
    elif kind == "leaves":
        last = going(3)
        for k in range(int(last / .4) + 1):
            q, rr = d - k * .4, np.random.default_rng(n * 13 + k)
            if 0 <= q < 3.2:
                px, py = x + rr.uniform(-260, 260) + 60 * math.sin(q * 2.4 + k) + 50 * q, y + 250 * q
                ang, s = math.sin(q * 2.4 + k) * 1.1 + rr.uniform(0, 3), rr.uniform(15, 24)
                u = np.linspace(-1, 1, 9)
                leaf = np.vstack([np.stack([u, .42 * np.cos(u * math.pi / 2)], 1), np.stack([u[::-1], -.42 * np.cos(u * math.pi / 2)], 1)]) * s
                c, sn = math.cos(ang), math.sin(ang)
                _shape(im, leaf @ np.array([[c, sn], [-sn, c]]) + [px, py], (140, 150, 150), 3, min(1, (3.2 - q) * 2))
    elif kind == "puff" and d < .7:
        u = d / .7
        for k in range(7):
            a = k * PI2 / 7 + .4
            q = 60 * (1 - (1 - u) ** 3)
            s = (15 + 9 * (k % 3)) * (1 - .4 * u)
            _shape(im, _ring(x + math.cos(a) * q, y + math.sin(a) * q * .6, s, s, 12, .08, k + step), (236, 240, 242), 3, min(1, (1 - u) * 2.5))


# ---------- the caption ----------
STEP, STOP = .26, .60                                              # seconds between words, and more after a sentence


class Words:
    """The caption as separate words, each placed where film.layout put it."""
    OUT = .2

    def __init__(self, cap, font, plan, seconds, keep=False, ink=INK):
        self.plan, self.seconds, self.keep, self.ink = plan, seconds, keep, np.float32(ink)
        self.words, last, t = [], 0, .12
        for line in cap["lines"]:
            x, space = line["x0"] + 16, font.getlength(" ")
            for k, w in enumerate(line["text"].split()):
                if self.words:
                    t += STEP + (STOP if line["sentence"] != last else 0)
                last = line["sentence"]
                wid = font.getlength(w)
                self.words.append(dict(text=w, x=x + wid / 2, y=line["y"], w=wid, at=t, stress=None))
                x += wid + space
        longest = max(.6, seconds - 1.3)                           # a long line on a short scene still leaves time to read it
        if t > longest:
            for w in self.words:
                w["at"] = .12 + (w["at"] - .12) * (longest - .12) / (t - .12)
        for w in self.words:
            w["img"] = self.letters(w["text"], font)
        clean = lambda s: re.sub(r"[^\w']", "", s.lower().replace("’", "'"))
        for s in plan["stress"]:
            wanted = [clean(x) for x in s["word"].split() if clean(x)]
            for w in self.words:
                if clean(w["text"]) in wanted and w["stress"] is None:
                    w["stress"], w["from"] = s["do"], max(w["at"] + .3, s["t"] if s["t"] is not None else 0)
                    wanted.remove(clean(w["text"]))
        self.size = font.size
        for k, w in enumerate(self.words):                         # room to grow before it touches a neighbour or the edge
            near = [v for v in self.words[max(0, k - 1):k + 2] if v is not w and v["y"] == w["y"]]
            left = [w["x"] - w["w"] / 2 - v["x"] - v["w"] / 2 - space * .75 for v in near if v["x"] < w["x"]]
            right = [v["x"] - v["w"] / 2 - w["x"] - w["w"] / 2 - space * .75 for v in near if v["x"] > w["x"]]
            w["room"] = [max(0.0, v[0] if v else edge - 30) for v, edge in ((left, w["x"] - w["w"] / 2), (right, 1080 - w["x"] - w["w"] / 2))]

    @staticmethod
    def letters(text, font):
        from PIL import Image, ImageDraw
        w, h = int(font.getlength(text)) + 60, int(font.size * 2)
        im = Image.new("L", (w, h), 0)
        ImageDraw.Draw(im).text((w / 2, h / 2), text, font=font, fill=255, anchor="mm", stroke_width=max(1, round(font.size / 60)))
        return np.asarray(im, np.float32) / 255

    def times(self):
        return [w["at"] for w in self.words]

    def put(self, frame, img, x, y, turn=0.0, sx=1.0, sy=1.0, a=1.0, about=None):
        """Draw letters with their centre at x, y, turned around `about` (offset from the centre)."""
        if a <= .01 or min(sx, sy) < .02:
            return
        h, w = img.shape
        ox, oy = about or (0, 0)
        m = np.array([[1, 0, x], [0, 1, y], [0, 0, 1.0]]) @ _about((ox, oy), dict(turn=turn, x=0, y=0, sx=sx, sy=sy)) @ np.array([[1, 0, -w / 2], [0, 1, -h / 2], [0, 0, 1.0]])
        c = m @ np.array([[0, w, 0, w], [0, 0, h, h], [1, 1, 1, 1.0]])
        x0, y0 = max(0, int(c[0].min())), max(0, int(c[1].min()))
        x1, y1 = min(frame.shape[1], int(c[0].max()) + 2), min(frame.shape[0], int(c[1].max()) + 2)
        if x1 <= x0 or y1 <= y0:
            return
        m[0, 2] -= x0
        m[1, 2] -= y0
        k = (cv2.warpAffine(img, m[:2], (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR) * (a * .95))[..., None]
        part = frame[y0:y1, x0:x1]
        frame[y0:y1, x0:x1] = (part * (1 - k) + self.ink * k).astype(np.uint8)

    def draw(self, frame, t):
        how = self.plan["enter"]
        for n, w in enumerate(self.words):
            q = t - w["at"]
            if q < 0:
                continue
            u, img = min(1, q / .3), w["img"]
            x, y, turn, sx, sy, a, about = w["x"], w["y"], 0.0, 1.0, 1.0, min(1, q / .12), None
            back = _ease("snap", u)
            if how == "pop":
                sx = sy = .35 + .65 * back
                turn = (1 - back) * (-14 if n % 2 else 12)
            elif how == "drop":
                y -= (1 - _ease("fast", min(1, q / .2))) * 55
                land = math.exp(-max(0, q - .2) * 11) * math.sin(max(0, q - .2) * 26)
                sy, sx = 1 - .28 * land, 1 + .16 * land
            elif how == "rise":
                y += (1 - back) * 90
            elif how == "slide":
                x -= (1 - back) * 240
                turn = (1 - back) * -8
            elif how == "spin":
                turn, sx = (1 - back) * -150, .3 + .7 * back
                sy = sx
            elif how == "write":
                e = np.clip((np.linspace(0, 1, img.shape[1]) * -1.15 + 1.15 * min(1, q / .3) + .02) * 12, 0, 1)
                img = img * e[None].astype(np.float32)
            # never quite still, like the drawing
            j = np.random.default_rng(n * 101 + int(t * 7) % 4)
            turn += j.uniform(-.7, .7)
            x += j.uniform(-1.3, 1.3)
            y += j.uniform(-1.3, 1.3)
            d = t - w.get("from", 1e9) if w["stress"] else -1
            if d >= 0:
                do, on = w["stress"], float(smooth(d / .2))
                if do == "shake":
                    fade = .35 + .65 * math.exp(-d * 1.6)
                    x += 9 * fade * math.sin(d * 62)
                    turn += 3.2 * fade * math.sin(d * 47)
                elif do == "swell":
                    k, dx = self.widen(w, .16 * on * (.75 + .25 * math.cos(d * PI2 / .9)))
                    x, sx, sy = x + dx, sx * k, sy * k
                elif do == "grow":
                    k, dx = self.widen(w, .26 * float(smooth(d / 1.2)))
                    x, sx, sy, about = x + dx, sx * k, sy * k, (0, self.size * .3)
                elif do == "hop":
                    b = abs(math.sin(d * PI2 / 1.1))
                    y -= 30 * b * math.exp(-d * .35)
                    sy *= 1 + .08 * b
                elif do == "hang":
                    turn += 17 * (1 - math.exp(-d * 2.6) * math.cos(d * 9.5))
                    about = (-w["w"] / 2, -self.size * .25)
                elif do == "wave":
                    img = self.wavy(img, d)
                elif do == "crack":
                    g = _ease("snap", d / .22)
                    zig = self.gap(img) + 7 * np.abs(np.arange(img.shape[0]) / img.shape[0] * 7 % 2 - 1) * 2 - 7
                    left = img * (np.arange(img.shape[1])[None] < zig[:, None])
                    self.put(frame, left, x - 11 * g, y + 5 * g, turn - 7 * g, sx, sy, a, (-w["w"] * .4, 0))
                    self.put(frame, img - left, x + 13 * g, y + 13 * g, turn + 10 * g, sx, sy, a, (w["w"] * .4, 0))
                    continue
            gone = 0 if self.keep else smooth((t - (self.seconds - self.OUT)) / self.OUT)
            if gone > 0:                                           # the whole caption hops off before the cut
                y -= 70 * float(gone) ** 2
                a *= 1 - float(gone)
            self.put(frame, img, x, y, turn, sx, sy, a, about)
            if d >= 0 and w["stress"] in ("underline", "circle") and gone < .5:
                self.pen_line(frame, w, min(1, d / .35), t)
        return frame

    @staticmethod
    def widen(w, by):
        """How much a word may really grow, and how far it steps aside, so that it never runs into the next word."""
        left, right = w["room"]
        more = min(w["w"] * by, left + right)
        return 1 + more / w["w"], min(max(0.0, more / 2 - left), more) - min(max(0.0, more / 2 - right), more)

    @staticmethod
    def gap(img):
        """The emptiest column in the middle of a word, so that it breaks between two letters and stays readable."""
        ink = cv2.blur(img.sum(0).astype(np.float32)[None], (9, 1))[0]
        a, b = round(len(ink) * .3), round(len(ink) * .7) + 1
        far = np.abs(np.arange(a, b) - len(ink) / 2) / len(ink)
        return a + int(np.argmin(ink[a:b] / (ink.max() + 1e-6) + .3 * far))

    @staticmethod
    def wavy(img, d):
        h, w = img.shape
        X, Y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        return cv2.remap(img, X, Y + 9 * np.sin(X / 38 - d * 7) * float(smooth(d / .3)), cv2.INTER_LINEAR)

    def pen_line(self, frame, w, u, t):
        j = np.random.default_rng(int(t * 7) % 4)
        if w["stress"] == "underline":
            k = np.linspace(0, 1, 18)
            pts = np.stack([w["x"] - w["w"] / 2 - 6 + k * (w["w"] + 12), w["y"] + self.size * .47 + 5 * np.sin(k * 5) + j.uniform(-1, 1, 18)], 1)
        else:
            k = np.linspace(-.7 * math.pi, 1.42 * math.pi, 40)
            grow = 1 + .05 * np.linspace(0, 1, 40)
            pts = np.stack([w["x"] + np.cos(k) * (w["w"] / 2 + 26) * grow, w["y"] + 4 + np.sin(k) * self.size * .62 * grow + j.uniform(-1, 1, 40)], 1)
        pts = pts[:max(2, round(len(pts) * u))]
        _stroke(frame, pts, max(5, self.size / 15), tuple(int(v) for v in self.ink))


PLAIN = dict(enter="pop", stress=[])


# ---------- checking a scene ----------
def grid(im):
    """The page with a line every 50 pixels and numbers on the hundreds."""
    out = im.copy()
    H, W = out.shape[:2]
    for v in range(0, H, 50):
        strong = v % 100 == 0
        for horizontal in (True, False):
            if not horizontal and v >= W:
                continue
            a = out[v:v + 1] if horizontal else out[:, v:v + 1]
            a[:] = (a * (.45 if strong else .75) + np.float32([255, 120, 0]) * (.55 if strong else .25)).astype(np.uint8)
            if strong:
                for u in range(0, W if horizontal else H, 300):
                    cv2.putText(out, str(v), (u + 3, v - 3) if horizontal else (v + 3, u + 16), cv2.FONT_HERSHEY_SIMPLEX, .5, (0, 0, 230), 1, cv2.LINE_AA)
    return out


def moments_grid(sc, seconds):
    """8 moments of a clip on one sheet, each with its time and page coordinates."""
    shots, ys = [], np.flatnonzero(sc.ink.sum(1) > 3)
    y0, y1 = max(0, int(ys[0]) // 100 * 100 - 200), min(1920, int(ys[-1]) + 60)
    for k in range(8):
        t = seconds * (k + .5) / 8
        im = sc.clip_page(t, seconds).copy()
        for v in range(0, 1920, 100):
            for horizontal in (True, False):
                if not horizontal and v >= 1080:
                    continue
                a = im[v:v + 2] if horizontal else im[:, v:v + 2]
                a[:] = (a * .6 + np.float32([255, 120, 0]) * .4).astype(np.uint8)
                if v % 200 == 0:
                    cv2.putText(im, str(v), (4, v - 6) if horizontal else (v + 4, y0 + 30), cv2.FONT_HERSHEY_SIMPLEX, .95, (0, 0, 230), 2, cv2.LINE_AA)
        im = cv2.resize(im[y0:y1], None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
        cv2.putText(im, f"{t:.1f} s", (400, 34), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 130, 0), 3, cv2.LINE_AA)
        shots.append(cv2.copyMakeBorder(im, 0, 4, 0, 4, cv2.BORDER_CONSTANT, value=(120, 120, 120)))
    return np.vstack([np.hstack(shots[:4]), np.hstack(shots[4:])])


def close_up(im, box):
    """Part of a page, three times as large, with a line every 10 pixels and numbers every 50."""
    x0, y0, x1, y1 = box
    k = max(1, min(4, 1200 // max(1, x1 - x0, y1 - y0)))
    out = cv2.resize(im[y0:y1, x0:x1], None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    for across in (True, False):
        a, b = (y0, y1) if across else (x0, x1)
        for v in range(-(-a // 10) * 10, b, 10):
            strong, at = v % 50 == 0, (v - a) * k
            line = out[at:at + 1] if across else out[:, at:at + 1]
            line[:] = (line * (.4 if strong else .8) + np.float32([255, 120, 0]) * (.6 if strong else .2)).astype(np.uint8)
            if strong:
                cv2.putText(out, str(v), (3, at + 14) if across else (at + 3, 28), cv2.FONT_HERSHEY_SIMPLEX, .5, (0, 0, 230), 1, cv2.LINE_AA)
    return out


def crop_of(ink):
    """The rows with the drawing in them, so it is shown as large as possible."""
    ys = np.flatnonzero(ink.sum(1) > 3)
    y0, y1 = (int(ys[0]), int(ys[-1])) if len(ys) else (0, len(ink))
    return max(0, y0 - 60) // 50 * 50, min(len(ink), y1 + 60)


def main(args):
    import film
    folder = Path(args[0]).resolve()
    work, reel = folder / "claude-video", film.load(folder)
    many = len(reel["lines"])
    opts = dict(zip(args[3::2], args[4::2]))
    box = [int(v) for v in opts["--box"].split(",")] if "--box" in opts else None
    if box:
        box = [max(0, box[0]), max(0, box[1]), min(film.W, box[2]), min(film.H, box[3])]
        if box[2] - box[0] < 10 or box[3] - box[1] < 10:
            raise ActingError("--box is x0,y0,x1,y1 in page pixels")
    if args[1] == "look" and box:
        name = f"{args[2]}-{box[0]}-{box[1]}.png"
        cv2.imwrite(str(work / "look" / name), close_up(film.Scene(folder, reel, int(args[2]) - 1).im, box))
        print(f"look/{name} is ready")
        return
    if args[1] == "look":
        (work / "look").mkdir(parents=True, exist_ok=True)
        for i in range(many):
            sc = film.Scene(folder, reel, i)
            if sc.clip:
                b, beats = film.timing(reel)
                cv2.imwrite(str(work / "look" / f"{i + 1}.png"), moments_grid(sc, b * beats[i]))
                continue
            y0, y1 = crop_of(sc.ink)
            cv2.imwrite(str(work / "look" / f"{i + 1}.png"), grid(sc.im)[y0:y1])
        print("look/ is ready")
        return
    (work / "check").mkdir(parents=True, exist_ok=True)
    b, beats = film.timing(reel)
    for i in range(many) if args[2] == "all" else [int(v) - 1 for v in args[2].split(",")]:
        if args[2] == "all" and not (work / "acting" / f"{i + 1}.json").exists():
            continue
        sc, sec = film.Scene(folder, reel, i, read(folder, i + 1)), beats[i] * b
        times = [float(v) for v in opts["--at"].split(",")] if "--at" in opts else [sec * (k + .5) / 8 for k in range(8)]
        if args[1] == "parts":                                     # every outline and pivot on the picture
            im = sc.im.copy()
            for k, p in enumerate((sc.acting or {}).get("parts", [])):
                col = [(0, 0, 230), (0, 140, 0), (230, 80, 0), (200, 0, 200), (0, 130, 230), (150, 150, 0)][k % 6]
                cv2.polylines(im, [np.round(p["outline"]).astype(np.int32)], True, col, 3, cv2.LINE_AA)
                cv2.circle(im, [round(v) for v in p["pivot"]], 9, col, -1, cv2.LINE_AA)
                cv2.putText(im, p["name"], [round(v) for v in p["outline"].min(0) + [0, -6]], cv2.FONT_HERSHEY_SIMPLEX, .8, col, 2, cv2.LINE_AA)
            for e in (sc.acting or {}).get("eyes", []):
                cv2.polylines(im, [np.round(e["outline"]).astype(np.int32)], True, (0, 200, 255), 2, cv2.LINE_AA)
            name = f"{i + 1}-parts.png"
            cv2.imwrite(str(work / "check" / name), im[box[1]:box[3], box[0]:box[2]] if box else im[slice(*crop_of(sc.ink))])
        else:
            shots = []
            for t in times:
                f = sc.at(min(t, sec - .01), sec)
                f = f[box[1]:box[3], box[0]:box[2]] if box else f[200:1700]
                f = cv2.resize(f, None, fx=480 / f.shape[1], fy=480 / f.shape[1], interpolation=cv2.INTER_AREA)
                cv2.putText(f, f"{t:.2f} s", (8, 26), cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 0, 230), 2, cv2.LINE_AA)
                shots.append(cv2.copyMakeBorder(f, 0, 4, 0, 4, cv2.BORDER_CONSTANT, value=(120, 120, 120)))
            while len(shots) % 4 and len(shots) > 4:
                shots.append(np.full_like(shots[0], 255))
            per = min(4, len(shots))
            name = f"{i + 1}.png"
            cv2.imwrite(str(work / "check" / name), np.vstack([np.hstack(shots[k:k + per]) for k in range(0, len(shots), per)]))
        print(f"check/{name} is ready")


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    try:
        main(sys.argv[1:])
    except ActingError as e:
        print("Fix this:", e)
        sys.exit(1)
