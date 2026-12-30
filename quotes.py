"""Quote ideas for today: quotes from a few free quote-of-the-day sites, scored by how good a reel story they can become."""
import datetime
import html
import json
import re
import urllib.request

from makers import Problem, TEXT, _obj

LONGEST = 22                                   # words: longer won't fit as a caption
WEIGHTS = dict(story=.30, surprise=.25, emotion=.20, today=.15, channel=.10)
INT = dict(type="integer")


# ---------- finding them ----------
def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (reel desk)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _clean(t):
    t = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<!--.*?-->", "", t, flags=re.S)))
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", t)          # wiki links
    t = re.sub(r"'{2,}", "", t)
    return re.sub(r"\s+", " ", t).strip().strip('"“”').strip()


def zen():
    out = [dict(text=q["q"], author=q["a"], source="ZenQuotes · today") for q in json.loads(_get("https://zenquotes.io/api/today"))]
    return out + [dict(text=q["q"], author=q["a"], source="ZenQuotes") for q in json.loads(_get("https://zenquotes.io/api/quotes"))]


def brainy():
    items = re.findall(r"<item>(.*?)</item>", _get("https://www.brainyquote.com/link/quotebr.rss"), re.S)
    pick = lambda tag, x: _clean((re.search(f"<{tag}>(.*?)</{tag}>", x, re.S) or [None, ""])[1])
    return [dict(text=pick("description", x), author=pick("title", x), source="BrainyQuote · today") for x in items]


def wikiquote(day):
    page = f"Wikiquote:Quote_of_the_day/{day:%B}_{day.day},_{day.year}"
    w = json.loads(_get(f"https://en.wikiquote.org/w/api.php?action=parse&page={page}&prop=wikitext&format=json"))["parse"]["wikitext"]["*"]
    q, a = re.search(r"\|\s*quote\s*=(.*?)\n\|", w, re.S), re.search(r"\|\s*author\s*=(.*?)\n", w)
    return [dict(text=_clean(q[1]), author=_clean(a[1]) if a else "", source="Wikiquote · today")] if q else []


def favqs():
    q = json.loads(_get("https://favqs.com/api/qotd"))["quote"]
    return [dict(text=q["body"], author=q["author"], source="FavQs · today")]


SOURCES = dict(zen=zen, brainy=brainy, wikiquote=wikiquote, favqs=favqs)


def _key(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())


def gather(day, used, log=lambda t: None, sources=None):
    """-> (candidates, notes). used: quotes already made into reels. A site that is down is skipped."""
    found, notes = [], []
    for name, get in (sources or SOURCES).items():
        try:
            got = get(day) if name == "wikiquote" else get()
            found += got
            log(f"{name}: {len(got)} quotes")
        except Exception as e:
            notes.append(f"{name} didn't answer")
            log(f"{name} didn't answer: {e}")
    seen, out = {_key(u) for u in used if _key(u)}, []
    for q in found:
        q = dict(text=_clean(q["text"]), author=_clean(q.get("author") or ""), source=q["source"])
        k = _key(q["text"])
        if not k or len(q["text"].split()) > LONGEST or any(k == s or (len(s) > 12 and (s in k or k in s)) for s in seen):
            continue
        seen.add(k)
        out.append(q)
    return out, notes


# ---------- scoring them ----------
SCORES = _obj(quotes=dict(type="array", items=_obj(
    n=INT, text=TEXT, author=TEXT, story=INT, surprise=INT, emotion=INT, today=INT, channel=INT, drop=TEXT, hook=TEXT, hook_vi=TEXT, quote_vi=TEXT, why_vi=TEXT)))

