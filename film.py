"""Turns a reel folder (reel.json + pictures) into preview frames and the final MP4.

Run directly to render:  python film.py reels/<id> [--acting]     (--acting: move the parts as claude-video/acting/ says)
"""
import functools, json, math, os, re, shutil, subprocess, sys, tempfile
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import puppet, score, tune

HERE = Path(__file__).resolve().parent
W, H, FPS = 1080, 1920, 30
INK = (24, 21, 20)
FONTS = [str(HERE / "fonts" / f) for f in ("Kalam-Regular.ttf", "PatrickHand-Regular.ttf")]      # the second one has Vietnamese
SAFE_TOP, SAFE_BOTTOM = 250, 1500          # keep captions clear of the Facebook buttons
MOTIONS = ["still", "breathe", "wobble", "hop", "shake", "laugh"]
PI2 = 2 * math.pi


# ---------- reel data and timing ----------
def load(folder):
    return json.loads((Path(folder) / "reel.json").read_text(encoding="utf-8"))


def picture_path(folder, i):
    for ext in ("png", "jpg", "webp"):
        p = Path(folder) / f"{i + 1}.{ext}"
        if p.exists():
            return p
    return None


def clip_path(folder, i):
    p = Path(folder) / f"{i + 1}.mp4"
    return p if p.exists() else None


def sentences(text):
    """Split at the end of a sentence, but not after "6 p.m." or "Mr." in the middle of one."""
    out = [""]
    words = text.split()
    for k, w in enumerate(words):
        out[-1] = (out[-1] + " " + w).strip()
        after = words[k + 1].lstrip("\"“‘'(") if k + 1 < len(words) else ""
        if after and re.search(r"[.!?…][\"”’')]*$", w) and after[0].isupper() and w.lower() not in ("mr.", "mrs.", "ms.", "dr.", "st."):
            out.append("")
    return out


LENGTHS = (4, 6, 8)                                    # seconds a scene can last; Google Flow makes clips of the same lengths


def length(line, last=False):
    """How long a scene lasts: what was chosen for it, else time to read the caption and then to look at the picture."""
    if line.get("seconds") in LENGTHS:
        return line["seconds"]
    need = 2.6 + 0.4 * len(line["text"].split()) + 0.8 * (len(sentences(line["text"])) - 1)
    return 8 if last else next((s for s in LENGTHS if need <= s + .3), 8)


def timing(reel):
    """Beat length in seconds, and for each line how many beats it stays up. The music needs an even number."""
    b, n = tune.beat_length(reel.get("seed", 1)), len(reel["lines"])
    return b, [2 * math.ceil((length(line, i == n - 1) / b - .4) / 2) for i, line in enumerate(reel["lines"])]


@functools.lru_cache(512)
def clip_seconds(path, stamp):
    c = cv2.VideoCapture(path)
    return c.get(cv2.CAP_PROP_FRAME_COUNT) / (c.get(cv2.CAP_PROP_FPS) or 24)


# ---------- pictures ----------
def read_image(path):
    im = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_UNCHANGED)   # fromfile: safe with non-English folders
    if im is None:
        raise ValueError(f"Can't read the picture {Path(path).name}")
    if im.dtype != np.uint8:
        im = (im / 257).astype(np.uint8)
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if im.shape[2] == 4:
        a = im[..., 3:].astype(np.float32) / 255
        im = (im[..., :3] * a + np.float32([231, 243, 250]) * (1 - a)).astype(np.uint8)
    return im


def more_paper(im, n):
    """n rows of bare paper to go above a picture. Only paper is copied, never anything drawn."""
    g = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (0, 0), 2)
    drawn = np.flatnonzero(g.min(1) < np.percentile(g, 85) - 45)
    bare = (int(drawn[0]) if len(drawn) else len(im)) - 12
    if bare >= 40:                                                     # go back and forth over the empty strip
        k = np.arange(n) % (2 * bare - 2)
        return im[np.where(k < bare, k, 2 * bare - 2 - k)][::-1]
    edge = im[:6].reshape(-1, 3)                                       # the drawing touches the edge: plain paper instead
    light = edge[edge.sum(1) >= np.percentile(edge.sum(1), 60)]
    grain = np.random.default_rng(1).normal(0, 2.2, (n, im.shape[1], 1))
    return (np.median(light, 0) + grain).clip(0, 255).astype(np.uint8)


