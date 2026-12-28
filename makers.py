"""ChatGPT (through the Codex login on this computer) writes. Gemini or Codex draws."""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import film
import tune

GEMINI = os.environ.get("REEL_GEMINI_URL", "https://generativelanguage.googleapis.com").rstrip("/")


class Problem(Exception):
    """Something the person can fix. `blocked` means the picture maker refused the description."""

    def __init__(self, text, blocked=False):
        super().__init__(text)
        self.blocked = blocked


# ---------- Codex ----------
def codex_bin():
    return os.environ.get("REEL_CODEX") or shutil.which("codex")


def codex_status():
    exe = codex_bin()
    if not exe:
        return dict(ok=False, text="Codex isn't installed. Run: npm install -g @openai/codex")
    try:
        r = subprocess.run([exe, "login", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return dict(ok=False, text="Codex didn't start. Open a terminal and check that `codex` runs.")
    if r.returncode:
        return dict(ok=False, text="Codex isn't signed in. Run: codex login")
    return dict(ok=True, text=((r.stdout + r.stderr).strip().splitlines() or ["Signed in"])[-1][:80])


def _codex(prompt, workdir, args, optional, timeout):
    """Run `codex exec`. Older versions don't know every flag, so unknown ones are dropped and it tries again."""
    exe = codex_bin()
    if not exe:
        raise Problem("Codex isn't installed. Run `npm install -g @openai/codex`, then `codex login`.")
    optional = list(optional)
    while True:
        # the prompt goes through stdin, so nothing typed in the app ever becomes part of a command
        cmd = [exe, "exec", *args, *[x for o in optional for x in o], "--skip-git-repo-check", "--sandbox", "read-only", "-C", str(workdir), "--json", "-"]
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Problem(f"ChatGPT took longer than {timeout // 60} minutes. Try again.")
        bad = re.search(r"unexpected argument '(--[\w-]+)", r.stderr)
        drop = next((o for o in optional if bad and o[0] == bad.group(1)), None)
        if r.returncode and drop:
            optional.remove(drop)
            continue
        break
    thread, errors = None, []
    for line in r.stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("type") == "thread.started":
            thread = e.get("thread_id")
        elif e.get("type") in ("error", "turn.failed"):
            errors.append(e.get("message") or (e.get("error") or {}).get("message") or "")
    if r.returncode:
        why = (errors or (r.stderr.strip().splitlines()[-1:] or ["no reason given"]))[-1]
        low = why.lower()
        if "usage limit" in low or "rate limit" in low or "quota" in low:
            raise Problem("Your ChatGPT plan has reached its Codex limit for now. " + why[:200])
        if "login" in low or "logged" in low or "401" in low or "auth" in low:
            raise Problem("Codex isn't signed in. Run `codex login` in a terminal and choose ChatGPT.")
        raise Problem("Codex stopped: " + why[:300])
    return thread


def ask(prompt, schema, search=False, timeout=600):
    """Ask ChatGPT for an answer in a fixed shape."""
    with tempfile.TemporaryDirectory(prefix="reel-") as d:
        d = Path(d)
        (d / "shape.json").write_text(json.dumps(schema), encoding="utf-8")
        _codex(prompt, d, ["--output-schema", str(d / "shape.json"), "-o", str(d / "answer.json")],
               [("--ephemeral",), ("--ignore-user-config",)] + ([("--web-search", "live")] if search else []), timeout)
        try:
            raw = (d / "answer.json").read_text(encoding="utf-8")
            return json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except (OSError, ValueError):
            raise Problem("ChatGPT's answer came back unreadable. Try again.")


def ask_web(web_ask, prompt, schema, search=False, timeout=900):
    """The same question to ChatGPT on the web. `web_ask(text)` returns its answer; the shape is asked for in words."""
    text = web_ask(prompt + "\n\nANSWER FORMAT\n" + ("Search the web to check the facts before you answer.\n" if search else "") +
                   "Answer with only one JSON object that follows this JSON schema, in a single ```json code block, and nothing else.\n" + json.dumps(schema))
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        raise Problem("ChatGPT's answer came back unreadable. Try again.")


# ---------- the story ----------
def _obj(**p):
    return dict(type="object", properties=p, required=list(p), additionalProperties=False)


TEXT = dict(type="string")
STORY = _obj(
    title=TEXT, idea=TEXT, characters=TEXT, credit=TEXT, post=TEXT,
    lines=dict(type="array", items=_obj(text=TEXT, picture=TEXT, motion=dict(type="string", enum=film.MOTIONS),
                                        mood=dict(type="string", enum=tune.MOODS), sound=dict(type="string", enum=tune.SOUNDS))),
    checks=dict(type="array", items=_obj(claim=TEXT, verdict=dict(type="string", enum=["true", "false", "unsure"]), note=TEXT, url=TEXT)))

RULES = """You write very short cartoon reels for a Facebook page: a few pictures, each with one short caption, ending on a quote.
Your only job now is the text and a description of each picture. Do not write files or run commands. Answer only in the requested shape.

HOW LONG
- As many pictures as the story needs, between 4 and 10. Most good ones need 5 to 7. Never add a picture just to fill time: if two lines show the same thing, merge them.

THE STORY
- One person, one small situation, told as cause and effect. Find the story inside the quote first: what does the quote say happens, or goes wrong, when people ignore it? Tell exactly that.
- Before writing, put the quote's claim in one sentence, as a mechanism (for "Be yourself; everyone else is already taken": a copy loses because the original is already there, and what is yours wins because nobody else has it). The complication must be that mechanism biting the person, and the turn must be the person seeing it. Write the story so it fits this quote and no other.
- A cause is something a character does or sees because of the line before. Coincidences and accidents (two people bump into each other, an object happens to be in a bag) are not causes, even with "so" or "but" written in front.
- Shape: a want (what the person is after, and why), an attempt, a complication the attempt itself causes, a turning point with a visible cause (something happens or someone does something that makes the person see it; never "next time" with no reason), then one small, believable action.
- Connect every line to the one before with "so", "but" or "because", never "and then". Test it: put "so" or "but" between each pair of lines. If it only works with "and then", the line is padding or the order is wrong.
- Escalate: each picture must show something new. Three pictures of the same suffering is one picture.
- The quote must be the logical conclusion of what was shown, and every part of it must be earned. For a two-part quote, the story shows both parts, not just the first.
- Build it on something nearly every viewer has lived, so they think "that's me". A real fact is welcome only if it fits the story naturally.
- Line 1 stops people scrolling. One line near the end is the kind people send to a friend. Funny first, then true. Never preachy, no magic ending.

THE WORDS
- Write in the language of the quote. Plain words that a non-native reader gets in two seconds. At most 10 words per line. Simple action verbs.
- Speak to the viewer as "you" where it fits.
- The last line (or the last two, for a two-part quote) is the quote itself, word for word. Its picture is the payoff of the story (the small action, or its result), never a repeat of the picture before.

THE PICTURES
- One simple visual joke each, one or two characters, almost no background. Nothing that needs reading.
- The caption is added later by the app: never put a caption, speech bubble, sign or any words in the picture description.
- Describe what happens and how the characters feel, in two or three sentences. Don't repeat style words (ink, watercolour, paper, "single-panel gag"): the artist already has THE ART STYLE.
- The same characters return. Describe them once in `characters`: only face, hair, body and clothes, never the art style. The page has a mascot: a big, grumpy, fluffy black cat. Give it a small role in the story (it reacts, it knows better, it gets the last laugh) or leave it out.
- All original. No real people, brands, logos, or anything that looks like a known film or cartoon character. Everyone is dressed.
- Follow THE ART STYLE below when you describe each picture.

FOR EACH LINE
- motion: still, breathe (calm), wobble (unsteady or walking), hop (reaching, running), shake (fear, strain), laugh (a crowd laughing).
- mood of the music: playful, sad, tender, windup (just before the end), finale (last line only).
- sound: none, thud (a fall), crash (things breaking), clang (a pot), ding (an idea, something shiny), ring (a phone or bicycle bell), steps, laugh.

THE REST
- title: under 8 words. idea: one sentence, what the story says.
- credit: who really said the quote. Look it up. If famous attributions are wrong or unproven, leave credit empty and explain it in checks.
- post: the Facebook text. First line must make sense without the video and be about the reader. Then one easy question to answer in a comment. End with the credit if there is one and 3 hashtags. Do not explain the joke.
- checks: every fact and the quote's origin, with what you found and a link. Say "unsure" when you can't confirm it.

AN EXAMPLE OF THE RIGHT LEVEL (quote: Stay hungry. Stay foolish.)
1 You used to fall 17 times an hour. / 2 You looked ridiculous. / 3 You didn't care. You wanted that cookie. / 4 So you learned to walk. / 5 Now you fail once, / 6 and you never try again. / 7 You were braver in diapers. / 8 Stay hungry. / 9 Stay foolish.
Why it works: every line follows from the one before (so, but), the cookie shows "hungry", not caring how you look shows "foolish", the turn has a cause (the contrast with the baby), and the last pictures show him getting back on his bicycle, not a repeat. It needs 9 lines because the quote has two parts and the story two times of life; a simpler story needs fewer.
Do not reuse this story.

Before answering, write it, then act as a strict editor who wants to reject it:
1. Put "so" or "but" between every pair of lines. Fix any pair that only works with "and then".
2. Name the cause of the turning point. If there is none, add it.
3. Cross out any picture that shows nothing new.
4. Say which pictures earn each part of the quote. If a part isn't earned, change the story, not the quote.
5. Swap test: would another common quote ("Stay hungry", "Never give up") fit these pictures just as well? Then the story doesn't show this quote's mechanism yet: fix it.
6. Picture test: could someone who sees only the pictures, without captions, say why the ending happens? If not, put the cause in a picture.
Then answer with the fixed version."""


CAPTION = re.compile(r"\s*(?:the\s+)?(?:caption|text|title)\b[^.:]*:\s*(['\"‘“]).*?(['\"’”])\.?|\s*caption\b[^.]*\.", re.I)


def no_caption(picture):
    """Writers like to add "Caption centered underneath: '...'" to a scene. The app writes the caption itself, so it goes."""
    return re.sub(r"\s{2,}", " ", CAPTION.sub("", picture)).strip()


def write_story(quote, idea="", current=None, note="", style=None, ask=ask):
    p = [RULES]
    if style:
        p.append("THE ART STYLE\n" + style.get("name", "") + ": " + style.get("prompt", "").strip()[:1500] +
                 ("\nWhen you describe the pictures:\n" + style["notes"].strip() if style.get("notes", "").strip() else ""))
    p += ["", "THE QUOTE\n" + quote]
    if idea:
        p.append("WHAT THE PAGE OWNER WANTS\n" + idea)
    if current:
        p.append("THE CURRENT VERSION\n" + json.dumps({k: current.get(k) for k in ("title", "characters", "lines")}, ensure_ascii=False))
        p.append("THE PAGE OWNER'S COMMENT ON IT\n" + (note or "It isn't convincing. Try a different idea.") +
                 "\nIf the comment is about one line, keep the others as they are unless they no longer fit. If it is about the whole story, start again from a new idea.")
    s = ask("\n\n".join(p), STORY, search=True)
    s["lines"] = [l for l in s.get("lines", []) if isinstance(l, dict) and str(l.get("text", "")).strip()][:12]          # the rules ask for 4 to 10
    if len(s["lines"]) < 4:
        raise Problem("ChatGPT sent back too few lines. Try again.")
    for l in s["lines"]:                     # an answer from the web page isn't held to the shape, so make it fit
        l["text"], l["picture"] = str(l["text"]).strip(), no_caption(str(l.get("picture", "")))
        for k, allowed in (("motion", film.MOTIONS), ("mood", tune.MOODS), ("sound", tune.SOUNDS)):
            if l.get(k) not in allowed:
                l[k] = allowed[0]
    for k in ("title", "idea", "characters", "credit", "post"):
        s[k] = str(s.get(k) or "")
    s["checks"] = [dict(claim=str(c.get("claim", "")), verdict=c.get("verdict") if c.get("verdict") in ("true", "false", "unsure") else "unsure",
                        note=str(c.get("note", "")), url=str(c.get("url", ""))) for c in s.get("checks") or [] if isinstance(c, dict)]
    s["lines"][-1]["mood"] = "finale"
    return s


# ---------- the editor: a second opinion on the story ----------
CRITERIA = ["causality", "turn", "proof", "escalation", "quote", "natural", "hook"]
REVIEW = _obj(
    score=dict(type="integer"), summary=TEXT,
    criteria=dict(type="array", items=_obj(name=dict(type="string", enum=CRITERIA), ok=dict(type="boolean"), note=TEXT)),
    problems=dict(type="array", items=_obj(line=dict(type="integer"), problem=TEXT, fix=TEXT)))

REVIEW_RULES = """You are a strict story editor for very short cartoon reels (a few pictures, one caption each, ending on a quote).
Someone else wrote the story below. Judge it; do not rewrite it. Be honest: most first drafts score 5 to 7.

Judge each of these, with ok true or false and one short reason that names line numbers:
- causality: every line follows from the one before. Put "so" or "but" between each pair; name the first pair that only works with "and then".
  A "so" or "but" written in the caption proves nothing: the picture must show the cause. Coincidences and accidents (people bump into each other, an object happens to be there) fail.
- turn: the turning point has a cause the viewer can see in a picture. "Next time..." with no reason fails.
- proof: first say in one sentence what the quote claims, as a mechanism (why it is true). Does the story show that exact mechanism, so that the ending happens BECAUSE of it?
  Swap test: if another common quote ("Stay hungry", "Never give up") fits these pictures just as well, it fails. Picture test: someone who sees only the pictures must be able to say why the ending happens.
- escalation: every picture shows something new. Name pictures that repeat an earlier one.
- quote: the quote is the logical conclusion of what was shown, and every part of it is earned. Say which lines earn each part, or which part is not earned.
- natural: people would really act this way; nothing feels forced, nothing needs explaining, the motivation is shown, not just said.
- hook: line 1 makes a viewer stop scrolling, and the situation is one most viewers have lived.

problems: up to 5 concrete problems, the worst first, each with the line number (0 for the whole story) and a specific fix (what to change, not "make it better").
score: 1 to 10, by this scale: 9-10 nothing worth changing; 8 only polish left, ready to draw; 6-7 one or two real gaps in the logic;
4-5 the logic breaks in several places; 1-3 there is no story yet. If proof fails, the score is at most 6: the story is about something else. summary: one sentence, the main thing to fix (or why it works).
Only flag what a viewer would really notice. Do not invent problems to fill the list: an empty list is fine for a good story."""

EARLIER_RULES = """
AN EARLIER REVIEW
An earlier version of this story was reviewed with the same rules and got {score}/10. It found these problems:
{problems}
In "earlier", say for each of those problems whether the story below has solved it (solved true or false, with a short note).
Use the same standard as that review: a criterion that passed before should pass again unless the new version broke it,
and a broken criterion then counts as a new problem. The score goes up when problems are solved without breaking anything."""

REVIEW_AGAIN = _obj(**REVIEW["properties"], earlier=dict(type="array", items=_obj(problem=TEXT, solved=dict(type="boolean"), note=TEXT)))


def review_story(reel, ask, earlier=None):
    """A second opinion, from another model if possible: is the story logical, causal and natural?
    With the review of an earlier version, it also says which of those problems are solved, and keeps the same standard."""
    story = "\n".join(f"{i}. {l['text']}\n   picture: {l['picture']}" for i, l in enumerate(reel["lines"], 1))
    old = [x for x in (earlier or {}).get("problems") or [] if x.get("problem")] if earlier and not earlier.get("error") else []
    rules = REVIEW_RULES + (EARLIER_RULES.format(score=earlier.get("score", "?"), problems="\n".join(
        f"- {'line ' + str(x['line']) if x.get('line') else 'whole story'}: {x['problem']}" for x in old)) if old else "")
    r = ask(rules + "\n\nTHE QUOTE\n" + reel["quote"] + "\n\nCHARACTERS\n" + reel.get("characters", "") + "\n\nTHE STORY\n" + story, REVIEW_AGAIN if old else REVIEW, timeout=600)
    seen = {}
    for c in r.get("criteria") or []:
        if isinstance(c, dict) and c.get("name") in CRITERIA:
            seen[c["name"]] = dict(name=c["name"], ok=bool(c.get("ok")), note=str(c.get("note", "")))
    try:
        score = max(1, min(10, int(r.get("score") or 0)))
    except (TypeError, ValueError):
        score = 0
    n = len(reel["lines"])
    problems = [dict(line=int(x.get("line") or 0) if str(x.get("line") or 0).isdigit() and int(x.get("line") or 0) <= n else 0, problem=str(x.get("problem", "")), fix=str(x.get("fix", "")))
                for x in r.get("problems") or [] if isinstance(x, dict) and x.get("problem")][:5]
    if not seen and not score:
        raise Problem("The editor's answer came back unreadable. Press Review again.")
    out = dict(score=score, summary=str(r.get("summary", "")), criteria=[seen[k] for k in CRITERIA if k in seen], problems=problems, stale=False)
    if old:
        out["earlier"] = [dict(problem=str(x.get("problem", "")), solved=bool(x.get("solved")), note=str(x.get("note", "")))
                          for x in r.get("earlier") or [] if isinstance(x, dict) and x.get("problem")]
        out["earlier_score"] = earlier.get("score")
    return out


def review_note(review):
    """The editor's findings, as the comment for a rewrite."""
    out = ["A strict story editor gave it " + str(review.get("score", "?")) + "/10: " + review.get("summary", "")]
    out += [f"- {c['name']}: {c['note']}" for c in review.get("criteria", []) if not c["ok"]]
    out += [f"- line {x['line']}: {x['problem']} Fix: {x['fix']}" if x["line"] else f"- whole story: {x['problem']} Fix: {x['fix']}" for x in review.get("problems", [])]
    return "\n".join(out) + """
HOW TO FIX
- Change only what these problems need. Copy every other line's text and picture word for word.
- After the change, read the whole story again for continuity: every object, place, person and action in a changed line
  must agree with every other line (nothing used after it was thrown away, nobody holding what someone else holds).
  Adjust the other lines only where continuity needs it.
- Do not add new ideas, characters or jokes that no problem asked for. The number of lines may change only if a problem needs it."""


def reword(picture, characters, ask=ask):
    out = ask("An image tool refused this cartoon description, probably because it resembles an existing character or could be misread. "
              "Write a clearly different, original and harmless scene that makes the same point, in two or three sentences. Same characters. "
              "If the scene itself is the problem, change what happens. Do not run commands.\n\nCHARACTERS\n" + characters + "\n\nSCENE\n" + picture,
              _obj(picture=TEXT), timeout=300)
    return out["picture"].strip()


# ---------- the drawing instructions ----------
TOLD = {"style": "shows the art style. Copy only the style (line, colour, shading, texture, proportions), not its people or scene",
        "first": "shows the characters. Keep their faces, hair and clothes the same",
        "previous": "is the picture just before this one. Keep the characters the same"}


def picture_prompt(reel, i, style, refs):
    """style: the art style (a dict from styles.py). refs: what each attached picture is, in order: 'style', 'first', 'previous'."""
    last = i == len(reel["lines"]) - 1
    colour_last = reel.get("colour_last", style.get("colour_last", False))
    out = ["Draw one single-panel picture.", "STYLE\n" + style.get("prompt", "").strip()]
    if refs:
        out.append("ATTACHED PICTURES\n" + "\n".join(f"Picture {k} {TOLD[r]}." for k, r in enumerate(refs, 1)))
    out.append("CHARACTERS\n" + reel.get("characters", ""))
    out.append("SCENE\n" + reel["lines"][i]["picture"].strip())
    if colour_last:
        out.append("COLOUR\n" + ("Colour for the first time: only a few loose watercolour splashes, as named in the scene. Everything else stays black ink on cream paper."
                                 if last else "Black, grey and cream only."))
    out.append("PAGE\nVertical 9:16. The drawing sits in the lower half, with a margin on both sides. The top 45% of the page is empty background"
               + (", except the sun in the top right" if last and colour_last else "") + ". No words, letters, caption, frame or signature anywhere.")
    return "\n\n".join(out)


# ---------- reading an art style from sample pictures ----------
ANALYZE = """You are an art director. The attached pictures are samples of one art style.
Describe that style so an image model can draw NEW pictures in exactly this style, with other people and other scenes.
Answer only with one JSON object with these keys:
"name": 2 to 4 words naming the style.
"prompt": the style description, 6 to 10 short lines: first one sentence that sums it up, then lines that start with LINE:, COLOUR:, SHADING:, FACES AND BODIES:, BACKGROUND:, TEXTURE:, and a last line saying what it must not look like. Describe only the style (medium, line, palette, shading, proportions, texture, amount of detail), never the subjects or scenes of the samples.
"notes": one to three short sentences for a writer who describes each scene to be drawn in this style, for example which colours to name or how much background to mention.
"colour_last": true only if the samples are black and white or one colour, so that a last picture in colour would be a nice surprise; otherwise false."""


def read_style(text):
    try:
        d = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        raise Problem("Gemini's description of the style came back unreadable. Try again.")
    if not str(d.get("prompt", "")).strip():
        raise Problem("Gemini didn't describe the style. Try again, or try other samples.")
    p = d["prompt"]
    if isinstance(p, list):
        p = "\n".join(map(str, p))
    return dict(name=str(d.get("name", "")).strip()[:60], prompt=str(p).strip(), notes=str(d.get("notes", "")).strip(), colour_last=bool(d.get("colour_last", False)))


def gemini_text_model(key):
    names = [n for n in _models(key) if re.fullmatch(r"gemini-(flash|pro)-latest|gemini-\d+(\.\d+)?-(flash|pro)(-preview)?", n)]
    if "gemini-flash-latest" in names:
        return "gemini-flash-latest"
    version = lambda n: [float(x) for x in re.findall(r"\d+(?:\.\d+)?", n)[:1]] or [0]
    names.sort(key=lambda n: (version(n), "flash" in n, "preview" not in n), reverse=True)
    if not names:
        raise Problem("This Gemini key can't read pictures. Leave the key empty to use Gemini on the web instead.")
    return names[0]


def analyze_style_api(paths, key):
    parts = [{"text": ANALYZE}] + [{"inline_data": {"mime_type": "image/png", "data": base64.b64encode(Path(p).read_bytes()).decode()}} for p in paths]
    r = _gemini(f"/v1beta/models/{gemini_text_model(key)}:generateContent", key, {"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=180)
    text = "".join(part.get("text", "") for c in r.get("candidates", []) for part in (c.get("content") or {}).get("parts", []) if not part.get("thought"))
    return read_style(text)


# ---------- Gemini ----------
PREFER = ["gemini-3.1-flash-image", "gemini-nano-banana-2.1", "gemini-nano-banana-3", "gemini-3-pro-image", "gemini-3.1-flash-lite-image", "gemini-2.5-flash-image"]


def _gemini(path, key, body=None, timeout=240):
    if not key:
        raise Problem("Add your Gemini key in Settings first.")
    req = urllib.request.Request(GEMINI + path, method="POST" if body else "GET", data=json.dumps(body).encode() if body else None,
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            why = json.load(e)["error"]["message"]
        except Exception:
            why = f"error {e.code}"
        if e.code in (401, 403) or "api key" in why.lower():
            raise Problem("Google didn't accept the Gemini key. Check it in Settings. " + why[:160])
        if e.code == 429:
            raise Problem("Google says you've hit a limit. Picture models need billing turned on for the key. " + why[:200])
        err = Problem(f"Gemini answered: {why[:240]}")
        err.code = e.code
        raise err
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise Problem(f"Couldn't reach Google: {getattr(e, 'reason', e)}")


def _models(key):
    found, page = [], ""
    for _ in range(10):
        r = _gemini("/v1beta/models?pageSize=200" + (f"&pageToken={page}" if page else ""), key, timeout=30)
        found += [m["name"].split("/")[-1] for m in r.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
        page = r.get("nextPageToken")
        if not page:
            break
    return list(dict.fromkeys(found))


def gemini_models(key):
    """Picture models this key can use, best guess first. Google renames them often, so nothing is fixed here."""
    names = [n for n in _models(key) if re.search(r"image|banana", n)]
    return sorted(names, key=lambda n: (PREFER.index(n) if n in PREFER else len(PREFER), "preview" in n, n))


def draw_gemini(prompt, refs, key, model, size="1K"):
    if not model:
        got = gemini_models(key)
        if not got:
            raise Problem("This Gemini key has no picture model. Turn on billing for it in Google AI Studio.")
        model = got[0]
    parts = [{"text": prompt}] + [{"inline_data": {"mime_type": "image/png", "data": base64.b64encode(Path(p).read_bytes()).decode()}} for p in refs]
    # Google documents two spellings of the same settings; if one is refused, the next is tried.
    shapes = [{"imageConfig": {"aspectRatio": "9:16", "imageSize": size}}, {"responseFormat": {"image": {"aspectRatio": "9:16", "imageSize": size}}}, {"imageConfig": {"aspectRatio": "9:16"}}]
    for k, shape in enumerate(shapes):
        try:
            r = _gemini(f"/v1beta/models/{model}:generateContent", key, {"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], **shape}})
            break
        except Problem as e:
            if getattr(e, "code", 0) != 400 or k == len(shapes) - 1:
                raise
    said = ""
    for c in r.get("candidates", []):
        for part in (c.get("content") or {}).get("parts", []):
            data = part.get("inlineData") or part.get("inline_data")
            if data and not part.get("thought"):
                return base64.b64decode(data["data"])
            said += part.get("text", "")
    why = (r.get("promptFeedback") or {}).get("blockReason") or next((c.get("finishReason") for c in r.get("candidates", []) if c.get("finishReason") not in (None, "STOP")), "")
    raise Problem("Gemini wouldn't draw this one" + (f" ({why.lower().replace('_', ' ')})" if why else "") + "." + (f" It said: {said.strip()[:180]}" if said.strip() else ""), blocked=True)


# ---------- drawing with Codex ----------
def _codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


CLEAN = ("Use image generation to edit the attached picture. Remove only the small four-pointed sparkle mark in the bottom-right corner and fill that spot with the plain "
         "background around it. Change nothing else: the same drawing, lines, colours, characters, size and framing.")


def clean_marker(path):
    """Gemini web puts a small sparkle in the corner of its pictures. Codex makes a copy without it."""
    return draw_codex(CLEAN, [path])


def draw_codex(prompt, refs):
    root = _codex_home() / "generated_images"
    seen = set(root.rglob("*.*")) if root.exists() else set()
    head = ("Use your built-in image generation tool to make exactly one image, then stop. Don't run commands, write files or ask questions. "
            "Portrait, as close to 9:16 as the tool allows.\n\n")
    with tempfile.TemporaryDirectory(prefix="reel-") as d:
        args = []
        for k, p in enumerate(refs, 1):                      # short copies, so odd folder names don't matter
            shutil.copy(p, Path(d) / f"picture-{k}.png")
            args += ["--image", str(Path(d) / f"picture-{k}.png")]
        thread = _codex(head + prompt, d, args + ["--enable", "image_generation"], [("--ignore-user-config",)], 420)
    kinds = (".png", ".jpg", ".jpeg", ".webp")
    mine = [p for p in (root / thread).rglob("*") if p.suffix.lower() in kinds] if thread and (root / thread).exists() else []
    new = mine or [p for p in (root.rglob("*") if root.exists() else []) if p not in seen and p.suffix.lower() in kinds]
    if new:
        return max(new, key=lambda p: p.stat().st_mtime).read_bytes()
    for log in (_codex_home() / "sessions").rglob(f"*{thread}*.jsonl") if thread else []:       # some versions keep the picture inside the log
        hits = re.findall(r'"(iVBORw0KGgo[A-Za-z0-9+/=]+)"', log.read_text(encoding="utf-8", errors="ignore"))
        if hits:
            return base64.b64decode(hits[-1])
    raise Problem("Codex finished without making a picture. Your plan may not include it, or it refused the description.", blocked=True)


# ---------- the video, by Claude Code and a skill ----------
VIDEO_PROMPT = """Use your Remotion skills (start with the remotion-best-practices skill) to make a vertical 1080x1920, 30 fps MP4 reel from the files in this folder.
- brief.json lists the scenes in order. For each: frame (the picture with its caption and the page name already drawn on it, ready to use), picture (the same picture without text), caption, start and seconds, and a movement word (still, breathe, wobble, hop, shake, laugh). A scene with a clip uses that MP4 instead of a picture.
- Show each frame full-screen for exactly its seconds, so the video matches the music. Give it a small movement that fits its word. Use quick, simple cuts or short cross-fades.
- Use music.wav as the whole soundtrack. It is already timed to the scenes.
- Build the project inside the subfolder project/ of this folder. Install what it needs there.
- Save the finished video as ../reel.mp4 (the reel's folder), replacing an old one.
Work without asking questions. When you're done, answer with one line saying where the video is."""


def claude_bin():
    return os.environ.get("REEL_CLAUDE") or shutil.which("claude")


def claude_status():
    exe = claude_bin()
    if not exe:
        return dict(ok=False, text="Claude Code isn't installed. Run: npm install -g @anthropic-ai/claude-code")
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return dict(ok=False, text="Claude Code didn't start. Open a terminal and check that `claude` runs.")
    return dict(ok=not r.returncode, text=(r.stdout.strip() or r.stderr.strip() or "Ready")[:80])


def claude_exe():
    """The real program behind the npm `claude.cmd`, so arguments (like a JSON schema) pass through Windows unchanged."""
    exe = claude_bin()
    if exe and exe.lower().endswith((".cmd", ".bat")):
        real = Path(exe).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if real.exists():
            return str(real)
    return exe


# A plain question needs none of Claude Code's tools, connectors, skills or settings: loading them costs
# hundreds of thousands of tokens per call (about $3), without them a review costs a few cents.
LEAN = ["--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--disable-slash-commands"]


def ask_claude(prompt, schema, model="opus", timeout=600):
    """Ask Claude (through the Claude Code sign-in on this computer) for an answer in a fixed shape."""
    exe = claude_exe()
    if not exe:
        raise Problem("Claude Code isn't installed. Run `npm install -g @anthropic-ai/claude-code`, then `claude` once to sign in.")
    cmd = [exe, "-p", "--output-format", "json", "--json-schema", json.dumps(schema), "--model", model or "opus",
           "--system-prompt", "You answer only in the requested JSON shape. Do not use tools.", *LEAN]
    with tempfile.TemporaryDirectory(prefix="reel-") as d:          # an empty folder: nothing to read, nothing to change
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=d)
        except subprocess.TimeoutExpired:
            raise Problem(f"Claude took longer than {timeout // 60} minutes. Try again.")
    try:
        out = json.loads(r.stdout)
    except ValueError:
        why = (r.stderr.strip() or r.stdout.strip() or f"exit code {r.returncode}")[-300:]
        raise Problem(("Claude Code isn't signed in. Open a terminal, run `claude` and sign in." if re.search(r"log ?in|auth|credential", why, re.I) else "Claude stopped: " + why))
    if out.get("is_error"):
        why = str(out.get("result") or out.get("subtype") or "")
        raise Problem(("Claude Code isn't signed in. Open a terminal, run `claude` and sign in. " if re.search(r"log ?in|auth", why, re.I) else "Claude couldn't answer: ") + why[:300])
    got = out.get("structured_output")
    if isinstance(got, dict):
        return got
    text = str(out.get("result") or "")
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        raise Problem("Claude's answer came back unreadable. Try again.")


def make_video_claude(workdir, prompt, extra_dirs=(), say=lambda t: None, timeout=3600):
    """Run Claude Code without a window in `workdir`, with the prompt on stdin. `say` gets what it is doing."""
    exe = claude_bin()
    if not exe:
        raise Problem("Claude Code isn't installed. Run `npm install -g @anthropic-ai/claude-code`, then `claude` once to sign in.")
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
           *[x for d in extra_dirs for x in ("--add-dir", str(d))],
           "--allowedTools", "Bash", "Read", "Write", "Edit", "Glob", "Grep", "Skill", "TodoWrite"]
    p = subprocess.Popen(cmd, cwd=workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    err, late = [], []
    threading.Thread(target=lambda: err.extend(p.stderr), daemon=True).start()
    timer = threading.Timer(timeout, lambda: (late.append(1), p.kill()))
    timer.start()
    result = None
    try:
        p.stdin.write(prompt)
        p.stdin.close()
        for line in p.stdout:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            if e.get("type") == "assistant":
                for c in (e.get("message") or {}).get("content", []):
                    if c.get("type") == "tool_use":
                        i = c.get("input") or {}
                        say(c.get("name", "") + ": " + str(i.get("description") or i.get("command") or i.get("skill") or i.get("file_path") or "")[:140])
                    elif c.get("type") == "text" and c.get("text", "").strip():
                        say(c["text"].strip().splitlines()[0][:160])
            elif e.get("type") == "result":
                result = e
        p.wait()
    finally:
        timer.cancel()
    if late:
        raise Problem(f"Claude took longer than {timeout // 60} minutes and was stopped.")
    if result is None and p.returncode:
        raise Problem("Claude Code stopped: " + ("".join(err[-5:]).strip()[-300:] or f"exit code {p.returncode}"))
    if result and result.get("is_error"):
        why = str(result.get("result") or result.get("subtype") or "")
        if "login" in why.lower() or "auth" in why.lower():
            raise Problem("Claude Code isn't signed in. Open a terminal, run `claude` and sign in.")
        raise Problem("Claude couldn't finish the video: " + why[:300])
    return (result or {}).get("result", "")
