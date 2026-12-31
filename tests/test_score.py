"""The music that follows the story: plans are checked, silence is silent, and other music goes under a finished video without drawing again."""
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
tmp = Path(tempfile.mkdtemp())
os.environ.update(REEL_FOLDER=str(tmp / "reels"), REEL_SETTINGS=str(tmp / "s.json"), REEL_STYLES=str(tmp / "styles"))
import numpy as np
import app, film, makers, score

# ---------- the plan ----------
assert score.chord("Bbmaj7/D") == (2, [10, 2, 5, 9]) and score.chord("F#m")[0] == 6
assert [score.midi(n) for n in ("A4", "Bb3", "Cb4", "B#4", "C#5")] == [69, 58, 59, 72, 73]


def scene(n, chords=(("Dm9", 4), ("Bbmaj7", 4)), **more):
    return dict(dict(scene=n, level=.4, chords=[dict(name=c, beats=b) for c, b in chords], piano="flowing", strings="soft", lead="violin", tune=[dict(at=0, note="A4", beats=3), dict(at=4, note="D5", beats=3)], stop=0, why=""), **more)


def fails(plan, beats, why):
    try:
        score.read(plan, beats)
    except score.ScoreError as e:
        assert why in str(e), e
    else:
        raise AssertionError(f"should fail: {why}")


fails(dict(scenes=[scene(1)]), [8, 8], "scene 2 has no music")
fails(dict(scenes=[scene(1, chords=(("Hm", 8),))]), [8], "isn't a chord")
fails(dict(scenes=[scene(1, tune=[dict(at=0, note="X4", beats=1)])]), [8], "isn't a note")
s = score.read(dict(scenes=[scene(1, chords=(("Dm", 4), ("Gm", 2)), piano="drums", tune=[dict(at=99, note="A4", beats=1)])]), [10])["scenes"][0]
assert s["chords"] == [(0.0, 4.0, "Dm"), (4.0, 6.0, "Gm")] and s["piano"] == "held" and not s["tune"], "too few beats: the last chord holds; unknown words fall back"

# ---------- the sound ----------
beats, b = [8, 8, 8], .5
plan = dict(ticks=0, cartoon=False, scenes=[scene(1, strings="none", lead="piano"), scene(2, level=1, strings="full", stop=4), scene(3, piano="none", strings="none", lead="none", level=.1)])
x = score.master(score.play(score.read(plan, beats), beats, b, 3))
db = lambda a, z: 20 * np.log10(np.sqrt((x[int(a * score.SR):int(z * score.SR)] ** 2).mean()) + 1e-9)
assert len(x) == 12 * score.SR and np.isfinite(x).all() and np.abs(x).max() < .93
assert abs(score.loudness(x) + 16) < .5, score.loudness(x)
assert db(4, 6) > db(0, 4) + 3, "the peak is louder"
assert db(11, 12) < db(4, 6) - 30, "and a silence is silent"

# comic scene sounds only with comic music
heard, real = [], score.tune.small_sounds
score.tune.small_sounds = lambda lines, *a, **k: heard.append([l["sound"] for l in lines]) or real(lines, *a, **k)
for cartoon in (False, True):
    score.compose([dict(beats=4, sound="laugh"), dict(beats=4, sound="steps")], .5, 1, tmp / "s.wav", plan=dict(cartoon=cartoon, scenes=[scene(1), scene(2)]))
assert heard == [["none", "steps"], ["laugh", "steps"]], heard
score.tune.small_sounds = real

# ---------- in the app ----------
c, H, asked = app.app.test_client(), {"X-Reel-Desk": "1"}, []
shutil.copytree(ROOT / "reels" / "braver-in-diapers", tmp / "reels" / "love")
u, f = "/api/reels/love", tmp / "reels" / "love"
for p in f.glob("reel*.mp4"):
    p.unlink()
n = film.timing(film.load(f))[1]


def ask(prompt, schema, model="", timeout=0, pictures=()):
    asked.append(prompt)
    bad = len(asked) == 1
    return dict(about="Nhạc buồn.", ticks=0, cartoon=False, scenes=[scene(k, chords=(("Nope" if bad else "Dm", m),)) for k, m in enumerate(n, 1)])


makers.ask_claude = ask


