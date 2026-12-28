"""python tests/test_app.py"""
import json, os, shutil, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import fakes
tmp = Path(tempfile.mkdtemp())
pics = ROOT / "reels" / "braver-in-diapers"
srv = fakes.gemini(8799 - 90, pics)
threading.Thread(target=srv.serve_forever, daemon=True).start()
shutil.copytree(ROOT / "reels" / "be-yourself", tmp / "reels" / "be-yourself")
os.environ.update(REEL_GEMINI_URL="http://127.0.0.1:8709", REEL_FOLDER=str(tmp / "reels"), REEL_SETTINGS=str(tmp / "s.json"), REEL_STYLES=str(tmp / "styles"),
                  CODEX_HOME=str(tmp / "cx"), REEL_CODEX=str(fakes.codex(tmp, pics / "3.png")), REEL_CLAUDE=str(fakes.claude(tmp)))
os.environ.pop("GEMINI_API_KEY", None)
import logging
import cv2
import numpy as np
import app, desklog
logged = []
seen = logging.Handler()
seen.emit = lambda r: logged.append(r.getMessage())
desklog.logger.addHandler(seen)
c = app.app.test_client()
H = {"X-Reel-Desk": "1"}


def wait(r):
    k = r.get_json()["job"]
    while (j := c.get("/api/jobs/" + k).get_json())["state"] == "running":
        time.sleep(.1)
    return j


assert c.post("/api/reels", json={"quote": "x"}).status_code == 403, "other websites must not write"
assert c.get("/api/reels", headers={"Host": "evil.example"}).status_code == 403
u = "/api/reels/be-yourself"
assert "Add your Gemini key" in wait(c.post(u + "/lines/0/draw", json={"with": "gemini"}, headers=H))["text"]
c.put("/api/settings", json={"gemini_key": "bad", "draw_with": "gemini", "write_with": "codex", "review_with": "codex", "clean_with": "codex",
                             "gemini_cdp_port": "1", "chatgpt_cdp_port": "1"}, headers=H)          # never a real browser in tests
assert "didn't accept" in c.get("/api/check").get_json()["gemini"]["text"]
s = c.put("/api/settings", json={"gemini_key": "good-key"}, headers=H)
assert "good-key" not in s.get_data(as_text=True), "the key must never reach the page"
ck = c.get("/api/check").get_json()
assert ck["claude"]["ok"] and ck["codex"]["ok"] and ck["gemini"]["models"] == ["gemini-3.1-flash-image", "gemini-9-flash-image"], ck
for i in range(9):
    j = wait(c.post(f"{u}/lines/{i}/draw", json={}, headers=H))
    if i == 3:
        assert j["state"] == "failed" and j["blocked"], j
        assert wait(c.post(f"{u}/lines/3/reword", json={}, headers=H))["state"] == "done"
        assert "train" in c.get(u).get_json()["lines"][3]["picture"]
        j = wait(c.post(f"{u}/lines/3/draw", json={"with": "codex"}, headers=H))
    assert j["state"] == "done", j
assert c.get(u).get_json()["lines"][8]["marked"] is False
assert wait(c.post(u + "/lines/8/clean", json={}, headers=H))["state"] == "done", "Codex removes the marker"
refs = [n for p, n, g in srv.handler.seen]
assert refs[1] == 1 and max(refs) == 3, refs
assert c.get(u + "/lines/0/frame.jpg").data[:2] == b"\xff\xd8"

# Google Flow: the picture becomes a clip, Claude decides what happens, the picture can come back
import flow, makers
asked = []


def fake_flow(job, folder, say):
    b = json.loads(Path(job).read_text(encoding="utf-8"))
    assert Path(b["start_frame"]).exists() and b["duration"] in app.film.LENGTHS and "The cat waves." in b["prompt"], b
    asked.append(b["project_url"])
    out = Path(job).parent / "made.mp4"
    v = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"), 24, (720, 1280))
    for k in range(24 * b["duration"]):
        im = np.full((1280, 720, 3), 240, np.uint8)
        cv2.circle(im, (200 + 3 * k, 900), 60, (20, 20, 20), -1)
        v.write(im)
    v.release()
    return dict(ok=True, file=str(out), project_url="https://flow/project/1")


def fake_look(p, schema, model="", pictures=()):
    """Claude: writes the action, then looks at the clip. The first breaks near its end, the second right away."""
    if not pictures:
        return dict(action="The cat waves.")
    assert "The cat waves." in p and cv2.imread(str(pictures[0])).shape == (960, 2160, 3)
    return dict(seen=True, good=15 if len(asked) == 1 else 3, wrong="The cat slides out.")


