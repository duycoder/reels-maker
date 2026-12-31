"""ChatGPT (through the Codex login on this computer) writes. Gemini or Codex draws."""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import desklog
import film
import puppet
import score
import tune

GEMINI = os.environ.get("REEL_GEMINI_URL", "https://generativelanguage.googleapis.com").rstrip("/")


class Problem(Exception):
    """Something the person can fix. `blocked` means the picture maker refused the description."""

    def __init__(self, text, blocked=False):
        super().__init__(text)
        self.blocked = blocked


class ChatGone(Problem):
    """The earlier chat on the web can't be opened any more."""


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
    optional, began = list(optional), time.time()
    desklog.say(f"Codex: started, prompt of {len(prompt)} characters")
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
    desklog.say(f"Codex: finished in {time.time() - began:.0f} s")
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
- As many pictures as the story needs: no fixed number. A simple story may need 4, a story with two times of life may need 14. Never add a picture just to fill time: if two lines show the same thing, merge them. Never cut a picture the story needs to fit a number.

THE STORY
- Surprise first. The first idea that comes to mind is the quote's literal picture (a gym or a hill for "struggle builds strength", a mirror for "be yourself"). Throw it away: every viewer has seen it and knows the ending from line 1. Find an everyday situation where the quote turns out to be true in a way people don't expect, with something they don't see coming, that still makes them think "that's me".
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
- The same characters return. Describe them once in `characters`: only face, hair, body and clothes, never the art style. Only the characters the story needs: no pets or sidekicks added for decoration.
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
7. Surprise test: could a viewer guess the ending from line 1? Is it the quote's literal picture? Then find a less obvious situation.
Then answer with the fixed version."""


CAPTION = re.compile(r"\s*(?:the\s+)?(?:caption|text|title)\b[^.:]*:\s*(['\"‘“]).*?(['\"’”])\.?|\s*caption\b[^.]*\.", re.I)


def no_caption(picture):
    """Writers like to add "Caption centered underneath: '...'" to a scene. The app writes the caption itself, so it goes."""
    return re.sub(r"\s{2,}", " ", CAPTION.sub("", picture)).strip()


IDEA_RULES = """THE PAGE OWNER'S OWN IDEA
%s
(End of the idea.)
This is what the page owner wants to see. Where a rule here says something else, the idea wins: the rules about surprise, a less obvious situation and throwing away the first idea are for when there is no story yet.
- If the idea tells a story (someone, something that happens, an ending), that is the story. Keep its people, how they know each other, its key events in their order, and its ending, also when the ending is sad. Don't move it to another place, other people or another problem, and don't give it a happier ending. Your work is to tell it in pictures: choose the moments that matter, join or cut the rest, make every cause visible, shorten the words to fit the captions. Use its own best sentences where they fit.
- If the idea is only a subject, a person or a wish ("make it about people who are always late"), find the story yourself, and every part of it must be about that."""


def owners_idea(idea):
    """What the page owner typed as their own idea, with how much it counts: a part for the question, or nothing."""
    return [IDEA_RULES % idea.strip()] if (idea or "").strip() else []


def style_words(style):
    return (style.get("name", "") + ": " + style.get("prompt", "").strip()[:1500] +
            ("\nWhen you describe the pictures:\n" + style["notes"].strip() if style.get("notes", "").strip() else ""))


def as_it_is(current):
    """The story in the app now, for the writer."""
    return json.dumps(dict({k: current.get(k) for k in ("title", "characters", "lines", "credit", "post", "checks")}, idea=current.get("summary", "")), ensure_ascii=False)


def one_line(idea):
    return ("If the comment is about one line, keep the others as they are unless they no longer fit. If it is about the whole story, start again " +
            ("from the page owner's own idea and tell it better." if (idea or "").strip() else "from a new idea."))


def again(idea, other):
    """What to do when the page owner only says that it isn't good: another idea, but never away from their own."""
    return "Tell the page owner's own idea in a clearly different way." if (idea or "").strip() else other