RULES = """QUOTE IDEAS FOR TODAY
You choose quotes for a short cartoon reel channel. Each reel is a little story with an ending that proves the quote, told in pictures with one short caption each, as many pictures as the story needs.
Score every numbered quote below from 1 to 10 on each of these:
- story: can it become a clear story, with someone who wants something, something in the way, and a turn at the end? 10: you can already see the story. 1: an abstract idea with nothing to show ("Life is a journey").
- surprise: is there room for an ending nobody guesses from the first picture that still proves the quote? 10: a twist that makes people watch again. 1: only the obvious, literal story is possible (a "never give up" quote shown as a man climbing a hill).
- emotion: will people laugh, tear up or think "that's me", and send it to someone? 10: they share it. 1: true, but people nod and scroll on.
- today: does it fit what people feel today (the date, the season, holidays this week)? 10: it fits right now. 5: fits any day. 1: feels wrong today.
- channel: does it fit this channel's reels (listed below) without repeating one? 10: same feeling as the channel, a new idea. 1: off-topic, or too close to a reel already made.
Be strict and spread the scores: most quotes are 4 to 7. Score what the quote can become, not how famous it is.

drop: leave it empty, or say in a few English words why the channel must not use the quote: political, religious or hateful; wrongly attributed or made up; too close to a reel already made; not really a quote. Otherwise "".
hook: if it isn't dropped, one sentence in English: the most surprising story you see for it (who, what they want, the twist). Not the literal picture of the quote.
hook_vi: that sentence in natural Vietnamese. quote_vi: the quote in natural Vietnamese. why_vi: one short Vietnamese sentence on why it scored this way.
n: the quote's number; text and author: as given.

Then ADD up to 5 well-known quotes that fit today especially well and would make great stories: real quotes, correctly attributed, not in the list and not used before. Give them n = 0 and score them by the same rules, just as strictly.
Answer for every numbered quote."""


def final(q):
    """The score out of 10. A quote with no room for surprise, or no story, can't top the list."""
    f = sum(WEIGHTS[k] * q[k] for k in WEIGHTS)
    if q["surprise"] <= 4:
        f = min(f, 6)
    if q["story"] <= 4:
        f = min(f, 5)
    return round(f, 1)


def score(cands, day, channel, past, ask):
    """-> scored quotes, best first; dropped ones last, with the reason."""
    if not cands:
        raise Problem("No quote site answered. Check the internet and try again.")
    listed = "\n".join(f"{i}. \"{q['text']}\" ({q['author'] or 'unknown'})" for i, q in enumerate(cands, 1))
    reels = "\n".join(f"- {t}" for t in past[-40:]) or "(none yet)"
    prompt = (RULES + f"\n\nTODAY\n{day:%A, %B} {day.day}, {day.year}" + f"\n\nTHE CHANNEL\n{channel or 'A cartoon quote reel page'}. Reels made so far (title: quote):\n{reels}"
              + f"\n\nTHE QUOTES\n{listed}")
    r = ask(prompt, SCORES, timeout=900)
    clip = lambda v: max(1, min(10, int(v or 1)))
    out, done = [], set()
    for x in r.get("quotes") or []:
        if not isinstance(x, dict):
            continue
        n = int(x.get("n") or 0)
        if 1 <= n <= len(cands) and n not in done:
            done.add(n)
            q = dict(cands[n - 1])
        elif n == 0 and str(x.get("text", "")).strip() and len(str(x["text"]).split()) <= LONGEST:
            q = dict(text=_clean(str(x["text"])), author=_clean(str(x.get("author", ""))), source="Claude · fits today")
            if any(_key(q["text"]) == _key(o["text"]) for o in out + cands):
                continue
        else:
            continue
        q.update({k: clip(x.get(k)) for k in WEIGHTS}, **{k: str(x.get(k) or "").strip() for k in ("drop", "hook", "hook_vi", "quote_vi", "why_vi")})
        q["score"] = final(q)
        out.append(q)
    if len(done) < len(cands) / 2:
        raise Problem(f"The scores came back for only {len(done)} of {len(cands)} quotes. Try again.")
    return sorted(out, key=lambda q: (bool(q["drop"]), -q["score"]))


def today():
    return datetime.date.today()
