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
                  CODEX_HOME=str(tmp / "cx"), REEL_CODEX=str(fakes.codex(tmp, pics / "3.png")), REEL_CLAUDE=str(fakes.claude(tmp, pics / "reel.mp4")))
os.environ.pop("GEMINI_API_KEY", None)
import app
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
shutil.rmtree(tmp)
print("all good")