def go_on(quote, idea, current, note):
    """The next message in the chat that wrote the story: ChatGPT still has the rules, the art style, its reasons and every earlier comment."""
    return "\n\n".join([
        "Let's go on with this story. Everything above still counts: the rules, the art style, your reasons and my earlier comments.",
        "THE QUOTE\n" + quote, *owners_idea(idea),
        "THE STORY AS IT IS NOW\nI may have edited it, or gone back to an earlier version, since your last answer. Work from exactly this version, also where it differs from what you wrote.\n" + as_it_is(current),
        "MY COMMENT ON IT\n" + (note or "It isn't convincing. " + again(idea, "Try an idea you haven't used in this chat yet.")) + "\n" + one_line(idea),
        "BEFORE YOU ANSWER\n- Look back at the earlier comments: don't bring back a problem that was already solved, or an idea that was already turned down.\n"
        "- Do your strict editor check again on the new version.\n- Keep the facts you already checked. Search the web only for new ones.\n- Answer with the whole story, not only the changed lines."])


def write_story(quote, idea="", current=None, note="", style=None, ask=ask, chat=None):
    """chat: a dict shared with `ask`. With a "url", ChatGPT goes on in that chat. "comments" are the earlier comments, for when it can't."""
    s = None
    if chat and chat.get("url") and current:
        try:
            s = ask(go_on(quote, idea, current, note), STORY)
        except ChatGone:
            desklog.say("The earlier chat is gone, so ChatGPT starts a new one with the story and the earlier comments")
            chat["url"] = ""
    return fit_story(s or ask(whole_question(quote, idea, current, note, style, (chat or {}).get("comments")), STORY, search=True))


# ---------- directions first: a few short ideas to pick from, then the whole story ----------
DIRECTIONS = _obj(claim=TEXT, directions=dict(type="array", items=_obj(title=TEXT, premise=TEXT, twist=TEXT, vi_title=TEXT, vi_premise=TEXT, vi_twist=TEXT)))
DIRECTION_RULES = """DIRECTIONS FIRST
Don't write the story yet. First propose 4 directions for it, so the page owner can pick one.
- claim: the quote's claim in one sentence, as a mechanism.
%s
- Each must still work by THE STORY rules: a want, an attempt that causes its own complication, a turn with a visible cause, and an ending that proves this quote and no other.
- title: a few words. premise: the whole story in two or three plain sentences, from the start to the ending. twist: in one sentence, what the viewer won't see coming, or why they will think "that's me".
- vi_title, vi_premise, vi_twist: the same in natural, everyday Vietnamese, for a page owner who reads Vietnamese.
- No captions, pictures or fact checks yet."""
FREE = """- Throw away the first idea that comes to mind: it is the quote's literal picture, and every viewer has seen it.
- The 4 directions are 4 different everyday situations (different people, places and kinds of problem), not 4 versions of one idea."""
FROM_IDEA = """- The page owner has an idea of their own (above). All 4 directions come from it.
- If it tells a story, all 4 directions are THAT story: the same people, the same key events, the same ending. Direction 1 tells it as the page owner wrote it, only shorter and clearer. Directions 2, 3 and 4 differ only in the telling: whose eyes we see it through, the moment it starts, the object or habit that returns in every picture, or how the viewer finds out the hurtful or funny part. Say in the twist what is different about the telling.
- If it is only a subject or a wish, the 4 directions are 4 different situations, all about it."""


def directions_question(quote, idea, style, avoid):
    p = [RULES]
    if style:
        p.append("THE ART STYLE\n" + style_words(style))
    p += ["", "THE QUOTE\n" + quote]
    p += owners_idea(idea)
    if avoid:
        p.append("ALREADY TURNED DOWN\nThe page owner didn't want these. Every new direction must be clearly different from them" +
                 (" in how it is told, but still the page owner's own idea" if owners_idea(idea) else "") + ":\n" + "\n".join("- " + a for a in avoid))
    return "\n\n".join(p + [DIRECTION_RULES % (FROM_IDEA if owners_idea(idea) else FREE)])


def propose_directions(quote, idea, style, avoid, ask):
    """A few short directions for the story, in English and Vietnamese, to choose from before anything is written in full."""
    r = ask(directions_question(quote, idea, style, avoid), DIRECTIONS, timeout=600)
    keys = ("title", "premise", "twist", "vi_title", "vi_premise", "vi_twist")
    items = [{k: str(d.get(k) or "").strip() for k in keys} for d in r.get("directions") or [] if isinstance(d, dict) and str(d.get("premise") or "").strip()][:6]
    if len(items) < 2:
        raise Problem("ChatGPT sent back too few directions. Try again.")
    return dict(claim=str(r.get("claim") or ""), items=items)