flow.run, flow.status, flow.PAUSE = fake_flow, lambda s: dict(ok=True, text="Ready"), (0, 0)
real, makers.ask_claude = makers.ask_claude, fake_look
for i in (0, 2):
    j = wait(c.post(f"{u}/lines/{i}/animate", json={}, headers=H))
    assert j["state"] == "done", j
makers.ask_claude = real
l = c.get(u).get_json()["lines"]
assert asked == [None, "https://flow/project/1"] and l[0]["clip"] and l[2]["clip"] and l[0]["still"] and l[0]["action"] == "The cat waves.", (asked, l[0])
assert c.get(u + "/lines/0/clip.mp4").status_code == 200
# the length of a scene: chosen, or as long as the caption needs
auto = l[1]["lasts"]
more = c.put(u, json={"lines": {"1": {"seconds": 8}}}, headers=H).get_json()["lines"][1]["lasts"]
assert 4 <= auto < 7 < more < 9 and c.put(u, json={"lines": {"1": {"seconds": 0}}}, headers=H).get_json()["lines"][1]["lasts"] == auto, (auto, more)
one = c.put(u, json={"lines": {"0": {"seconds": 8}}}, headers=H).get_json()["lines"][0]
assert "slow motion" in one["clip_note"], one["clip_note"]
c.put(u, json={"lines": {"0": {"seconds": 0}}}, headers=H)
cut, whole = [int(cv2.VideoCapture(str(tmp / "reels" / u.split("/")[-1] / f"{n}.mp4")).get(7)) for n in (1, 3)]
assert whole in (96, 144, 192) and .9 < cut / 144 < .96 and l[0]["clip_note"].startswith("Cut to 5.6 s") and l[2]["clip_note"].startswith("Look at this clip"), (cut, whole, l[0]["clip_note"], l[2]["clip_note"])
assert not c.post(u + "/lines/2/still", json={}, headers=H).get_json()["lines"][2]["clip"], "back to the picture"
j = wait(c.post(u + "/film", json={}, headers=H))
assert j["state"] == "done", j
assert len(c.get(u + "/reel.mp4").data) > 1e6
st = c.get("/api/styles").get_json()
assert [x["id"] for x in st] == ["ink-cartoon"] and st[0]["samples"] == ["sample-1.png"], st
w = c.post("/api/styles", json={"name": "Watercolour", "prompt": "Soft watercolour."}, headers=H).get_json()
assert "Add one or more sample" in c.post(f"/api/styles/{w['id']}/analyze", json={}, headers=H).get_json()["error"]
r = c.post("/api/reels", json={}, headers=H).get_json()
v = "/api/reels/" + r["id"]
assert "quote first" in wait(c.post(v + "/story", json={}, headers=H))["text"]
assert c.put(v, json={"quote": "Đừng chạy theo, hãy buông!", "style": w["id"]}, headers=H).get_json()["colour_last"] is False
assert wait(c.post(v + "/story", json={}, headers=H))["state"] == "done"
assert c.get(v).get_json()["lines"][0]["text"] == "Line 1 is new."
rv = c.get(v).get_json()["review"]
assert rv["score"] == 6 and rv["problems"][0]["line"] == 7 and not rv["stale"], rv
assert wait(c.post(v + "/story", json={"fix": True}, headers=H))["state"] == "done"
assert wait(c.post(v + "/story", json={"note": "line 4 is strange"}, headers=H))["state"] == "done"
assert c.get(v).get_json()["lines"][0]["text"] == "Line 1 is changed."
assert "review" in c.get(v).get_json()
assert "still need a picture" in c.post(v + "/film", json={}, headers=H).get_json()["error"]
log = "\n".join(logged)
for want in ("Save settings: ", "gemini_key (hidden)", "[be-yourself · Draw picture 1] Started", "[be-yourself · Draw picture 1] FAILED", "[be-yourself · Remove marker from picture 9] Done in",
             "Saved picture 9", "[be-yourself · Make the video] Video saved", "Only a simple movement here: scene 2, part all: it is on 'nobody'", "1. Line 1 is new.", "gave it 6/10", "Đừng chạy theo", "NOT DONE, These lines still need a picture"):
    assert want in log, (want, log)
assert "good-key" not in log, "the key must never be logged"
assert "GET /api/jobs" not in log, "polling stays quiet"
shutil.rmtree(tmp)
print("all good")