def to_page(im, like=None):
    """Fit any picture onto the 9:16 page. Wide ones get more paper above instead of losing their sides.
    `like` is a finished page to take that paper from, so it stays the same through a clip."""
    h, w = im.shape[:2]
    if h / w >= H / W - 0.01:
        s = W / w
        im = cv2.resize(im, (W, round(h * s)), interpolation=cv2.INTER_LANCZOS4 if s > 1 else cv2.INTER_AREA)
        y = max(0, (im.shape[0] - H) // 2)
        im = im[y:y + H]
        return im if im.shape[0] == H else cv2.resize(im, (W, H))
    s = max(W / w, 0.62 * H / h)
    im = cv2.resize(im, (round(w * s), round(h * s)), interpolation=cv2.INTER_LANCZOS4 if s > 1 else cv2.INTER_AREA)
    x = (im.shape[1] - W) // 2
    im = im[:, x:x + W]
    gap = H - im.shape[0]
    top = round(gap * 0.8)
    if like is not None:
        return np.vstack([like[:top], im, like[top + im.shape[0]:]])
    return np.vstack([more_paper(im, top), im, more_paper(im[::-1], gap - top)[::-1]])


def sharpen(im):
    return cv2.addWeighted(im, 1.45, cv2.GaussianBlur(im, (0, 0), 1.6), -0.45, 0)


def saturation(im):
    f = im.astype(np.int16)
    return f.max(2) - f.min(2)


def paper_tint(im):
    """Colour of the bare paper across the page, ignoring anything painted."""
    s = cv2.resize(im, (W // 8, H // 8), interpolation=cv2.INTER_AREA).astype(np.float32)
    g = s.mean(2)
    ok = ((s.max(2) - s.min(2) < 48) & (g > np.percentile(g, 40))).astype(np.float32)
    ratio = s / np.maximum(g, 1)[..., None]
    num = cv2.GaussianBlur(ratio * ok[..., None], (0, 0), 14)
    den = cv2.GaussianBlur(ok, (0, 0), 14)[..., None]
    mean = (ratio * ok[..., None]).sum((0, 1)) / max(ok.sum(), 1) if ok.sum() else np.float32([0.95, 1.0, 1.05])
    return cv2.resize((num + mean * 0.02) / (den + 0.02), (W, H))


def to_ink(im, tint=None):
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return (g[..., None] * (paper_tint(im) if tint is None else tint)).clip(0, 255).astype(np.uint8)


def ink_map(im):
    """True where something is drawn (dark or colourful compared with the bare paper)."""
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    paper = cv2.resize(cv2.medianBlur(cv2.resize(g, (W // 12, H // 12), interpolation=cv2.INTER_AREA), 5), (W, H))
    level = max(float(np.percentile(g, 80)), 1)
    m = ((g < level - 26) & (g < paper.astype(np.int16) + 40)) | (saturation(im) > 70)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    keep = st[:, cv2.CC_STAT_AREA] > 90
    keep[0] = False
    return keep[lab]


# ---------- captions ----------
_letters = {}


def pen_font(text, size):
    """The usual handwriting, or the other one when the text has letters it lacks."""
    from fontTools.ttLib import TTFont
    for path in FONTS:
        if path not in _letters:
            _letters[path] = set(TTFont(path).getBestCmap())
        if all(ord(c) in _letters[path] or c.isspace() for c in text):
            return ImageFont.truetype(path, size)
    return ImageFont.truetype(FONTS[-1], size)


def _split(words, k, width):
    """Best way to break words into k lines, as even as possible."""
    if k == 1:
        return [" ".join(words)]
    best = None
    for c in range(1, len(words) - k + 2):
        rest = _split(words[c:], k - 1, width)
        lines = [" ".join(words[:c])] + rest
        score = max(width(l) for l in lines)
        if best is None or score < best[0]:
            best = (score, lines)
    return best[1]


def fit(text, box_w, box_h, biggest=150):
    """Largest handwriting that fits: (size, [(line, sentence index)])."""
    ss = sentences(text)
    for size in range(biggest, 53, -4):
        font = pen_font(text, size)
        lines = []
        for si, s in enumerate(ss):
            words = s.split()
            for k in range(1, min(len(words), 5) + 1):
                got = _split(words, k, font.getlength)
                if max(font.getlength(l) for l in got) <= box_w:
                    lines += [(l, si) for l in got]
                    break
            else:
                break
        else:
            if len(lines) > 1 and size > 124:
                continue
            if len(lines) <= 5 and len(lines) * size * 1.12 <= box_h:
                return size, lines
    return None


def free_band(ink, x0, x1):
    """Tallest empty band of rows between two columns."""
    rows = ink[SAFE_TOP:SAFE_BOTTOM, x0:x1].sum(1) > 2
    best, start = (0, 0), None
    for y, r in enumerate(np.append(rows, True)):
        if not r and start is None:
            start = y
        if r and start is not None:
            if y - start > best[1] - best[0]:
                best = (start, y)
            start = None
    return best[0] + SAFE_TOP, best[1] + SAFE_TOP


def layout(text, ink):
    best = None
    for a, b in ((0, 1), (0, .62), (.38, 1), (0, .5), (.5, 1), (0, .42), (.58, 1)):
        x0, x1 = int(a * W), int(b * W)
        y0, y1 = free_band(ink, x0, x1)
        room = y1 - y0 - (90 if y1 < SAFE_BOTTOM else 40)
        got = fit(text, (x1 - x0) - (150 if b - a == 1 else 90), room)
        if not got:
            continue
        size, lines = got
        score = size * (1 if b - a == 1 else 0.86)
        if best is None or score > best[0]:
            h = len(lines) * size * 1.12
            gap = float(np.clip((y1 - y0 - h) * 0.32, 45, 170))
            best = (score, size, lines, (x0 + x1) / 2, y1 - gap - h + size * 0.56, False)
    if best is None:                                   # nowhere empty: clear a strip of paper at the top
        size, lines = fit(text, W - 150, 900, 110) or (54, [(text[:60], 0)])
        best = (0, size, lines, W / 2, SAFE_TOP + 40 + size * .56, True)
    _, size, lines, cx, y, strip = best
    font = pen_font(text, size)
    out, last, t = [], 0, 0.05
    for k, (l, si) in enumerate(lines):
        if k:
            t += 0.36 + (0.55 if si != last else 0)
        last = si
        yy, wid = y + k * size * 1.12, font.getlength(l)
        a, b = max(0, int(yy - size * .85)), min(H, int(yy + size * .85))
        im = Image.new("L", (W, b - a), 0)
        ImageDraw.Draw(im).text((cx, yy - a), l, font=font, fill=255, anchor="mm", stroke_width=max(1, size // 60))
        out.append(dict(x0=cx - wid / 2 - 16, x1=cx + wid / 2 + 16, y0=a, y1=b, mask=np.asarray(im, np.float32) / 255, at=t, text=l, sentence=si, y=yy))
    return dict(lines=out, strip=strip, size=size, bottom=int(y + (len(lines) - .3) * size * 1.12))


def write_on(frame, cap, t, X, Y):
    """Pen writes the caption, line by line."""
    for c in cap["lines"]:
        q = (t - c["at"]) / 0.36
        if q <= 0:
            continue
        a, b = c["y0"], c["y1"]
        e = c["x0"] + (c["x1"] - c["x0"]) * min(1.12, q)
        m = (np.clip((e - X[a:b] + (Y[a:b] - a) * .12) / 26, 0, 1) * c["mask"] * .95)[..., None]
        frame[a:b] = (frame[a:b] * (1 - m) + np.float32(INK[::-1]) * m).astype(np.uint8)
    return frame


def page_name(frame, name):
    if not name:
        return frame
    font = pen_font(name, 38)
    im = Image.new("L", (W, 70), 0)
    ImageDraw.Draw(im).text((W / 2, 35), name, font=font, fill=255, anchor="mm")
    m = (np.asarray(im, np.float32) / 255 * .6)[..., None]
    frame[165:235] = (frame[165:235] * (1 - m) + np.float32(INK[::-1]) * m).astype(np.uint8)
    return frame


# ---------- one scene ----------
def ss(a, b, v):
    u = np.clip((v - a) / (b - a), 0, 1)
    return u * u * (3 - 2 * u)


IN = dict(cut=0, whip=.45, iris=.75)                    # seconds a change of scene takes on either side of the cut


def change(f, how, t, left):
    """A frame just after a cut (t seconds in) or just before one (`left` seconds to go)."""
    if how["how"] == "cut":
        return f
    u = min(1.0, max(0.0, (t if left is None else left) / max(IN[how["how"]], 1e-6)))         # 0 at the cut, 1 when it is over
    if how["how"] == "whip":
        go = (1 - u) ** 3
        dx, blur = (1 if left is None else -1) * W * go, int(190 * (1 - u) ** 2)
        f = cv2.warpAffine(f, np.float32([[1, 0, dx], [0, 1, 0]]), (W, H), borderMode=cv2.BORDER_CONSTANT, borderValue=[float(v) for v in np.median(f[:40].reshape(-1, 3), 0)])
        return cv2.blur(f, (blur, 1)) if blur > 1 else f
    x, y = how["at"] if left is not None else (W / 2, H * .62)
    r = u * u * (3 - 2 * u) * 1500 * (1 if u > .12 else 0)
    a = np.linspace(0, PI2, 90, endpoint=False)
    hole = np.zeros((H, W), np.uint8)
    if r > 2:
        rim = r * (1 + .012 * np.sin(a * 7) + .008 * np.sin(a * 13 + 1))
        cv2.fillPoly(hole, [np.round(np.stack([x + np.cos(a) * rim, y + np.sin(a) * rim], 1) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    k = (hole.astype(np.float32) / 255)[..., None]
    return (f * k + np.float32(puppet.INK) * (1 - k)).astype(np.uint8)


class Scene:
    """One line of the reel. `acting` (from puppet.read) moves the drawing's parts;
    without it the whole picture moves a little."""
    def __init__(self, folder, reel, i, acting=None, enter=None):
        self.enter = enter                                            # the "leave" of the scene before this one
        self.i, self.last = i, i == len(reel["lines"]) - 1
        self.line, self.name = reel["lines"][i], reel.get("page_name", "")
        self.clip = clip_path(folder, i)
        if self.clip:
            cap = cv2.VideoCapture(str(self.clip))
            ok, first = cap.read()
            cap.release()
            if not ok:
                raise ValueError(f"Can't read the clip for line {i + 1}")
            im = self.page = to_page(first)
        else:
            p = picture_path(folder, i)
            if not p:
                raise ValueError(f"Line {i + 1} has no picture yet")
            im = sharpen(to_page(read_image(p)))
        sat = saturation(im)
        self.coloured = float((sat > 75).mean()) > .004
        self.grey_rest = reel.get("colour_last", True)
        self.tint = paper_tint(im)
        if self.coloured and self.grey_rest and not self.last:
            im = to_ink(im, self.tint)
        self.im, self.ink = im, ink_map(im)
        if self.clip:                                                 # the caption has to stay clear of everything that happens
            for later in self.moments():
                self.ink = self.ink | ink_map(later)
        self.cap = layout(self.line["text"], self.ink)
        if self.cap["strip"]:
            self.im = self.clear_strip(im)
        self.sat, self.acting, self.painter = sat, acting, None
        self.puppet = puppet.Puppet(self.im, self.ink, acting, grey=self.grey_rest and not self.last) if acting and not self.clip else None

    def moments(self, n=7):
        """Some pages from all through the clip."""
        cap = cv2.VideoCapture(str(self.clip))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        for k in range(1, n + 1):
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total * k // n - 1))
            ok, got = cap.read()
            if ok:
                yield to_page(got, self.page)
        cap.release()

    def words(self, seconds):
        return puppet.Words(self.cap, pen_font(self.line["text"], self.cap["size"]), (self.acting or {}).get("words") or puppet.PLAIN, seconds, keep=self.last)

    def clear_strip(self, im, much=1.0):
        paper = np.float32(np.median(im[:60].reshape(-1, 3), 0))
        y = np.arange(H, dtype=np.float32)
        a = (1 - ss(self.cap["bottom"] + 10, self.cap["bottom"] + 130, y))[:, None, None] * .93 * much
        return (im * (1 - a) + paper * a).astype(np.uint8)

    def still(self):
        Y, X = np.mgrid[0:H, 0:W].astype(np.float32)
        return page_name(write_on(self.im.copy(), self.cap, 99, X, Y), self.name)

    def frames(self, n):
        if self.clip:
            yield from self.clip_frames(n)
            return
        for k in range(n):
            yield self.at(k / FPS, n / FPS)

    def at(self, t, seconds):
        """The finished frame at time t of a scene that lasts `seconds`."""
        if self.clip:
            if not self.painter or self.painter[0] != seconds:
                self.painter = (seconds, self.around(seconds))
            return self.painter[1](self.clip_page(t, seconds), t)
        if not self.painter or self.painter[0] != seconds:
            self.painter = (seconds, self.paint(seconds))
        return self.painter[1](t)

    def paint(self, seconds):
        rng = np.random.default_rng(self.i + 3)
        Y, X = np.mgrid[0:H, 0:W].astype(np.float32)
        noise = lambda s: cv2.resize(rng.normal(0, 1, (H // s + 2, W // s + 2)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
        boil = [(noise(60) * .75 + noise(18) * .35, noise(60) * .75 + noise(18) * .35) for _ in range(4)]
        ys = np.flatnonzero(self.ink[SAFE_TOP:].sum(1) > 3) + SAFE_TOP
        top, bot = (int(ys[0]), int(ys[-1])) if len(ys) else (900, 1700)
        if top < self.cap["bottom"] and top < H * .3:                 # tall drawings: move only the lower part
            top = int(H * .35)
        bot = max(bot - 40, top + 200)
        # full movement at the top of the drawing, none at the feet
        w = np.clip((bot - Y) / (bot - top), 0, 1.05) * ss(top - 220, top - 10, Y)
        cols = np.flatnonzero(self.ink[top:bot].sum(0))
        fx, fy = (float(np.clip(cols.mean() / W, .35, .65)) if len(cols) else .5), .64
        z0, z1 = (1.05, 1.0) if self.last else (1.0, 1.06)
        colour_in = self.last and self.coloured and self.grey_rest
        if colour_in:
            grey, edge = to_ink(self.im, self.tint), noise(90) * 60 + noise(26) * 22 + noise(8) * 7
            f = self.im.astype(np.int16)
            yellow = (f[..., 2] > 170) & (f[..., 1] > 130) & (f[..., 0] < 130)              # start from the sun if there is one
            pick = yellow if yellow.sum() > 1500 else self.sat > 75
            py, px = np.nonzero(pick)
            dist = np.hypot(X - np.median(px), Y - np.median(py))
            far = float(dist.max())
        move = "still" if self.puppet else self.line.get("motion", "breathe")
        words = self.words(seconds)

        def frame(t):
            f = self.puppet.frame(t) if self.puppet else self.im
            if colour_in and t < 2.3:
                r = (1 - (1 - min(1, max(0, (t - .5) / 1.6))) ** 2) * (far + 260) - 140
                m = np.clip((r + edge - dist) / 90, 0, 1).astype(np.float32)
                f = cv2.blendLinear(f, to_ink(f, self.tint) if self.puppet else grey, m, 1 - m)
            z, cx, cy = z0 + (z1 - z0) * t / seconds, fx * W, fy * H
            if self.puppet:
                z, cx, cy = self.puppet.view(t)
            bx, by = boil[int(t * FPS / 4 + 1e-6) % 4]
            dx = dy = 0.0
            if move == "wobble":
                dx, dy = 15 * math.sin(PI2 * t * .95), 0
            elif move == "hop":
                dy = -13 * abs(math.sin(PI2 * t * .83))
            elif move == "shake":
                dx = 2.4 * math.sin(PI2 * t * 10)
            elif move == "laugh":
                dx, dy = 3.5 * math.sin(PI2 * t * 2.5), 10 * abs(math.sin(PI2 * t * 2.5))
            elif move == "breathe":
                dy = 5 * math.sin(PI2 * t * .42)
            mx, my = (X - cx) * (1 / z) + (bx + cx), (Y - cy) * (1 / z) + (by + cy)
            f = cv2.remap(f, mx - w * dx if dx else mx, my - w * dy if dy else my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            return words.draw(page_name(f, self.name), t)
        return frame

    def clip_frames(self, n):
        draw = self.around(n / FPS)
        cap = cv2.VideoCapture(str(self.clip))
        have, frame = -1, None
        for k in range(n):
            want = self.clip_place(cap, k / FPS, n / FPS)
            while have < want:
                ok, got = cap.read()
                if not ok:
                    break
                have, frame = have + 1, got
            yield draw(self.clip_ink(frame), k / FPS)
        cap.release()

    @staticmethod
    def clip_place(cap, t, seconds):
        """Which frame of the clip shows at time t. It is fitted to the scene; a much longer clip is cut instead."""
        fps, total = cap.get(cv2.CAP_PROP_FPS) or 24, max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        speed = total / fps / seconds
        return min(total - 1, int(t * (speed if speed <= 1.3 else 1.0) * fps))

    def clip_ink(self, frame):
        f = to_page(frame, self.page)
        return to_ink(f, self.tint) if self.grey_rest and not self.last else f      # also when colour only turns up later in the clip

    def clip_page(self, t, seconds):
        cap = cv2.VideoCapture(str(self.clip))
        cap.set(cv2.CAP_PROP_POS_FRAMES, self.clip_place(cap, t, seconds))
        ok, got = cap.read()
        cap.release()
        return self.clip_ink(got) if ok else self.im

    def around(self, seconds):
        """What is added to a clip: ink effects, the camera, the caption and the way in and out."""
        words, plan = self.words(seconds), self.acting or {}
        effects, cam, low = plan.get("effects", []), plan.get("camera", []), self.cap["bottom"]
        tall = self.ink[SAFE_TOP:low].sum() > 400                       # the caption stands beside the drawing: hardly any room to move in
        leave, enter = plan.get("leave"), self.enter

        def frame(f, t):
            f = f.copy()
            for n, e in enumerate(effects):
                puppet.draw_effect(f, e, t, n, self.grey_rest and not self.last)
            z, x, y = puppet.camera_at(cam, t, (W / 2, H * .62))
            z = min(z, 1.05) if tall else z
            if z > 1.001:
                f = cv2.warpAffine(f, np.float32([[z, 0, x - z * x], [0, z, y - z * y]]), (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            if self.cap["strip"]:
                f = self.clear_strip(f)
            elif z > 1.001 and not tall:
                f = self.clear_strip(f, float(ss(1.0, 1.06, z)))
            f = words.draw(page_name(f, self.name), t)
            if enter and t < IN[enter["how"]]:
                return change(f, enter, t, None)
            return change(f, leave, None, seconds - t) if leave and not self.last and seconds - t < IN[leave["how"]] else f
        return frame


# ---------- whole film ----------
def ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _scene(job):
    folder, i, n, acting, enter = job
    cv2.setNumThreads(1)
    folder = Path(folder)
    out, tmp = folder / "work" / f"{i}.mp4", folder / "work" / f"{i}.part.mp4"
    s = Scene(folder, load(folder), i, acting, enter)
    p = subprocess.Popen([ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                          "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-maxrate", "16M", "-bufsize", "24M",
                          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-threads", "1", str(tmp)], stdin=subprocess.PIPE)
    for f in s.frames(n):
        p.stdin.write(np.ascontiguousarray(f).tobytes())
    p.stdin.close()
    if p.wait():
        raise RuntimeError(f"The video encoder stopped on line {i + 1}")
    os.replace(tmp, out)
    return i


HITS = dict(dirt="scratch", exclaim="boing", surprise="boing", question="plink", scribble="grumble", puff="poof")


def hits(acting, seconds, last):
    """The small sounds that go with what Claude planned: (second, which)."""
    a = acting or {}
    out = [(e["t"], HITS[e["kind"]]) for e in a.get("effects", []) if e["kind"] in HITS and e["t"] < seconds]
    out += [(y["t"] - .12, "whoosh") for x, y in zip(a.get("camera", []), a.get("camera", [])[1:]) if y["ease"] == "snap" and abs(y["zoom"] - x["zoom"]) > .05]
    how = (a.get("leave") or {}).get("how")
    if how in ("whip", "iris") and not last:
        out.append((seconds - IN[how], "swish" if how == "whip" else "close"))
    return [(max(0.0, t), k) for t, k in out]


def music(folder, reel, acting, pops, out):
    """Write the sound of the whole reel: Claude's score, a file of the page owner, or the simple tune. -> how ffmpeg should set the level."""
    b, beats = timing(reel)
    n, want = len(beats), reel.get("music") or {}
    lines = [dict(beats=k, mood=l.get("mood", "playful"), sound=l.get("sound", "none"), pops=p, hits=hits(a, k * b, i == n - 1))
             for i, (k, l, p, a) in enumerate(zip(beats, reel["lines"], pops, acting))]
    track = music_file(folder) if want.get("mode") == "file" else None
    if track or want.get("mode", "story") == "story" and (reel.get("score") or {}).get("beats") == beats:   # no music written yet: the simple tune
        score.compose(lines, b, reel.get("seed", 1), out, plan=reel.get("score"), track=track, start=float(want.get("start") or 0))
        return "alimiter=limit=0.89:level=false"                       # quiet moments stay quiet
    tune.compose(lines, reel.get("seed", 1), str(out))
    return "loudnorm=I=-14:TP=-1.5:LRA=11"


def music_file(folder):
    return next(iter(sorted(Path(folder).glob("music.*"))), None)


def new_sound(folder, acting=None):
    """The finished video with other music: the pictures stay as they are. The version before is kept as reel-before.mp4."""
    folder = Path(folder).resolve()
    reel, film = load(folder), folder / "reel.mp4"
    b, beats = timing(reel)
    acting = acting or [None] * len(beats)
    if abs(clip_seconds(str(film), film.stat().st_mtime) - sum(beats) * b) > .2:
        raise ValueError("The scenes changed since this video was made. Press Make it again.")
    pops = [Scene(folder, reel, i, acting[i]).words(beats[i] * b).times() for i in range(len(beats))]
    with tempfile.TemporaryDirectory(prefix="reel-") as d:
        level, tmp = music(folder, reel, acting, pops, Path(d) / "music.wav"), folder / "reel.part.mp4"
        subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(film), "-i", str(Path(d) / "music.wav"), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", level,
                        "-ar", "48000", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(tmp)], check=True)
    os.replace(film, folder / "reel-before.mp4")
    os.replace(tmp, film)
    return film


def render(folder, report=lambda done, total, what: None, acting=None):
    """`acting`: one entry per line from puppet.read, or None where the picture moves as a whole."""
    folder = Path(folder).resolve()
    reel = load(folder)
    work = folder / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    b, beats = timing(reel)
    n, total = len(beats), len(beats) + 2
    cuts, acc = [0], 0
    for k in beats:
        acc += k
        cuts.append(round(acc * b * FPS))
    report(0, total, "Composing the music")
    acting = acting or [None] * n
    pops = [Scene(folder, reel, i, acting[i]).words(beats[i] * b).times() for i in range(n)]     # also checks every picture first
    level = music(folder, reel, acting, pops, work / "music.wav")
    report(1, total, "Drawing the scenes")
    jobs = [(str(folder), i, cuts[i + 1] - cuts[i], acting[i], (acting[i - 1] or {}).get("leave") if i else None) for i in range(n)]
    # fresh workers, not copies of this process: a copy made after reading a clip can freeze
    with get_context("spawn").Pool(max(1, min(6, (os.cpu_count() or 2) // 2))) as pool:
        for d, _ in enumerate(pool.imap_unordered(_scene, jobs), 1):
            report(1 + d, total, f"Drawing the scenes, {d} of {n} done")
    (work / "list.txt").write_text("".join(f"file '{i}.mp4'\n" for i in range(n)), encoding="utf-8")
    report(total - 1, total, "Putting it together")
    tmp = work / "film.mp4"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"), "-i", str(work / "music.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", level, "-ar", "48000", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", "-shortest", str(tmp)], check=True, cwd=work)
    os.replace(tmp, folder / "reel.mp4")
    shutil.rmtree(work, ignore_errors=True)
    report(total, total, "Done")
    return folder / "reel.mp4"


def read_acting(folder, note=lambda text: None):
    """What Claude wrote for every line; None where a scene can't be used, so one mistake doesn't cost the whole video."""
    reel, broken, acting = load(folder), [], []
    for i in range(len(reel["lines"])):
        try:
            acting.append(puppet.read(folder, i + 1))
            Scene(folder, reel, i, acting[i])
        except puppet.ActingError as e:
            broken.append(str(e) if str(e).startswith("scene") else f"scene {i + 1}: {e}")
            acting[i:] = [None]
    for b in broken:
        note(f"Only a simple movement here: {b}")
    if not any(acting):
        raise puppet.ActingError("no scene has a usable acting plan. " + "; ".join(broken)[:400])
    return acting


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    try:
        say = lambda d, t, w: print(json.dumps(dict(done=d, total=t, what=w)), flush=True)
        render(sys.argv[1], say, read_acting(sys.argv[1], lambda text: say(0, 1, text)) if "--acting" in sys.argv else None)
    except Exception as e:
        print(json.dumps(dict(error=str(e) or type(e).__name__)), flush=True)
        sys.exit(1)