def direction_text(d):
    return d["title"] + ": " + d["premise"] + ("\nWhat makes it work: " + d["twist"] if d.get("twist") else "")


def write_direction(quote, idea, d, note, style, ask, chat=None):
    """The whole story from the chosen direction: in the chat that proposed it, or in a new one if that is gone."""
    if chat and chat.get("url"):
        try:
            return fit_story(ask("\n\n".join([
                "Write the whole story now, from the direction below. Everything above still counts: the rules and the art style.",
                *owners_idea(idea), "THE DIRECTION\n" + direction_text(d), *(["THE PAGE OWNER'S NOTE\n" + note] if note else []),
                "Keep what makes this direction surprising. Do the strict editor check from the rules, check the facts, then answer with the whole story."]), STORY, search=True))
        except ChatGone:
            desklog.say("The chat with the directions is gone, so ChatGPT starts a new one")
            chat["url"] = ""
    return fit_story(ask("\n\n".join([whole_question(quote, idea, None, "", style, None), "WRITE THE STORY FROM THIS DIRECTION\n" + direction_text(d),
                                      *(["THE PAGE OWNER'S NOTE\n" + note] if note else [])]), STORY, search=True))


def whole_question(quote, idea, current, note, style, comments):
    p = [RULES]
    if style:
        p.append("THE ART STYLE\n" + style_words(style))
    p += ["", "THE QUOTE\n" + quote]
    p += owners_idea(idea)
    if current:
        if comments:
            p.append("EARLIER COMMENTS, OLDEST FIRST\nThese were about earlier versions. Don't bring back what they complained about.\n" + "\n\n".join(f"{n}. {c}" for n, c in enumerate(comments, 1)))
        p.append("THE CURRENT VERSION\n" + as_it_is(current))
        p.append("THE PAGE OWNER'S COMMENT ON IT\n" + (note or "It isn't convincing. " + again(idea, "Try a different idea.")) +
                 "\n" + one_line(idea))
    return "\n\n".join(p)


def fit_story(s):
    """An answer from the web page isn't held to the shape, so make it fit."""
    s["lines"] = [l for l in s.get("lines", []) if isinstance(l, dict) and str(l.get("text", "")).strip()]          # as many as the story needs
    if len(s["lines"]) < 3:
        raise Problem("ChatGPT sent back too few lines. Try again.")
    for l in s["lines"]:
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
CRITERIA = ["causality", "turn", "proof", "escalation", "quote", "natural", "hook", "surprise"]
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
- surprise: the story is not the quote's literal picture (a gym or a hill for "struggle builds strength"), and a viewer could not guess the ending from line 1. Something in it is unexpected, funny or newly seen.

problems: up to 5 concrete problems, the worst first, each with the line number (0 for the whole story) and a specific fix (what to change, not "make it better").
score: 1 to 10, by this scale: 9-10 nothing worth changing; 8 only polish left, ready to draw; 6-7 one or two real gaps in the logic;
4-5 the logic breaks in several places; 1-3 there is no story yet. If proof fails, the score is at most 6: the story is about something else. If surprise fails, the score is at most 7: it is correct but nobody would share it. summary: one sentence, the main thing to fix (or why it works).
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
    if (reel.get("idea") or "").strip():
        rules += ("\n\nTHE PAGE OWNER'S OWN IDEA\n" + reel["idea"].strip() + "\n(End of the idea.)\nThe page owner chose this. If it tells a story, its people, key events and ending are given, also a sad or known ending: "
                  "judge how well the reel tells it, and don't mark it down or propose a fix for those choices. If the reel leaves the idea, that is the worst problem: name it first.")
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
- Do not add new ideas, characters or jokes that no problem asked for. The number of lines may change only if a problem needs it.
- Keep what makes the story surprising and funny. Don't fix the logic by adding pictures that only explain."""


