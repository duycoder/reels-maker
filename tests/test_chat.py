"""python tests/test_chat.py: a fix goes on in the ChatGPT chat that wrote the story."""
import json, os, shutil, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import fakes
tmp = Path(tempfile.mkdtemp())
os.environ.update(REEL_FOLDER=str(tmp / "reels"), REEL_SETTINGS=str(tmp / "s.json"), REEL_STYLES=str(tmp / "styles"), CODEX_HOME=str(tmp / "cx"), REEL_CODEX=str(fakes.codex(tmp, "none")))
import app, makers, web_ai
c, H = app.app.test_client(), {"X-Reel-Desk": "1"}
sent, gone = [], set()


def chatgpt(site, prompt, files, s, log=None, timeout=0, chat=None):
    url = chat.get("url", "")
    sent.append((url, prompt))
    if url in gone:
        raise makers.ChatGone("gone")
    chat["url"] = url or f"https://chatgpt.com/c/{len(sent)}"
    return json.dumps(dict(title="T", idea="I", characters="A man.", credit="", post="P", checks=[],
                           lines=[dict(text=f"Line {k}, answer {len(sent)}.", picture=f"Scene {k}.", motion="still", mood="playful", sound="none") for k in range(1, 6)]))


web_ai.ask = chatgpt


def story(body):
    k = c.post(u + "/story", json=body, headers=H).get_json()["job"]
    while (j := c.get("/api/jobs/" + k).get_json())["state"] == "running":
        time.sleep(.05)
    assert j["state"] == "done", j
    return sent[-1]


c.put("/api/settings", json={"write_with": "web", "review_with": "codex"}, headers=H)
u = "/api/reels/" + c.post("/api/reels", json={"quote": "Stay curious."}, headers=H).get_json()["id"]
url, p = story({})
assert not url and makers.RULES in p, "the first story starts a new chat"

c.put(u, json={"lines": {"1": {"text": "My own words."}}}, headers=H)
url, p = story({"fix": True, "note": "Keep the cat."})
assert url == "https://chatgpt.com/c/1", "a fix goes on in the same chat"
assert makers.RULES not in p and "My own words." in p and "Line 7 has no cause." in p and "Keep the cat." in p, p

url, p = story({"note": "Line 4 is strange"})
assert url == "https://chatgpt.com/c/1", "a rewrite too"

gone.add("https://chatgpt.com/c/1")
url, p = story({"note": "Shorter"})
assert not url and makers.RULES in p, "a deleted chat: start a new one"
assert "Line 7 has no cause." in p and "Line 4 is strange" in p and "HOW TO FIX" not in p and "answer 3" in p, "with the earlier comments and the current story"
url, _ = story({"note": "Funnier"})
assert url and url not in gone, "and then go on in the new one"

c.put(u, json={"quote": "Another quote."}, headers=H)
url, p = story({"note": "New quote"})
assert not url and "Line 4 is strange" not in p, "another quote starts over"
shutil.rmtree(tmp)
print("chat: all good")
