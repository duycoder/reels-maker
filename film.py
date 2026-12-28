"""Turns a reel folder (reel.json + pictures) into preview frames and the final MP4.

Run directly to render:  python film.py reels/<id>
"""
import json, math, os, re, shutil, subprocess, sys
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import tune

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


def timing(reel):
    """Beat length in seconds, and for each line how many beats it stays up."""
    b = tune.beat_length(reel.get("seed", 1))
    beats = []
    n = len(reel["lines"])
    for i, line in enumerate(reel["lines"]):
        words = len(line["text"].split())
        k = max(4, 2 * round((1.3 + 0.33 * words) / b / 2))
        beats.append(max(k, 8) if i == n - 1 else min(k, 10))
    return b, beats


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
        out.append(dict(x0=cx - wid / 2 - 16, x1=cx + wid / 2 + 16, y0=a, y1=b, mask=np.asarray(im, np.float32) / 255, at=t))
    return dict(lines=out, strip=strip, bottom=int(y + (len(lines) - .3) * size * 1.12))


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


class Scene:
    def __init__(self, folder, reel, i):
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
        self.cap = layout(self.line["text"], self.ink)
        if self.cap["strip"]:
            self.im = self.clear_strip(im)
        self.sat = sat

    def clear_strip(self, im):
        paper = np.float32(np.median(im[:60].reshape(-1, 3), 0))
        y = np.arange(H, dtype=np.float32)
        a = (1 - ss(self.cap["bottom"] + 10, self.cap["bottom"] + 130, y))[:, None, None] * .93
        return (im * (1 - a) + paper * a).astype(np.uint8)

    def still(self):
        Y, X = np.mgrid[0:H, 0:W].astype(np.float32)
        return page_name(write_on(self.im.copy(), self.cap, 99, X, Y), self.name)

    def frames(self, n):
        rng = np.random.default_rng(self.i + 3)
        Y, X = np.mgrid[0:H, 0:W].astype(np.float32)
        noise = lambda s: cv2.resize(rng.normal(0, 1, (H // s + 2, W // s + 2)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
        if self.clip:
            yield from self.clip_frames(n, X, Y)
            return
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
            yellow = (f[..., 2] > 170) & (f[..., 1] > 130) & (f[..., 0] < 130)          # start from the sun if there is one
            pick = yellow if yellow.sum() > 1500 else self.sat > 75
            py, px = np.nonzero(pick)
            dist = np.hypot(X - np.median(px), Y - np.median(py))
            far = float(dist.max())
        move = self.line.get("motion", "breathe")
        for k in range(n):
            t, u = k / FPS, k / max(1, n - 1)
            f = self.im
            if colour_in:
                r = (1 - (1 - min(1, max(0, (t - .5) / 1.6))) ** 2) * (far + 260) - 140
                m = np.clip((r + edge - dist) / 90, 0, 1)[..., None]
                f = (grey * (1 - m) + self.im * m).astype(np.uint8)
            z = z0 + (z1 - z0) * u
            bx, by = boil[(k // 4) % 4]
            cx, cy = fx * W, fy * H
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
            f = cv2.remap(f, (X - cx) / z + cx + bx - w * dx, (Y - cy) / z + cy + by - w * dy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            yield page_name(write_on(f, self.cap, t, X, Y), self.name)

    def clip_frames(self, n, X, Y):
        cap = cv2.VideoCapture(str(self.clip))
        fps = cap.get(cv2.CAP_PROP_FPS) or 24
        total = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        speed = min(1.0, total / fps / (n / FPS))                      # a short clip is slowed, a long one is cut
        have, frame = -1, None
        for k in range(n):
            want = min(total - 1, int(k / FPS * speed * fps))
            while have < want:
                ok, got = cap.read()
                if not ok:
                    break
                have, frame = have + 1, got
            f = to_page(frame, self.page)
            if self.coloured and self.grey_rest and not self.last:
                f = to_ink(f, self.tint)
            if self.cap["strip"]:
                f = self.clear_strip(f)
            yield page_name(write_on(f.copy(), self.cap, k / FPS, X, Y), self.name)
        cap.release()


# ---------- whole film ----------
def ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _scene(job):
    folder, i, n = job
    cv2.setNumThreads(1)
    folder = Path(folder)
    out, tmp = folder / "work" / f"{i}.mp4", folder / "work" / f"{i}.part.mp4"
    s = Scene(folder, load(folder), i)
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


def render(folder, report=lambda done, total, what: None):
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
    pens = [[c["at"] for c in Scene(folder, reel, i).cap["lines"]] for i in range(n)]     # also checks every picture first
    tune.compose([dict(beats=k, mood=l.get("mood", "playful"), sound=l.get("sound", "none"), pen=p)
                  for k, l, p in zip(beats, reel["lines"], pens)], reel.get("seed", 1), str(work / "music.wav"))
    report(1, total, "Drawing the scenes")
    jobs = [(str(folder), i, cuts[i + 1] - cuts[i]) for i in range(n)]
    # fresh workers, not copies of this process: a copy made after reading a clip can freeze
    with get_context("spawn").Pool(max(1, min(4, (os.cpu_count() or 2) - (1 if (os.cpu_count() or 2) > 2 else 0)))) as pool:
        for d, _ in enumerate(pool.imap_unordered(_scene, jobs), 1):
            report(1 + d, total, f"Drawing the scenes, {d} of {n} done")
    (work / "list.txt").write_text("".join(f"file '{i}.mp4'\n" for i in range(n)), encoding="utf-8")
    report(total - 1, total, "Putting it together")
    tmp = work / "film.mp4"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"), "-i", str(work / "music.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", "-shortest", str(tmp)], check=True, cwd=work)
    os.replace(tmp, folder / "reel.mp4")
    shutil.rmtree(work, ignore_errors=True)
    report(total, total, "Done")
    return folder / "reel.mp4"


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    try:
        render(sys.argv[1], lambda d, t, w: print(json.dumps(dict(done=d, total=t, what=w)), flush=True))
    except Exception as e:
        print(json.dumps(dict(error=str(e) or type(e).__name__)), flush=True)
        sys.exit(1)