VI = _obj(title=TEXT, quote=TEXT, characters=TEXT, meaning=TEXT, lines=dict(type="array", items=_obj(text=TEXT, picture=TEXT)))
VI_RULES = """Translate this short cartoon reel into Vietnamese for a Vietnamese reader who wants to understand the English story.
- Natural, everyday Vietnamese, not word for word. Keep each caption short and keep its joke or its tone.
- One translated line for every line, in the same order: the caption as text, the picture description as picture.
- quote: the quote in Vietnamese, as a Vietnamese reader would say it.
- meaning: in three or four plain sentences, how the story works: what the person wants, what goes wrong and why, what makes them change, and how that proves the quote.
- Do not add or drop anything else."""


def story_key(reel):
    """What a translation was made from: when this changes, the translation is out of date."""
    parts = [reel.get("quote", ""), reel.get("title", ""), reel.get("characters", "")] + [l["text"] + "\n" + l["picture"] for l in reel["lines"]]
    return hashlib.sha1("\n\n".join(parts).encode("utf-8")).hexdigest()[:16]


def translate_story(reel, ask):
    """The story in Vietnamese, so that it can be read and checked."""
    story = "\n".join(f"{i}. {l['text']}\n   picture: {l['picture']}" for i, l in enumerate(reel["lines"], 1))
    r = ask(VI_RULES + "\n\nTITLE\n" + reel.get("title", "") + "\n\nTHE QUOTE\n" + reel["quote"] + "\n\nCHARACTERS\n" + reel.get("characters", "") + "\n\nTHE STORY\n" + story, VI, timeout=300)
    lines = [dict(text=str(x.get("text", "")), picture=str(x.get("picture", ""))) for x in r.get("lines") or [] if isinstance(x, dict)]
    if len(lines) != len(reel["lines"]):
        raise Problem(f"The translation came back with {len(lines)} lines instead of {len(reel['lines'])}. Try again.")
    return dict(of=story_key(reel), lines=lines, **{k: str(r.get(k, "")) for k in ("title", "quote", "characters", "meaning")})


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
    desklog.say(f"Gemini key: {'POST' if body else 'GET'} {path.split('?')[0]}")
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


# ---------- what happens in a clip ----------
# ---------- the music, by Claude ----------
SCORE = _obj(about=TEXT, ticks=dict(type="number"), cartoon=dict(type="boolean"), scenes=dict(type="array", items=_obj(
    scene=dict(type="integer"), why=TEXT, level=dict(type="number"),
    chords=dict(type="array", items=_obj(name=TEXT, beats=dict(type="number"))),
    piano=dict(type="string", enum=score.PIANO), strings=dict(type="string", enum=score.STRINGS), lead=dict(type="string", enum=score.LEADS),
    tune=dict(type="array", items=_obj(at=dict(type="number"), note=TEXT, beats=dict(type="number"))), stop=dict(type="number"))))