def job(path):
    r = c.post(u + path, json={}, headers=H).get_json()
    if "error" in r:
        return r["error"]
    while (j := c.get("/api/jobs/" + r["job"]).get_json())["state"] == "running":
        time.sleep(.05)
    return j["text"] if j["state"] == "failed" else ""


def make(seconds):
    subprocess.run([film.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=white:s=108x192:r=30:d={seconds}", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={seconds}", "-shortest", str(f / "reel.mp4")], check=True)


real, makers.claude_bin = makers.claude_bin, lambda: "claude"
assert c.get(u).get_json()["music"]["mode"] == "story", "music written for the story unless you choose other music"
makers.claude_bin = lambda: None
assert c.get(u).get_json()["music"]["mode"] == "tune", "no Claude: the simple tune"
makers.claude_bin = real
c.put(u, json={"music": {"mode": "story", "wish": "Only piano."}}, headers=H)
assert "Make the video first" in job("/music")
make(3)
assert "Make it again" in job("/music"), "the scenes don't fit this video"
assert len(asked) == 2 and "isn't a chord" in asked[1] and "Only piano." in asked[0] and "Caption: " in asked[0], "a mistake is sent back once"
b, _ = film.timing(film.load(f))
make(sum(n) * b)
before = (f / "reel.mp4").read_bytes()
assert not job("/music")
assert "THE MUSIC THERE IS NOW" in asked[-1], "a change starts from the music there is"
v = c.get(u).get_json()
assert v["music"]["wish"] == "" and v["score"]["wish"] == "Only piano.", "a comment that was used: shown as the last one, the box empty for the next"
assert v["score"] == dict(about="Nhạc buồn.", wish="Only piano.", fits=True) and (f / "reel-before.mp4").read_bytes() == before and np.abs(score.decode(f / "reel.mp4")).max() > .2
c.post(u + "/music/back", json={}, headers=H)
assert (f / "reel.mp4").read_bytes() == before, "back to the music before"

# a file of your own
assert "music file" in c.post(u + "/music/file", data={"file": (open(ROOT / "README.md", "rb"), "a.txt")}, headers=H).get_json()["error"]
assert "can't read" in c.post(u + "/music/file", data={"file": (open(ROOT / "README.md", "rb"), "a.mp3")}, headers=H).get_json()["error"]
r = c.post(u + "/music/file", data={"file": (open(ROOT / "sounds" / "violin.ogg", "rb"), "My song.ogg")}, headers=H).get_json()
assert r["music"]["mode"] == "file" and r["music"]["file"] == "My song.ogg"
count = len(asked)
assert not job("/music") and len(asked) == count, "your own file: Claude isn't asked"

# Make it again runs everything: new music, new acting, new drawing
c.put(u, json={"music": {"mode": "story"}}, headers=H)
did = []
app.direct, app.brief, app.render = lambda *a: did.append("acting"), lambda f: f, lambda *a: did.append("drawing")
assert not job("/film") and did == ["acting", "drawing"] and len(asked) == count + 1 and "THE MUSIC THERE IS NOW" not in asked[-1], (did, len(asked) - count)
assert not (f / "reel-before.mp4").exists(), "the old sound belongs to the old pictures"
# keep this music: Make it again doesn't write new music, unless the scenes changed length, then it only fits it
c.put(u, json={"music": {"keep": True}}, headers=H)
count = len(asked)
assert not job("/film") and len(asked) == count and c.get(u).get_json()["music"]["keep"], "the music you kept stays"
r0 = json.loads((f / "reel.json").read_text(encoding="utf-8"))
r0["lines"][0]["seconds"] = 4 if film.length(r0["lines"][0]) != 4 else 8
(f / "reel.json").write_text(json.dumps(r0), encoding="utf-8")
assert not job("/film") and len(asked) == count + 1 and "THE MUSIC THERE IS NOW" in asked[-1] and "Only fit it to the new scene lengths" in asked[-1], "longer scenes: the kept music is fitted"
c.put(u, json={"music": {"keep": False}}, headers=H)
makers.ask_claude = lambda *a, **k: (_ for _ in ()).throw(makers.Problem("Claude is away"))
assert not job("/film"), "no new music is no reason to lose the video"
shutil.rmtree(tmp)
print("score: all good")
