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
    if "DIRECTIONS FIRST" in prompt:
        return json.dumps(dict(claim="C", directions=[dict(title=f"Idea {k} of {len(sent)}", premise=f"Premise {k}.", twist="T.", vi_title=f"Ý {k}", vi_premise="P.", vi_twist="B.") for k in range(1, 5)]))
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
# directions first, then the whole story in the same chat
def job(path, body):
    k = c.post(u + path, json=body, headers=H).get_json()["job"]
    while (j := c.get("/api/jobs/" + k).get_json())["state"] == "running":
        time.sleep(.05)
    assert j["state"] == "done", j
    return c.get(u).get_json()


u = "/api/reels/" + c.post("/api/reels", json={"quote": "No struggle, no strength."}, headers=H).get_json()["id"]
r = job("/directions", {})
url, p = sent[-1]
assert not url and makers.RULES in p and "DIRECTIONS FIRST" in p and "TURNED DOWN" not in p, p[-300:]
assert r["directions"]["open"] and len(r["directions"]["items"]) == 4 and not r["lines"], r["directions"]
first = r["directions"]["items"][1]["title"]
r = job("/directions", {})
assert "ALREADY TURNED DOWN" in sent[-1][1] and first in sent[-1][1], "other directions: not the ones turned down"
pick = r["directions"]["items"][2]
r = job("/story", {"direction": 2})
url, p = sent[-1]                                        # the review goes to Codex here
assert url == r["directions"]["chat"]["url"] and url, "the story is written in the chat that proposed the directions"
assert makers.RULES not in p and pick["premise"] in p and pick["title"] in p, p
assert r["lines"] and not r["directions"]["open"] and r["directions"]["picked"] == 2 and r["chat"]["url"] == url, r
r = job("/directions", {})
assert r["title"] + ": " in sent[-1][1] and r["lines"], "the current story counts as turned down too, and stays until a direction is picked"
assert c.post(u + "/directions/close", json={}, headers=H).get_json()["directions"]["open"] is False
k = c.post(u + "/story", json={"direction": 9}, headers=H).get_json()["job"]
while (j := c.get("/api/jobs/" + k).get_json())["state"] == "running":
    time.sleep(.05)
assert j["state"] == "failed" and "gone" in j["text"], j

asked = []


def vi_claude(prompt, schema, model="opus", timeout=0, pictures=()):
    asked.append((model, prompt))
    n = prompt.split("THE STORY\n")[1].count("\n   picture:")
    return dict(title="Tựa", quote="Hãy tò mò.", characters="Một người đàn ông.", meaning="Ý nghĩa.", lines=[dict(text=f"Dòng {k}", picture=f"Cảnh {k}") for k in range(1, n + 1)])


def translate():
    k = c.post(u + "/translate", json={}, headers=H).get_json()["job"]
    while (j := c.get("/api/jobs/" + k).get_json())["state"] == "running":
        time.sleep(.05)
    return j


makers.ask_claude, makers.claude_bin = vi_claude, lambda: "claude"
assert "vi" not in c.get(u).get_json(), "no translation until it's asked for"
assert translate()["state"] == "done"
r = c.get(u).get_json()
assert asked[-1][0] == "sonnet" and "Line 1, answer" in asked[-1][1] and makers.VI_RULES in asked[-1][1], asked[-1]
assert r["vi"]["stale"] is False and r["vi"]["lines"][0] == dict(text="Dòng 1", picture="Cảnh 1") and len(r["vi"]["lines"]) == len(r["lines"]), r["vi"]
c.put(u, json={"lines": {"0": {"text": "Changed."}}}, headers=H)
assert c.get(u).get_json()["vi"]["stale"] is True, "an edit makes the translation out of date"
makers.ask_claude = lambda *a, **k: dict(title="", quote="", characters="", meaning="", lines=[])
j = translate()
assert j["state"] == "failed" and "lines instead of" in j["text"], j
assert c.get(u).get_json()["vi"]["lines"][0]["text"] == "Dòng 1", "a failed translation keeps the old one"
shutil.rmtree(tmp)
print("chat: all good")