SCORE_RULES = """You are a film composer. Write the music for a short vertical cartoon reel without a voice: the viewer reads one caption per scene, and the music carries the feeling. It is played on recordings of an upright piano, a cello section, a violin section and a solo violin, in a warm hall.

COMPOSE FOR THE STORY
- First find the emotional line of the whole story: where it is innocent, where hope rises, the moment that hurts most, what is left afterwards. The music is one piece that goes there and comes back, not a new loop for each scene. The word in "mood" is only a hint; the captions and pictures decide.
- One theme: a short tune of 3 to 6 notes that a person could hum. Let it appear early and simply, come back changed (lower, slower, broken off, with other chords under it), and return at the end with a new meaning.
- Grow and hold back. Start small (a piano alone). Add one thing at a time. Only one scene is the peak. Just after the peak, or on the hardest word, take nearly everything away: one held note, or silence. Two scenes in a row must never sound the same.
- The end fits the story. After a sad ending the quote gets a quiet, honest close with a little warmth, never a cheerful "ta-da". A funny story may end brightly.
- Funny stories: keep it light ("bouncy", short tune notes, few strings).

HARMONY AND TUNE
- One key for the whole piece (change it only for a reason). Chords every 2 to 4 beats, usually 4. Use rich, soft chords (Dm9, Bbmaj7, Fadd9, Gm7, Csus4 to C, A7sus4 to A7), slash chords for a bass line that walks down (Dm, Dm/C, Bbmaj7, F/A). Avoid four plain chords going round.
- The chords of a scene add up to exactly its number of beats.
- Tune notes on strong beats belong to the chord, or lean on it and resolve by step. Mostly steps and small leaps, one larger leap at the peak. Leave rests: 2 to 6 notes per scene, long ones (1 to 4 beats) in sad music. A note may ring over into the next scene. The tune sits in A4 to A5 for piano, D4 to E5 for violin, D3 to D4 for cello.
- Tempo is fixed. At this tempo a sad piece needs long notes and slow chords; "flowing" plays two notes per beat and gives movement.

WHAT YOU WRITE, FOR EVERY SCENE
- level: 0.1 nearly nothing, 0.3 soft, 0.5 normal, 0.75 strong, 1 the one peak. It glides from scene to scene.
- chords: name and beats. Names: C, Dm, G7, Am7, Fmaj7, Dm9, Bbmaj9, Cadd9, Dmadd9, Gsus4, A7sus4, C6, Bdim, F/A.
- piano: what the hands do under the tune. none, single (one low note per chord), held (a soft chord), flowing (broken chords), pulse (the chord on every beat, like a heartbeat), bouncy (bass and short chords, comic).
- strings: none, soft, full (only near the peak).
- lead: who plays the tune: none, piano, violin (tender, longing), cello (dark, warm).
- tune: at (beat within the scene, 0 is its start), note (like A4 or Bb4), beats (how long). Empty if lead is none.
- stop: the beat in this scene where everything stops and only the echo remains, 0 for none. At most twice in the piece, where silence hurts or is funny.
- why: a few words.

FOR THE WHOLE PIECE
- ticks: how loud the small tick is that sounds as each word of a caption appears. 0 none, 1 full. In a sad or tender story 0; in a funny one 0.6 to 1.
- cartoon: true if comic sounds may be heard (boing, plink, a clarinet laugh, a slide whistle). false in a sad or serious story, and whenever the page owner doesn't want silly sounds, horns, trumpets or whistles.
- about: two or three plain sentences in Vietnamese for the page owner, who isn't a musician: how the music moves through the story, naming the scenes where something changes. No note or chord names.

Before you answer, sing the tune through in your head from the first scene to the last. Fix any scene whose chords don't add up, any two scenes that sound alike, and any note that clashes."""


def write_score(reel, beats, b, ask, wish="", now=None):
    """Claude's music for the whole reel, checked against the scenes; one more try if it can't be played. now: the score there is, for a change."""
    scenes = "\n".join(f"Scene {i}: {n} beats ({n * b:.1f} s). mood: {l.get('mood', '')}. Caption: {l['text']}\n   Picture: {l.get('picture', '')}" for i, (l, n) in enumerate(zip(reel["lines"], beats), 1))
    p = [SCORE_RULES, f"THE REEL\nTitle: {reel.get('title', '')}\nOne beat is {b:.2f} s ({60 / b:.0f} beats a minute).\n{scenes}"]
    if (reel.get("idea") or "").strip():
        p.append("THE STORY BEHIND IT, BY THE PAGE OWNER\n" + reel["idea"].strip()[:3000])
    if now and now.get("scenes"):
        p.append("THE MUSIC THERE IS NOW\n" + json.dumps({k: now.get(k) for k in ("ticks", "cartoon", "scenes")}, ensure_ascii=False))
        p.append("WHAT TO DO WITH IT\n" + ("Change it to what the page owner wants (below). Keep what the wish doesn't touch." if wish else "The page owner wants something else. Write a clearly different piece: another theme, other chords, another way through the story."))
    if wish:
        p.append("WHAT THE PAGE OWNER WANTS TO HEAR\nThis comes before the rules above.\n" + wish)
    for again in (False, True):
        plan = ask("\n\n".join(p), SCORE)
        try:
            score.read(plan, beats)
            return dict(plan, beats=beats)
        except score.ScoreError as e:
            if again:
                raise Problem(f"Claude's music can't be played: {e}. Try again.")
            desklog.say(f"The music has a mistake, asking again: {e}")
            p.append(f"YOUR LAST ANSWER COULDN'T BE PLAYED: {e}. Write the whole piece again without that mistake.")


