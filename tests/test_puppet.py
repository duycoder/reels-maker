"""The puppet: parts move, everything else stays, mistakes are explained, and the caption comes in word by word."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import film, puppet

FOLDER = Path(__file__).resolve().parent.parent / "reels" / "braver-in-diapers"
reel = film.load(FOLDER)
plain = film.Scene(FOLDER, reel, 0)
ys, xs = np.nonzero(plain.ink[600:1500])
cx, cy = int(np.median(xs)), int(np.median(ys)) + 600
box = lambda r: [[cx - r, cy - r], [cx + r, cy - r], [cx + r, cy + r], [cx - r, cy + r]]
diff = lambda a, b: np.abs(a.astype(int) - b.astype(int)).max(2)


def scene(**s):
    return film.Scene(FOLDER, reel, 0, puppet.read_scene(s, 1))


# a part that doesn't move leaves the drawing as it was
still = scene(parts=[dict(name="a", outline=box(120), pivot=[cx, cy + 120])])
assert diff(still.puppet.frame(1), plain.im).max() <= 6, diff(still.puppet.frame(1), plain.im).max()

# a cut part and a bent part move, and nothing far away does
for bend in (False, True):
    s = scene(parts=[dict(name="a", bend=bend, outline=box(120), pivot=[cx, cy + 120], keys=[dict(t=.5, turn=0), dict(t=1, turn=10)])])
    assert diff(s.puppet.frame(.2), plain.im).max() <= 6, "it waits for its first key"
    d = diff(s.puppet.frame(1.5), plain.im) > 40
    assert d[cy - 120:cy + 120, cx - 120:cx + 120].sum() > 300, bend
    far = np.ones_like(d)
    far[max(0, cy - 260):cy + 260, max(0, cx - 260):cx + 260] = False
    assert not (d & far).any(), bend

# a child follows its parent; a pivot on a bend moves with it
two = scene(parts=[dict(name="body", bend=True, outline=box(150), pivot=[cx, cy + 150], keys=[dict(t=0, turn=8)]), dict(name="head", on="body", outline=box(50), pivot=[cx, cy - 40])])
m = two.puppet.follow("head", [cx, cy - 40], 1) @ np.array([cx, cy - 40, 1])
assert m[0] > cx + 8, m

# every effect and every way a word can move draws something, also at the edge of the page
for kind in puppet.EFFECTS:
    im = np.full((1920, 1080, 3), 240, np.uint8)
    for at in ([540, 900], [4, 6], [1078, 1916]):
        for t in np.arange(0, 2, .1):
            puppet.draw_effect(im, dict(kind=kind, at=at, t=.1, until=None), t, 0)
    assert (im != 240).any(), kind
word = reel["lines"][0]["text"].split()[1]
for enter in puppet.ENTERS:
    s = scene(words=dict(enter=enter))
    count = lambda t: int((diff(s.words(3).draw(np.full((1920, 1080, 3), 240, np.uint8), t), np.full((1920, 1080, 3), 240, np.uint8)) > 60).sum())
    assert count(0) == 0 and 0 < count(.4) < count(2) and count(2.999) < count(2) / 10, enter
for do in puppet.STRESS:
    s = scene(words=dict(stress=[dict(word=word.upper() + ",", do=do)]))
    w = s.words(4)
    assert [x["stress"] for x in w.words].count(do) == 1, do
    a, b = (x.words(4).draw(np.full((1920, 1080, 3), 240, np.uint8), 2.2) for x in (s, plain))
    assert (diff(a, b) > 60).sum() > 100, do

# mistakes are explained in words that say what to change
for bad, want in ((dict(parts=[dict(name="a", outline=box(9), pivot=[1])]), "pivot must be [x, y]"), (dict(parts=[dict(name="a", on="b", outline=box(9), pivot=[1, 1])]), "isn't listed before it"),
                  (dict(parts=[dict(name="a", outline=box(9), pivot=[1, 1], keys=[dict(t=0, turn="x")])]), "must be a number"), (dict(effects=[dict(kind="rain", at=[1, 1])]), "isn't one of"),
                  (dict(eyes=[dict(on="a", outline=box(9))]), "there is no part"), (dict(parts=[dict(name="a", outline=[[0, 0], [1, 1]], pivot=[1, 1])]), "at least 3 points")):
    try:
        puppet.read_scene(bad, 4)
    except puppet.ActingError as e:
        assert want in str(e) and "scene 4" in str(e), e
    else:
        raise AssertionError(want)
# around a clip: the camera, the ink effects, the way out
plan = puppet.read_scene(dict(camera=[dict(t=0, zoom=1), dict(t=1, zoom=1.4, at=[800, 1000], ease="snap")], effects=[dict(kind=k, at=[500, 600], t=0) for k in ("exclaim", "question", "scribble")],
                              leave=dict(how="iris", at=[600, 1200])), 1)
assert puppet.camera_at(plan["camera"], 0, (0, 0))[0] == 1 and puppet.camera_at(plan["camera"], 1, (0, 0)) == (1.4, 800, 1000)
paper = np.full((1920, 1080, 3), 240, np.uint8)
for e in plan["effects"]:
    im = paper.copy()
    puppet.draw_effect(im, e, .8, 0)
    ys, xs = np.nonzero(im[..., 0] < 120)
    assert len(ys) > 300 and abs(xs.mean() - 500) < 40 and ys.min() > 440, e
shut, open_ = film.change(paper, plan["leave"], None, 0), film.change(paper, plan["leave"], None, 5)
assert shut.max() < 40 and (open_ == 240).all() and (film.change(paper, dict(how="whip"), .1, None) == 240).all()
assert [k for _, k in film.hits(plan, 5, False)] == ["boing", "plink", "grumble", "whoosh", "close"]
try:
    puppet.read_scene(dict(leave="explode"), 1)
    raise SystemExit("a wrong way out must be refused")
except puppet.ActingError:
    pass
print("puppet: all good")
