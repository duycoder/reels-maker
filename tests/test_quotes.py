"""Quote ideas for today: quotes from the sites are cleaned and filtered, Claude's scores become one score, the best come first, and the list is kept for the day."""
import datetime, json, os, shutil, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
tmp = Path(tempfile.mkdtemp())
os.environ.update(REEL_FOLDER=str(tmp / "reels"), REEL_SETTINGS=str(tmp / "s.json"), REEL_STYLES=str(tmp / "styles"))
import app, makers, quotes

day = datetime.date(2026, 12, 30)

# ---------- finding ----------
assert quotes._clean("<!-- ⨀ <br/> -->It <br/>goes") == "It goes", "a wiki comment with a tag inside"
assert quotes._clean("It goes [[survival|Survival]] and '''[[wars]]''' <!-- x --> &amp; more") == "It goes Survival and wars & more"


def broken():
    raise OSError("down")


sites = dict(
    zen=lambda: [dict(text="Failure is feedback.", author="Jack Butcher", source="ZenQuotes · today"), dict(text="  failure is FEEDBACK!  ", author="Someone", source="ZenQuotes"),
                 dict(text="word " * 30, author="Long", source="ZenQuotes"), dict(text="You miss 100% of the shots you don't take.", author="Wayne Gretzky", source="ZenQuotes")],
    brainy=broken,
    wikiquote=lambda d: [dict(text="A penny saved is a penny earned.", author="Benjamin Franklin", source="Wikiquote · today")])
cands, notes = quotes.gather(day, ["You miss 100% of the shots you don’t take"], sources=sites)
assert [q["text"] for q in cands] == ["Failure is feedback.", "A penny saved is a penny earned."], "no repeats, nothing too long, nothing already made into a reel"
assert notes == ["brainy didn't answer"], "a site that is down is skipped"

# ---------- scoring ----------
base = dict(story=8, surprise=8, emotion=8, today=8, channel=8)
assert quotes.final(base) == 8.0
assert quotes.final(dict(base, surprise=4)) == 6, "no room for surprise: at most 6"
assert quotes.final(dict(base, story=3, surprise=3)) == 5, "no story: at most 5"
asked = []


def ask(prompt, schema, timeout=0):
    asked.append(prompt)
    row = lambda n, text="", **k: dict(dict(n=n, text=text, author="", drop="", hook="A twist.", hook_vi="Bất ngờ.", quote_vi="Câu.", why_vi="Vì.", **base), **k)
    return dict(quotes=[row(1, story=5, surprise=5, emotion=5, today=5, channel=5), row(2, drop="too close to a reel"), row(1, story=10),
                        row(0, "The best time to plant a tree was 20 years ago.", author="Proverb", story=10, surprise=8), row(0, "A penny saved is a penny earned.")])


got = quotes.score(cands, day, "Quiet Fuel", ["The Love: You miss 100%"], ask)
assert "Wednesday, December 30, 2026" in asked[0] and "Quiet Fuel" in asked[0] and "The Love: You miss 100%" in asked[0] and '1. "Failure is feedback." (Jack Butcher)' in asked[0]
assert [q["text"] for q in got] == ["The best time to plant a tree was 20 years ago.", "Failure is feedback.", "A penny saved is a penny earned."], [q["text"] for q in got]
assert got[0]["source"] == "Claude · fits today" and got[0]["score"] == 8.6 and got[1]["score"] == 5.0 and got[1]["author"] == "Jack Butcher", "a quote is scored once; Claude's own picks are marked"
assert got[-1]["drop"] == "too close to a reel", "dropped ones go last"
try:
    quotes.score(cands, day, "", [], lambda *a, **k: dict(quotes=[]))
    raise AssertionError("no scores must fail")
except makers.Problem as e:
    assert "only 0 of 2" in str(e)

# ---------- in the app ----------
c, H = app.app.test_client(), {"X-Reel-Desk": "1"}
(tmp / "reels" / "old").mkdir(parents=True)
(tmp / "reels" / "old" / "reel.json").write_text(json.dumps(dict(id="old", title="The Love", quote="You miss 100% of the shots you don't take", lines=[])), encoding="utf-8")
quotes.SOURCES, quotes.today = sites, lambda: day
makers.claude_bin, makers.ask_claude = lambda: "claude", lambda prompt, schema, model="", timeout=0: ask(prompt, schema)
assert c.get("/api/quotes").get_json() == dict(day="2026-12-30", items=None), "nothing found yet"
r = c.post("/api/quotes", json={}, headers=H).get_json()
while (j := c.get("/api/jobs/" + r["job"]).get_json())["state"] == "running":
    time.sleep(.05)
assert j["state"] == "done", j
v = c.get("/api/quotes").get_json()
assert v["day"] == "2026-12-30" and v["items"][0]["score"] == 8.6 and v["notes"] == ["brainy didn't answer"] and "The Love: You miss 100%" in asked[-1]
assert (tmp / "reels" / ".quotes" / "2026-12-30.json").exists() and [x["id"] for x in c.get("/api/reels").get_json()] == ["old"], "kept for the day, not a reel"
shutil.rmtree(tmp)
print("quotes: all good")