def action(reel, i, seconds, ask):
    """Two or three sentences for the video model: what moves in picture i."""
    lines = "\n".join(f"{k}. \"{l['text']}\" Picture: {l['picture']}" for k, l in enumerate(reel["lines"], 1))
    return ask(f"""A short cartoon reel tells this story, one picture per line:
{lines}
Characters: {reel.get('characters', '')}

A video model will bring picture {i + 1} to life as a clip of about {seconds:.0f} seconds that starts exactly on that picture. Write what happens in the clip, in short plain sentences of present tense, at most {60 if seconds < 5.2 else 80} words.
- {"One clear action that acts out" if seconds < 5.2 else "One clear action in two steps, first the cause and then the result, that acts out"} line {i + 1} and continues from the pose in the picture, plus the reaction of the other character. It must be readable without the caption.
- People need time to understand it. In the first {2 if seconds > 5.2 else 1.5} seconds they are reading the caption: only something small moves, like eyes, a breath or a tail. Then the action, slowly enough to follow, one thing at a time: first one character, then the other, never both at once. In the last second everybody holds the pose. Write it in that order with "At first", "then" and "at the end".
- The faces act: eyes, brows, mouth.
- Only what is in the picture. Nobody leaves, stands up or comes in, nothing turns into something else.
- The end of the clip must still fit the next line's picture. Don't make things grow or change that are the same size or colour there.
- The video model loses small things: they fly away, change or appear twice. So a small thing in a hand stays in that hand for the whole clip, nothing small breaks off, drops or opens, and small plants keep still. What has happened to it is in the picture already; the faces and bodies tell it.
- The video model can't do "almost", "tries to" or "stops short": it does the whole thing. If a character leaves something alone, the hands stay where they are and never go near it; show it with the face, the shoulders and a breath.
- Say where things are and which hand does it. No camera words, no style words, no feelings that can't be seen, no text in the picture.""", _obj(action=TEXT))["action"].strip()


def check_clip(sheet, frames, action, ask):
    """Look at frames of a finished clip. -> (how many of them are good, counted from the start, what goes wrong after that)."""
    got = ask(f"""Read picture-1.png. It shows {frames} frames of one short cartoon clip in order, numbered 1 to {frames}. Frame 1 is the original drawing.
The clip was meant to show: {action}

Find the first frame where the drawing breaks: a character slides or walks out of the picture or is cut off by its edge, appears, disappears or melts, gets an extra limb, or an object suddenly changes into something else or to a very different size.
Different acting than was meant is fine, and so are moving arms, new faces, small wobbles in the lines, colour, and a tail or foot that touches the edge while the body stays in the picture.
good: how many frames from the start are fine ({frames} if nothing breaks). wrong: what breaks, in at most 12 plain words, empty if nothing does. seen: false if you couldn't open the picture.""",
              _obj(seen=dict(type="boolean"), good=dict(type="integer"), wrong=TEXT))
    if not got["seen"]:
        raise Problem("Claude couldn't open the frames of the clip.")
    return max(0, min(frames, int(got["good"]))), got["wrong"].strip()


# ---------- the acting, by Claude Code ----------
VIDEO_PROMPT = """You are the animator of a short vertical cartoon reel. The drawings are finished. Your job is to make the characters act, so that it is an animated film and not a slide show. The reel's own program moves the parts and renders the video; you write what moves, one file per scene in the folder acting/ here: acting/1.json, acting/2.json...
Do only {scenes}. Someone else is doing the others at this moment; leave their files alone.

1. Read brief.json (caption, what the picture shows, length in seconds, and the second at which each caption word appears) for the whole story, and look at look/N.png of your scenes. They have a grid with page coordinates.
2. Decide for each of your scenes what happens in it: one clear action that tells the caption, with the other character reacting to it. Think like an animator:
- The picture is one moment of the action. Start before it or go past it: a hand lifts the seed to his eye, a head turns to see, a jaw drops, a paw goes up, a plant grows out of the ground, a body sinks into the chair.
- Something must move within the first 0.3 seconds, but keep it small while the caption words come in. Then the main action, one thing at a time, slowly enough to follow, and hold the last pose for the final second so that people understand it. A small move the other way before a big one. "snap" for surprise and comedy, "smooth" for calm scenes.
- Time the action to the caption word it belongs to.
- Every character is alive all the time: breathing, blinking, looking, a tail or an ear moving. Nothing stands frozen, and nothing swings without a reason.
- Moves are big enough to see on a phone: heads 6 to 15 degrees, forearms 10 to 25, pupils 3 to 8 pixels.
- Usually 5 to 10 parts per scene. Heads, forearms and pupils matter most.
3. Write the files as described below. Trace the outlines carefully from the grid. For small things (eyes, pupils, hands, the neck) take a close-up first:
{check} look 3 --box 480,850,700,1050     -> look/3-480-850.png, that part of picture 3 enlarged, with a line every 10 pixels
4. Check your work, and fix what is wrong. Run these from this folder:
{check} parts 3,4     -> check/3-parts.png and check/4-parts.png, your outlines and pivots on the drawing
{check} sheet 3,4     -> check/3.png and check/4.png, 8 moments of each scene
{check} sheet 3 --box 180,780,1060,1450 --at 0.5,0.8,1.1     -> a close-up of the moments you choose
Look for: a limb coming loose at its joint, a piece of outline left behind, a part that took ink of its neighbour, a scene where the 8 moments look the same. Specks and thin leftovers next to a cut are cleaned up by the program; don't add parts to cover holes, turn the part a little less instead.
Be quick: at most two rounds of checking. The files are small, write them directly. Good acting matters more than a perfect outline.
Don't change any other file, don't read the program's source and don't make a video yourself. Work without asking questions. When your files are right, answer with one line.

{guide}"""


def video_prompt(asked, check, scenes, page_name=""):
    """What one Claude is asked: `scenes` are the numbers it does."""
    if "{guide}" not in asked:                                       # someone's own words still need the format and the tools
        asked += "\n\nRead brief.json. Write acting/N.json for {scenes} only. Check them with `{check} parts 1,2` and `{check} sheet 1,2` (they write to check/).\n\n{guide}"
    which = ("scene " if len(scenes) == 1 else "scenes ") + ", ".join(map(str, scenes))
    return asked.replace("{check}", check).replace("{scenes}", which).replace("{guide}", puppet.GUIDE).replace("{page_name}", page_name)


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


def ask_claude(prompt, schema, model="opus", timeout=600, pictures=()):
    """Ask Claude (through the Claude Code sign-in on this computer) for an answer in a fixed shape. `pictures`: PNG files it looks at first."""
    exe = claude_exe()
    if not exe:
        raise Problem("Claude Code isn't installed. Run `npm install -g @anthropic-ai/claude-code`, then `claude` once to sign in.")
    cmd = [exe, "-p", "--output-format", "json", "--json-schema", json.dumps(schema), "--model", model or "opus",
           "--system-prompt", "You answer only in the requested JSON shape. Do not use tools.", *LEAN]
    if pictures:                                                    # it may read, and only the copies in its empty folder
        cmd[cmd.index("--tools") + 1] = "Read"
        cmd[cmd.index("--system-prompt") + 1] = "First read the picture files named in the request. Then answer only in the requested JSON shape."
    began = time.time()
    desklog.say(f"Claude Code: asking {model or 'opus'}, prompt of {len(prompt)} characters")
    with tempfile.TemporaryDirectory(prefix="reel-") as d:          # an empty folder: nothing to read, nothing to change
        for k, p in enumerate(pictures, 1):
            shutil.copy(p, Path(d) / f"picture-{k}.png")
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                               cwd=Path(d).resolve())                # its full name: Claude Code reads nothing from a folder called something like C:\\Users\\LONGNA~1
        except subprocess.TimeoutExpired:
            raise Problem(f"Claude took longer than {timeout // 60} minutes. Try again.")
    desklog.say(f"Claude Code: finished in {time.time() - began:.0f} s")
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


def direct_claude(workdir, prompt, extra_dirs=(), say=lambda t: None, timeout=3600):
    """Run Claude Code without a window in `workdir`, with the prompt on stdin. `say` gets what it is doing."""
    exe = claude_bin()
    if not exe:
        raise Problem("Claude Code isn't installed. Run `npm install -g @anthropic-ai/claude-code`, then `claude` once to sign in.")
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
           *[x for d in extra_dirs for x in ("--add-dir", str(d))],
           "--allowedTools", "Bash", "Read", "Write", "Edit", "Glob", "Grep", "Skill", "TodoWrite"]
    desklog.say(f"Claude Code: working in {workdir}")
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
        raise Problem("Claude couldn't finish the acting: " + why[:300])
    return (result or {}).get("result", "")
