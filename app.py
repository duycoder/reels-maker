"""Reel desk. Start it, then open http://localhost:18917"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from pathlib import Path

import cv2
from flask import Flask, abort, jsonify, request, send_file

import desklog
import film
import flow
import makers
import puppet
import quotes
import styles
import tune
import web_ai
from makers import Problem

HERE = Path(__file__).resolve().parent
REELS = Path(os.environ.get("REEL_FOLDER", HERE / "reels"))
SETTINGS = Path(os.environ.get("REEL_SETTINGS", HERE / "settings.json"))
PORT = int(os.environ.get("REEL_PORT", 18917))         # above 15000: Windows keeps changing blocks of lower ports for Hyper-V and WSL
DEFAULT_STYLE = (HERE / "style" / "style.txt").read_text(encoding="utf-8")
BROWSER_KEYS = ("browser_path", "cdp_port", "user_data_dir", "profile")
DRAW_HEAD = "Generate one image from this description. Tall vertical 9:16 (phone screen). Only return the image, no explanation.\n\n"

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024
app.json.ensure_ascii = False
lock = threading.RLock()
jobs = {}


@app.before_request
def only_this_computer():
    """The app holds a key and runs programs, so other websites must not be able to reach it."""
    if request.host.split(":")[0] not in ("localhost", "127.0.0.1"):
        abort(403)
    if request.method != "GET" and request.headers.get("X-Reel-Desk") != "1":
        abort(403)


@app.errorhandler(Problem)
def problem(e):
    return jsonify(error=str(e), blocked=e.blocked), 400


# ---------- the log in the window ----------
ACTIONS = dict(
    open_browser="Open {site} to sign in", new_style="New style", put_style="Edit style {sid}", delete_style="Delete style {sid}", add_sample="Add samples to style {sid}",
    remove_sample="Remove {name} from style {sid}", analyze_style="Analyse style {sid}", new_reel="New reel", put_reel="Save changes", delete_reel="Delete the reel",
    story="Write the story", previous="Switch to the earlier version", review="Review the story", draw="Draw picture {n}", clean="Remove marker from picture {n}",
    reword="Reword scene {n}", animate="Animate picture {n} with Flow", still="Go back to the still picture {n}", add_file="Add a file to line {n}", make_film="Make the video", new_music="Change the music", music_back="Go back to the earlier music", add_music="Add a music file", prompt="Copy the prompt of picture {n}", put_settings="Save settings",
    check="Check the connections", find_quotes="Find quote ideas for today")
opened = dict(reel="")


def action():
    v = request.view_args or {}
    return ACTIONS.get(request.endpoint, f"{request.method} {request.path}").format(**{**v, "n": v.get("i", 0) + 1})


def short(v):
    v = " ".join(str(v).split())
    return f"“{v[:80]}{'…' if len(v) > 80 else ''}”"


def details(b):
    """What a save changed, in words."""
    if not isinstance(b, dict):
        return ""
    out = [f"{k} = {short(v)}" for k, v in b.items() if k != "lines"]
    out += [f"line {int(i) + 1} {k} = {short(v)}" for i, l in (b.get("lines") or {}).items() for k, v in l.items()]
    return ", ".join(out)


@app.after_request
def log_action(resp):
    """One line for each thing done in the page. Reading and polling stay quiet; background work logs itself in start()."""
    who, e = (request.view_args or {}).get("rid"), request.endpoint
    if resp.status_code >= 400:
        if request.path.startswith("/api/"):
            why = (resp.get_json(silent=True) or {}).get("error") if resp.is_json else resp.status
            desklog.say(f"{action()}: NOT DONE, {why}", who)
    elif e == "get_reel" and opened["reel"] != who:
        opened["reel"] = who
        desklog.say("Open the reel", who)
    elif e == "video" and "download" in request.args:
        desklog.say("Download the video", who)
    elif e in ("put_reel", "put_style", "new_reel", "new_style"):
        desklog.say(f"{action()}: {details(request.get_json(silent=True)) or 'empty'}", who)
    elif e == "add_file":
        desklog.say(f"{action()}: {request.files['file'].filename}", who)
    elif e == "prompt" or request.method != "GET" and e != "put_settings" and "job" not in ((resp.get_json(silent=True) or {}) if resp.is_json else {}):
        desklog.say(action(), who)
    return resp


class Job(dict):
    """Background work. Each new progress text is also logged."""

    def __setitem__(self, k, v):
        if k == "text" and v and v != self.get("text"):
            desklog.say(v)
        super().__setitem__(k, v)

    def update(self, *a, **kw):
        for k, v in dict(*a, **kw).items():
            self[k] = v


# ---------- files ----------
def write(path, text):
    tmp = Path(str(path) + ".new")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def settings():
    s = dict(gemini_key="", gemini_model="", picture_size="1K", draw_with="web", write_with="web", review_with="claude", claude_model="opus", clean_with="auto", page_name="Quiet Fuel",
             web_mode="", flow_dir="", video_prompt=makers.VIDEO_PROMPT, **{f"{site}_{k}": "" for site in web_ai.SITES for k in BROWSER_KEYS})
    if SETTINGS.exists():
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        for old, new in (("browser_path", "gemini_browser_path"), ("cdp_port", "gemini_cdp_port")):     # from before ChatGPT got its own browser
            if saved.get(old) and not saved.get(new):
                saved[new] = saved[old]
        s.update(saved)
    s["gemini_key"] = s["gemini_key"] or os.environ.get("GEMINI_API_KEY", "")
    if "Show each frame full-screen" in s["video_prompt"]:                # the old default, from when Claude only showed the pictures one after another
        s["video_prompt"] = ""
    s["video_prompt"] = s["video_prompt"].strip() or makers.VIDEO_PROMPT
    return s


def cleaner(s):
    """Who removes Gemini's marker: Codex if chosen (or if it's installed, on auto), else ChatGPT on the web."""
    return s["clean_with"] if s["clean_with"] in ("codex", "web") else "codex" if makers.codex_bin() else "web"


def asker(s, log=lambda t: None, chat=None):
    """Who writes: ChatGPT on the web, or Codex. chat: the chat on the web to go on in (see web_ai.ask)."""
    if s["write_with"] == "codex":
        return makers.ask
    return lambda prompt, schema, search=False, timeout=900: makers.ask_web(lambda text: web_ai.ask("chatgpt", text, [], s, log, timeout, chat), prompt, schema, search)


def reviewer(s, log=lambda t: None):
    """Who reviews the story: Claude by default (another AI than the writer), ChatGPT in a new chat, Gemini, or Codex."""
    who = s["review_with"]
    if who == "codex":
        return makers.ask
    if who == "claude":
        return lambda prompt, schema, search=False, timeout=600: makers.ask_claude(prompt, schema, s["claude_model"], timeout)
    site = "chatgpt" if who == "chatgpt" else "gemini"
    return lambda prompt, schema, search=False, timeout=600: makers.ask_web(lambda text: web_ai.ask(site, text, [], s, log, timeout), prompt, schema, search)


def translator(s):
    """Who puts the story into Vietnamese: Claude Sonnet (quick, a few cents), else whoever writes the story."""
    if makers.claude_bin():
        return lambda prompt, schema, search=False, timeout=300: makers.ask_claude(prompt, schema, "sonnet", timeout)
    return asker(s)


def run_review(rid, j, earlier=None):
    j["text"] = "The editor is reviewing the story"
    r, s = film.load(folder(rid)), settings()
    by = {"claude": "Claude " + s["claude_model"].capitalize(), "chatgpt": "ChatGPT", "gemini": "Gemini", "codex": "Codex"}.get(s["review_with"], s["review_with"])
    j["text"] = f"{by} is reviewing the story"
    try:
        got = makers.review_story(r, reviewer(s, lambda t: j.update(text=by + ": " + t)), earlier)
    except Problem as e:
        got = dict(error=str(e), stale=False)
    got["by"] = by
    desklog.say(f"{by}'s review FAILED: {got['error']}" if got.get("error") else f"{by} gave it {got['score']}/10: {got['summary']}")
    for x in got.get("problems", []):
        desklog.say(f"  problem in {'line ' + str(x['line']) if x['line'] else 'the whole story'}: {x['problem']}")
    save(rid, lambda r: r.update(review=got))


def seed_styles():
    """The style library starts from the original ink style, or from the style text once changed in Settings."""
    old = json.loads(SETTINGS.read_text(encoding="utf-8")).get("style", "") if SETTINGS.exists() else ""
    styles.seed(old if old.strip() != DEFAULT_STYLE.strip() else "")


seed_styles()


def style_of(r):
    try:
        return styles.get(r.get("style") or styles.default_id())
    except KeyError:
        return styles.get(styles.default_id())


def folder(rid):
    if not re.fullmatch(r"[a-z0-9-]{1,80}", rid) or not (REELS / rid / "reel.json").exists():
        abort(404)
    return REELS / rid


def save(rid, change):
    with lock:
        r = film.load(folder(rid))
        change(r)
        write(REELS / rid / "reel.json", json.dumps(r, ensure_ascii=False, indent=1))
    return r


def stamp(p):
    return int(p.stat().st_mtime * 1000) if p and p.exists() else 0


def view(rid):
    f = folder(rid)
    r = film.load(f)
    beat, beats = film.timing(r)
    for i, l in enumerate(r["lines"]):
        l["lasts"] = round(beat * beats[i], 1)
        l["has"] = stamp(film.clip_path(f, i) or film.picture_path(f, i))
        l["clip"], l["still"] = stamp(film.clip_path(f, i)), bool(film.picture_path(f, i))
        note = l.get("clip_note") or {}
        l["clip_note"] = note.get("text", "") if l["clip"] and note.get("clip") == l["clip"] else ""      # only about the clip that is there now
        if l["clip"] and (clip := film.clip_seconds(str(film.clip_path(f, i)), l["clip"])) < .75 * l["lasts"]:
            l["clip_note"] = f"This clip is {clip:.0f} s and the scene now lasts {l['lasts']:.0f} s, so it will play in slow motion. Animate it again?"
        l["marked"] = bool(l.get("marked")) and bool(l["has"]) and not l["clip"]
    if not r.get("style"):
        r["style"] = styles.default_id() if r["lines"] else ""          # reels made before the style library
    if r.get("vi"):
        r["vi"]["stale"] = r["vi"].get("of") != makers.story_key(r) if r["lines"] else True
    r["video"], r["video_before"] = stamp(f / "reel.mp4"), stamp(f / "reel-before.mp4")
    r["music"] = dict(dict(mode=music_mode(r), wish="", start=0, keep=False), **(r.get("music") or {}), file=(r.get("music") or {}).get("name", "") if film.music_file(f) else "")
    r["score"] = dict(about=r["score"].get("about", ""), wish=r["score"].get("wish", ""), fits=r["score"].get("beats") == beats) if r.get("score") else None
    r["seconds"] = round(film.timing(r)[0] * sum(film.timing(r)[1]), 1) if r["lines"] else 0
    r["busy"] = {j["what"]: k for k, j in jobs.items() if j["reel"] == rid and j["state"] == "running"}
    return r


# ---------- background work ----------
def start(rid, what, work):
    title = f"{rid} · {action()}" if not rid.startswith("_") else action()
    with lock:
        for k, j in jobs.items():
            if j["reel"] == rid and j["what"] == what and j["state"] == "running":
                desklog.say("Already running", title)
                return jsonify(job=k)
        k = uuid.uuid4().hex
        jobs[k] = Job(reel=rid, what=what, state="running", done=0, total=0, text="", began=time.time())

    def run():
        j, began = jobs[k], time.time()
        desklog.tag(title)
        desklog.say("Started")

        def failed(text, blocked):
            desklog.say(f"FAILED after {time.time() - began:.0f} s: {text}")
            dict.update(j, state="failed", text=text, blocked=blocked)          # already logged

        try:
            work(j)
            desklog.say(f"Done in {time.time() - began:.0f} s")
            j["state"] = "done"
        except Problem as e:
            failed(str(e), e.blocked)
        except Exception as e:
            app.logger.exception("work failed")
            failed(f"Something broke: {e}", False)

    threading.Thread(target=run, daemon=True).start()
    return jsonify(job=k)


@app.get("/api/jobs/<k>")
def job(k):
    return jsonify(jobs.get(k) or abort(404))


# ---------- settings ----------
def public_settings():
    s = settings()
    key = s.pop("gemini_key")
    return dict(s, has_key=bool(key), key_end=key[-4:] if key else "", clean_now=cleaner(s), default_video_prompt=makers.VIDEO_PROMPT,
                ports={k: v["port"] for k, v in web_ai.SITES.items()}, motions=film.MOTIONS, moods=tune.MOODS, sounds=tune.SOUNDS)


@app.get("/api/settings")
def get_settings():
    return jsonify(public_settings())


@app.put("/api/settings")
def put_settings():
    b = request.get_json()
    with lock:
        s = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
        keys = ("gemini_model", "picture_size", "draw_with", "write_with", "review_with", "claude_model", "clean_with", "page_name", "web_mode", "video_prompt", "flow_dir") + tuple(f"{site}_{k}" for site in web_ai.SITES for k in BROWSER_KEYS)
        s.update({k: str(b[k]).strip() for k in keys if k in b})
        if b.get("gemini_key"):
            s["gemini_key"] = b["gemini_key"].strip()
        if b.get("forget_key"):
            s["gemini_key"] = ""
        old = settings()
        write(SETTINGS, json.dumps(s, ensure_ascii=False, indent=1))
        new = settings()
    # the key itself is never logged
    changed = ["gemini_key (hidden)" if k == "gemini_key" else f"{k} = {short(new[k])}" for k in new if new[k] != old.get(k)]
    desklog.say("Save settings: " + (", ".join(changed) or "nothing changed"))
    return jsonify(public_settings())


@app.get("/api/check")
def check():
    s = settings()
    try:
        g = dict(ok=True, models=makers.gemini_models(s["gemini_key"])) if s["gemini_key"] else dict(ok=False, models=[], text="No key yet")
        if g["ok"] and not g["models"]:
            g = dict(ok=False, models=[], text="The key works, but it has no picture model. Turn on billing in Google AI Studio.")
    except Problem as e:
        g = dict(ok=False, models=[], text=str(e))
    got = dict(codex=makers.codex_status(), gemini=g, web={k: web_ai.status(s, k) for k in web_ai.SITES}, claude=makers.claude_status(), flow=flow.status(s))
    for name, x in (("Gemini web", got["web"]["gemini"]), ("ChatGPT web", got["web"]["chatgpt"]), ("Claude Code", got["claude"]), ("Codex", got["codex"]), ("Google Flow", got["flow"]), ("Gemini key", g)):
        desklog.say(f"Check {name}: {'OK' if x['ok'] else 'not ready'}, {x.get('text') or 'ready'}")
    return jsonify(got)


@app.post("/api/browser/<site>")
def open_browser(site):
    if site not in web_ai.SITES:
        abort(404)
    web_ai.open_signin(settings(), site)
    return jsonify(ok=True)


# ---------- art styles ----------
def as_png(data, smallest=256):
    tmp = HERE / f"incoming-{uuid.uuid4().hex}"
    tmp.write_bytes(data)
    try:
        im = film.read_image(tmp)
    except ValueError:
        raise Problem("That file isn't a picture this app can read. Use PNG, JPG or WebP.")
    finally:
        tmp.unlink(missing_ok=True)
    if min(im.shape[:2]) < smallest:
        raise Problem(f"That picture is too small ({im.shape[1]} × {im.shape[0]}).")
    return im


def style_or_404(sid):
    try:
        return styles.get(sid)
    except KeyError:
        abort(404)


@app.get("/api/styles")
def list_styles():
    return jsonify([styles.public(x) for x in styles.everything()])


@app.post("/api/styles")
def new_style():
    b = request.get_json() or {}
    return jsonify(styles.public(styles.create(b.get("name") or "New style", b.get("prompt", ""), b.get("notes", ""), b.get("colour_last", False))))


@app.put("/api/styles/<sid>")
def put_style(sid):
    style_or_404(sid)
    b = request.get_json() or {}
    return jsonify(styles.public(styles.update(sid, **{k: b.get(k) for k in ("name", "prompt", "notes", "colour_last")})))


@app.delete("/api/styles/<sid>")
def delete_style(sid):
    style_or_404(sid)
    if len(styles.everything()) == 1:
        raise Problem("Keep at least one style.")
    styles.delete(sid)
    return jsonify(ok=True)


@app.post("/api/styles/<sid>/samples")
def add_sample(sid):
    style_or_404(sid)
    for up in request.files.getlist("file") or abort(400):
        im = as_png(up.read())
        k = 1600 / max(im.shape[:2])
        if k < 1:
            im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        try:
            styles.add_sample(sid, cv2.imencode(".png", im)[1].tobytes())
        except ValueError as e:
            raise Problem(str(e))
    return jsonify(styles.public(styles.get(sid)))


@app.get("/api/styles/<sid>/samples/<name>")
def get_sample(sid, name):
    try:
        return send_file(styles.sample_path(sid, name), max_age=0)
    except KeyError:
        abort(404)


@app.delete("/api/styles/<sid>/samples/<name>")
def remove_sample(sid, name):
    try:
        styles.sample_path(sid, name).unlink()
    except KeyError:
        abort(404)
    return jsonify(styles.public(styles.get(sid)))


@app.post("/api/styles/<sid>/analyze")
def analyze_style(sid):
    style_or_404(sid)
    if not styles.samples(sid):
        raise Problem("Add one or more sample pictures first.")

    def work(j):
        s, paths = settings(), styles.samples(sid)
        if s["gemini_key"]:
            j["text"] = "Gemini is studying the samples"
            got = makers.analyze_style_api(paths, s["gemini_key"])
        else:
            j["text"] = "Gemini (web) is studying the samples"
            got = makers.read_style(web_ai.ask("gemini", makers.ANALYZE, paths, s, lambda t: j.update(text=t)))
        old = styles.get(sid)
        styles.update(sid, prompt=got["prompt"], notes=got["notes"], colour_last=got["colour_last"],
                      name=got["name"] if got["name"] and old["name"] in ("", "New style") else None)
    return start("_styles", f"analyze-{sid}", work)


# ---------- reels ----------
@app.get("/api/reels")
def reels():
    out = [(p.stat().st_mtime, film.load(p.parent)) for p in REELS.glob("*/reel.json")]
    return jsonify([dict(id=r["id"], title=r.get("title") or r["quote"][:60] or "Untitled reel") for _, r in sorted(out, key=lambda x: -x[0])])


@app.post("/api/reels")
def new_reel():
    b = request.get_json() or {}
    quote = b.get("quote", "").strip()
    base = re.sub(r"[^a-z0-9]+", "-", quote.lower()).strip("-")[:40].strip("-") or time.strftime("reel-%Y%m%d-%H%M")
    rid, n = base, 2
    while (REELS / rid).exists():
        rid, n = f"{base}-{n}", n + 1
    (REELS / rid).mkdir(parents=True)
    r = dict(id=rid, title="", quote=quote, idea=b.get("idea", "").strip(), style="", approved=False, page_name=settings()["page_name"],
             seed=int(time.time()) % 9973, colour_last=True, characters="", credit="", lines=[], post="", checks=[])
    write(REELS / rid / "reel.json", json.dumps(r, ensure_ascii=False, indent=1))
    return jsonify(view(rid))


@app.get("/api/reels/<rid>")
def get_reel(rid):
    return jsonify(view(rid))


@app.put("/api/reels/<rid>")
def put_reel(rid):
    b = request.get_json()

    def change(r):
        if isinstance(b.get("music"), dict):
            m = r.setdefault("music", {})
            if b["music"].get("mode") in ("tune", "story", "file"):
                m["mode"] = b["music"]["mode"]
            if "wish" in b["music"]:
                m["wish"] = str(b["music"]["wish"])[:2000]
            if "start" in b["music"]:
                m["start"] = max(0.0, float(b["music"]["start"] or 0))
            if "keep" in b["music"]:
                m["keep"] = bool(b["music"]["keep"])
        for k in ("title", "characters", "post", "page_name", "credit", "quote", "idea"):
            if k in b:
                r[k] = str(b[k])
        if "style" in b:
            st = style_or_404(str(b["style"]))
            r.update(style=st["id"], colour_last=st.get("colour_last", False))
        if "approved" in b:
            r["approved"] = bool(b["approved"])
        if "seed" in b:
            r["seed"] = int(b["seed"])
        if any("text" in v or "picture" in v for v in (b.get("lines") or {}).values()) and r.get("review"):
            r["review"]["stale"] = True                                   # the editor read an older version
        for k, v in (b.get("lines") or {}).items():
            l = r["lines"][int(k)]
            for name, allowed in (("text", None), ("picture", None), ("action", None), ("motion", film.MOTIONS), ("mood", tune.MOODS), ("sound", tune.SOUNDS)):
                if name in v and (allowed is None or v[name] in allowed):
                    l[name] = v[name]
            if "seconds" in v:                                                # 0: as long as the caption needs
                l["seconds"] = int(v["seconds"]) if str(v["seconds"]) in map(str, film.LENGTHS) else 0
    save(rid, change)
    return jsonify(view(rid))


@app.delete("/api/reels/<rid>")
def delete_reel(rid):
    shutil.rmtree(folder(rid))
    return jsonify(ok=True)


@app.post("/api/reels/<rid>/story")
def story(rid):
    b = request.get_json() or {}
    note = b.get("note", "")
    if b.get("fix"):
        rv = film.load(folder(rid)).get("review") or {}
        if not rv.get("criteria") and not rv.get("problems"):
            raise Problem("There's no review to fix yet. Press Review first.")
        note = makers.review_note(rv) + (("\nAlso: " + note) if note else "")

    pick = b.get("direction")

    def work(j):
        r = film.load(folder(rid))
        if not r["quote"].strip():
            raise Problem("Type the quote first.")
        if pick is not None:                                                # the whole story from the direction you chose
            ds = r.get("directions") or {}
            try:
                d = ds["items"][int(pick)]
            except (KeyError, IndexError, TypeError, ValueError):
                raise Problem("That direction is gone. Draft the directions again.")
            desklog.say(f"Writing direction {int(pick) + 1}: {d['title']}")
            chat = dict(ds.get("chat") or {}, comments=[])
            s = makers.write_direction(r["quote"], r.get("idea", ""), d, note, style_of(r), asker(settings(), lambda t: j.update(text=t), chat), chat)
        else:
            chat = story_chat(r)
            s = makers.write_story(r["quote"], r.get("idea", ""), r if r["lines"] else None, note, style_of(r), asker(settings(), lambda t: j.update(text=t), chat), chat)
            if r["lines"]:
                chat["comments"] = (chat["comments"] + [(note or "It isn't convincing. Try a different idea.").split("\nHOW TO FIX")[0][:2000]])[-6:]

        desklog.say(f"Story written: “{s['title']}”, {len(s['lines'])} lines")
        for n, l in enumerate(s["lines"], 1):
            desklog.say(f"  {n}. {l['text']}")

        earlier = r.get("review") if b.get("fix") else None

        def change(r):
            if r["lines"]:                                                  # one step back stays possible
                r["previous"] = {k: r[k] for k in STORY_KEYS + ("review",) if k in r}
            r["chat"] = chat
            if pick is not None:
                r["directions"].update(open=False, picked=int(pick))
            swap_story(rid, r, dict({k: s[k] for k in ("title", "characters", "credit", "post", "checks", "lines")}, summary=s["idea"]))
        save(rid, change)
        run_review(rid, j, earlier)
    return start(rid, "story", work)


@app.post("/api/reels/<rid>/directions")
def directions(rid):
    """Before the whole story: a few short directions to choose from. Asking again gives new ones, unlike those turned down."""
    def work(j):
        r = film.load(folder(rid))
        if not r["quote"].strip():
            raise Problem("Type the quote first.")
        old, idea = r.get("directions") or {}, r.get("idea", "").strip()
        same = old.get("quote") == r["quote"] and old.get("idea", "") == idea         # another quote or idea of your own: what was turned down before no longer counts
        avoid = (old.get("avoid", []) + [d["title"] + ": " + d["premise"] for d in old.get("items", [])]) if same else []
        if r["lines"] and r.get("summary") and not old.get("open") and (same or not old):
            avoid.append((r.get("title") or "The current story") + ": " + r["summary"])
        avoid = list(dict.fromkeys(avoid))[-16:]
        chat = dict(url="", quote=r["quote"], style=makers.style_words(style_of(r)), comments=[])
        if idea:
            desklog.say(f"Your own idea goes along ({len(idea.split())} words)")
        got = makers.propose_directions(r["quote"], idea, style_of(r), avoid, asker(settings(), lambda t: j.update(text=t), chat))
        desklog.say(f"{len(got['items'])} directions: " + " | ".join(d["title"] for d in got["items"]))
        save(rid, lambda r: r.update(directions=dict(got, quote=r["quote"], idea=idea, avoid=avoid, chat=chat, open=True)))
    return start(rid, "story", work)


@app.post("/api/reels/<rid>/directions/close")
def close_directions(rid):
    save(rid, lambda r: (r.get("directions") or {}).update(open=False))
    return jsonify(view(rid))


def story_chat(r):
    """The ChatGPT chat that wrote this story, so a fix keeps its context. Another quote starts over; another art style needs a new chat."""
    old, style = r.get("chat") or {}, makers.style_words(style_of(r))
    same = bool(r["lines"]) and old.get("quote") == r["quote"]
    return dict(url=old.get("url", "") if same and old.get("style") == style else "", quote=r["quote"], style=style, comments=list(old.get("comments", [])) if same else [])


STORY_KEYS = ("title", "characters", "credit", "post", "checks", "lines", "summary")


def swap_story(rid, r, new):
    """Put another version of the story in place; a drawing stays only if its scene is unchanged."""
    old = [l["picture"] for l in r["lines"]]
    r.pop("review", None)
    r.update(new, approved=False)
    for i in range(max(len(old), len(r["lines"]))):
        if i >= len(old) or i >= len(r["lines"]) or old[i] != r["lines"][i]["picture"]:
            set_aside(REELS / rid, i)


@app.post("/api/reels/<rid>/previous")
def previous(rid):
    """Go back to the version before the last rewrite (and pressing it again comes back)."""
    def change(r):
        back = r.get("previous")
        if not back:
            raise Problem("There's no earlier version to go back to.")
        r["previous"] = {k: r[k] for k in STORY_KEYS + ("review",) if k in r}
        swap_story(rid, r, back)
    save(rid, change)
    return jsonify(view(rid))


@app.post("/api/reels/<rid>/review")
def review(rid):
    if not film.load(folder(rid))["lines"]:
        raise Problem("Write the story first.")
    rv = film.load(folder(rid)).get("review")
    return start(rid, "story", lambda j: run_review(rid, j, rv if rv and not rv.get("stale") else None))


@app.post("/api/reels/<rid>/translate")
def translate(rid):
    """The story in Vietnamese, kept with the reel until the story changes."""
    if not film.load(folder(rid))["lines"]:
        raise Problem("Write the story first.")

    def work(j):
        j["text"] = "Claude is translating the story into Vietnamese"
        vi = makers.translate_story(film.load(folder(rid)), translator(settings()))
        save(rid, lambda r: r.update(vi=vi))
    return start(rid, "translate", work)


# ---------- quote ideas for today ----------
def quotes_file(day):
    return REELS / ".quotes" / f"{day.isoformat()}.json"


@app.get("/api/quotes")
def todays_quotes():
    """Today's quote ideas if they were found already, else items None."""
    day = quotes.today()
    p = quotes_file(day)
    return jsonify(json.loads(p.read_text(encoding="utf-8")) if p.exists() else dict(day=day.isoformat(), items=None))


@app.post("/api/quotes")
def find_quotes():
    """Quotes from free quote-of-the-day sites, scored by Claude for how good a reel story each can become. Kept for the day."""
    def work(j):
        day, s = quotes.today(), settings()
        made = [film.load(p.parent) for p in sorted(REELS.glob("*/reel.json"), key=lambda p: p.stat().st_mtime)]
        made = [r for r in made if r.get("quote", "").strip()]
        j["text"] = "Looking for today's quotes"
        cands, notes = quotes.gather(day, [r["quote"] for r in made], desklog.say)
        desklog.say(f"{len(cands)} quotes to score")
        j["text"] = f"Claude is scoring {len(cands)} quotes"
        ask = (lambda prompt, schema, search=False, timeout=900: makers.ask_claude(prompt, schema, s["claude_model"], timeout)) if makers.claude_bin() else asker(s)
        items = quotes.score(cands, day, s["page_name"], [f"{r.get('title') or 'Untitled'}: {r['quote']}" for r in made], ask)
        top = [q for q in items if not q["drop"]][:3]
        desklog.say("Best: " + " | ".join(f"{q['score']} {q['text'][:50]}" for q in top))
        out = quotes_file(day)
        out.parent.mkdir(parents=True, exist_ok=True)
        write(out, json.dumps(dict(day=day.isoformat(), items=items, notes=notes, made=time.time()), ensure_ascii=False, indent=1))
    return start("_quotes", "quotes", work)


def set_aside(f, i, clip_only=False):
    """Move a replaced picture to old/ instead of deleting it."""
    for p in (None if clip_only else film.picture_path(f, i), film.clip_path(f, i)):
        if p:
            (f / "old").mkdir(exist_ok=True)
            p.replace(f / "old" / f"{i + 1}-{int(time.time() * 1000)}{p.suffix}")


def references(f, i, reel):
    shown = styles.samples(style_of(reel)["id"])[:3]
    names, paths = ["style"] * len(shown), list(shown)
    if i > 0 and film.picture_path(f, 0):
        names.append("first")
        paths.append(film.picture_path(f, 0))
    if i > 1 and film.picture_path(f, i - 1):
        names.append("previous")
        paths.append(film.picture_path(f, i - 1))
    return names, paths


def keep_picture(rid, i, data, marked=False):
    """marked: the picture still has Gemini's sparkle in the corner."""
    f = folder(rid)
    try:
        im = as_png(data, 300)
    except Problem as e:
        raise Problem(str(e).replace(").", "). Use the full-size download.")) from None
    with lock:
        set_aside(f, i)
        ok, png = cv2.imencode(".png", im)
        (f / f"{i + 1}.png").write_bytes(png.tobytes())
        save(rid, lambda r: r["lines"][i].update(marked=marked))
    desklog.say(f"Saved picture {i + 1}: {im.shape[1]} × {im.shape[0]}, {f / f'{i + 1}.png'}", rid)


def keep_clip(f, i, data):
    """Save a clip for a line. Its picture stays: the clip is used instead of it."""
    tmp = f / f"{i + 1}.incoming.mp4"
    tmp.write_bytes(data)
    if not cv2.VideoCapture(str(tmp)).read()[0]:
        tmp.unlink(missing_ok=True)
        raise Problem("Can't play that clip. Use an MP4.")
    with lock:
        if film.clip_path(f, i):
            set_aside(f, i, clip_only=True)
        os.replace(tmp, f / f"{i + 1}.mp4")


def line_number(rid, i):
    if not 0 <= i < len(film.load(folder(rid))["lines"]):
        abort(404)
    return i


@app.post("/api/reels/<rid>/lines/<int:i>/draw")
def draw(rid, i):
    line_number(rid, i)
    who = (request.get_json() or {}).get("with") or settings()["draw_with"]

    def work(j):
        s, f = settings(), folder(rid)
        r = film.load(f)
        names, paths = references(f, i, r)
        prompt = makers.picture_prompt(r, i, style_of(r), names)
        desklog.say(f"Drawing with {dict(web='Gemini web', codex='Codex').get(who, 'the Gemini key')}, reference pictures: {', '.join(names) or 'none'}")
        if who == "web":
            keep_picture(rid, i, web_ai.image("gemini", DRAW_HEAD + prompt, paths, s, lambda t: j.update(text=t)), marked=True)
        elif who == "codex":
            keep_picture(rid, i, makers.draw_codex(prompt, paths))
        else:
            keep_picture(rid, i, makers.draw_gemini(prompt, paths, s["gemini_key"], s["gemini_model"], s["picture_size"]))
    return start(rid, f"draw{i}", work)


@app.post("/api/reels/<rid>/lines/<int:i>/clean")
def clean(rid, i):
    line_number(rid, i)
    p = film.picture_path(folder(rid), i)
    if not p:
        raise Problem("This line has no picture yet.")

    def work(j):
        s, p = settings(), film.picture_path(folder(rid), i)
        if cleaner(s) == "codex":
            j["text"] = "Codex is removing the marker"
            data = makers.clean_marker(p)
        else:
            j["text"] = "ChatGPT is removing the marker"
            data = web_ai.image("chatgpt", makers.CLEAN, [p], s, lambda t: j.update(text=t))
        keep_picture(rid, i, data)
    return start(rid, f"draw{i}", work)


@app.post("/api/reels/<rid>/lines/<int:i>/reword")
def reword(rid, i):
    line_number(rid, i)

    def work(j):
        r = film.load(folder(rid))
        new = makers.reword(r["lines"][i]["picture"], r.get("characters", ""), asker(settings(), lambda t: j.update(text=t)))
        save(rid, lambda r: r["lines"][i].update(picture=new, action=""))
        desklog.say(f"New scene: {new}")
    return start(rid, f"draw{i}", work)


@app.post("/api/reels/<rid>/lines/<int:i>/animate")
def animate(rid, i):
    """The picture becomes a moving clip. What happens in it is the line's `action`; Claude writes it if it's empty."""
    line_number(rid, i)
    if not film.picture_path(folder(rid), i):
        raise Problem("Draw this picture first.")

    def work(j):
        f, s = folder(rid), settings()
        r = film.load(f)
        action = (r["lines"][i].get("action") or "").strip()
        beat, beats = film.timing(r)
        scene = beat * beats[i]
        if not action:
            j["text"] = "Claude is deciding what happens"
            action = makers.action(r, i, scene, lambda p, schema: makers.ask_claude(p, schema, s["claude_model"]))
            save(rid, lambda r: r["lines"][i].update(action=action))
        with tempfile.TemporaryDirectory(prefix="reel-") as d:
            p = Path(d) / f"{rid}-{i + 1}-{stamp(film.picture_path(f, i)) % 10 ** 8}.png"       # Flow knows an upload by its name
            cv2.imwrite(str(p), film.to_page(film.read_image(film.picture_path(f, i))))
            data = flow.clip(s, p, action, scene, r.get("flow_project", ""), lambda t: j.update(text=t),
                             lambda project: save(rid, lambda r: r.update(flow_project=project)))
        j["text"], note = "Claude is checking the clip", ""
        try:
            data, note = flow.trim(data, scene, lambda sheet, n: makers.check_clip(
                sheet, n, action, lambda p, schema: makers.ask_claude(p, schema, s["claude_model"], pictures=[sheet])))
        except Exception as e:                                                                  # the clip is paid for: keep it, checked or not
            desklog.say(f"The clip wasn't checked: {e}")
        keep_clip(f, i, data)
        save(rid, lambda r: r["lines"][i].update(clip_note=dict(clip=stamp(film.clip_path(f, i)), text=note)))
        desklog.say(f"Saved clip {i + 1}: {len(data) / 1e6:.1f} MB. {note}".strip())
    return start(rid, f"draw{i}", work)


@app.post("/api/reels/<rid>/lines/<int:i>/still")
def still(rid, i):
    """Put the clip aside; the picture is used again."""
    line_number(rid, i)
    f = folder(rid)
    if not film.picture_path(f, i):
        raise Problem("This line has no picture, only the clip.")
    with lock:
        if film.clip_path(f, i):
            set_aside(f, i, clip_only=True)
    return jsonify(view(rid))


@app.get("/api/reels/<rid>/lines/<int:i>/clip.mp4")
def clip(rid, i):
    line_number(rid, i)
    p = film.clip_path(folder(rid), i)
    return send_file(p, conditional=True) if p else abort(404)


@app.get("/api/reels/<rid>/lines/<int:i>/prompt")
def prompt(rid, i):
    line_number(rid, i)
    f = folder(rid)
    r = film.load(f)
    names, paths = references(f, i, r)
    return jsonify(text=makers.picture_prompt(r, i, style_of(r), names), attach=[str(p.relative_to(HERE)) if p.is_relative_to(HERE) else str(p) for p in paths])


@app.post("/api/reels/<rid>/lines/<int:i>/file")
def add_file(rid, i):
    line_number(rid, i)
    up = request.files.get("file") or abort(400)
    if (up.mimetype or "").startswith("video/") or up.filename.lower().endswith((".mp4", ".mov", ".webm")):
        keep_clip(folder(rid), i, up.read())
    else:
        keep_picture(rid, i, up.read())
    return jsonify(view(rid))


@app.get("/api/reels/<rid>/lines/<int:i>/frame.jpg")
def frame(rid, i):
    line_number(rid, i)
    f = folder(rid)
    try:
        im = film.Scene(f, film.load(f), i).still()
    except ValueError:
        abort(404)
    r = app.response_class(cv2.imencode(".jpg", cv2.resize(im, (540, 960), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes(), mimetype="image/jpeg")
    r.headers["Cache-Control"] = "max-age=31536000, immutable"           # the address changes whenever the picture or text does
    return r


@app.post("/api/reels/<rid>/film")
def make_film(rid):
    f = folder(rid)
    r = film.load(f)
    missing = [str(i + 1) for i in range(len(r["lines"])) if not (film.picture_path(f, i) or film.clip_path(f, i))]
    if missing or not r["lines"]:
        raise Problem("These lines still need a picture: " + ", ".join(missing))

    def work(j):
        j.update(text="Getting the pictures ready for Claude", began=time.time())
        composer = None
        sc, keep = r.get("score") or {}, (r.get("music") or {}).get("keep") and (r.get("score") or {}).get("scenes")
        if music_mode(r) == "story" and keep and sc.get("beats") == film.timing(r)[1]:
            desklog.say("Keeping the music you chose")
        elif music_mode(r) == "story":                                           # the music is written while others plan the acting
            who, wrong = desklog.current(), []

            def write_music():
                desklog.tag(who)
                try:
                    compose(rid, fit=bool(keep))
                except Exception as e:
                    wrong.append(e)
            composer = threading.Thread(target=write_music, daemon=True)
            composer.start()
        direct(f, brief(f), r, lambda t: j.update(text=t))
        if composer:
            if composer.is_alive():
                j["text"] = "Claude is writing the music"
            composer.join()
            if wrong:
                fits = (film.load(f).get("score") or {}).get("beats") == film.timing(film.load(f))[1]
                desklog.say(f"No new music: {wrong[0]}. The video gets {'the music from before' if fits else 'the simple tune'}.")
        render(f, lambda t: j.update(text=t))
        (f / "reel-before.mp4").unlink(missing_ok=True)                          # it belongs to the pictures from before
        desklog.say(f"Video saved: {f / 'reel.mp4'}, {(f / 'reel.mp4').stat().st_size / 1e6:.1f} MB")
    return start(rid, "film", work)


def music_mode(r):
    """Where the music comes from. Music written for the story unless the reel chose otherwise, or Claude isn't installed."""
    return (r.get("music") or {}).get("mode") or ("story" if makers.claude_bin() else "tune")


def compose(rid, change=False, fit=False):
    """Claude writes the music of this reel. change: start from the music there is now. fit: the music you kept, fitted to scenes that got longer or shorter."""
    s, r = settings(), film.load(folder(rid))
    b, beats = film.timing(r)
    now = r.get("score") if fit or change and (r.get("score") or {}).get("beats") == beats else None
    wish = ((r.get("music") or {}).get("wish") or "").strip()
    if fit:
        desklog.say("The scenes changed length: Claude fits the music you kept to them")
        sent = "Keep this same music: the same theme, chords, instruments and feeling in every scene. Only fit it to the new scene lengths." + (" Also: " + wish if wish else "")
    else:
        sent = wish
        if wish:
            desklog.say(f"Your comment goes to Claude: {short(wish)}")
    got = makers.write_score(r, beats, b, lambda p, schema: makers.ask_claude(p, schema, s["claude_model"], timeout=900), sent, now)

    def keep(r):
        r["score"] = dict(got, wish=wish or ((r.get("score") or {}).get("wish", "") if now else ""))     # a change without a new comment still carries the last one
        if wish and (r.get("music") or {}).get("wish", "").strip() == wish:        # used: the box is empty for the next comment (unless you typed a new one meanwhile)
            r["music"]["wish"] = ""
    save(rid, keep)
    desklog.say(f"Music written: {got['about']}")


@app.post("/api/reels/<rid>/music")
def new_music(rid):
    """Other music under the finished video, without drawing it again. A short wait instead of a long one."""
    f = folder(rid)
    if not (f / "reel.mp4").exists():
        raise Problem("Make the video first. After that the music can be changed on its own.")

    def work(j):
        r = film.load(f)
        mode = music_mode(r)
        if mode == "file" and not film.music_file(f):
            raise Problem("Choose a music file first.")
        if mode == "story":
            j["text"] = "Claude is writing the music"
            compose(rid, change=True)
        j["text"] = "Playing it under the video"
        try:
            acting = film.read_acting(f, lambda t: None)
        except Exception:
            acting = None                                                       # an older video without Claude's acting
        try:
            film.new_sound(f, acting)
        except ValueError as e:
            raise Problem(str(e))
    return start(rid, "film", work)


@app.post("/api/reels/<rid>/music/back")
def music_back(rid):
    """The video as it sounded before; again to come back."""
    f = folder(rid)
    old, now, tmp = f / "reel-before.mp4", f / "reel.mp4", f / "reel-swap.mp4"
    with lock:
        if not old.exists():
            raise Problem("There is no earlier music.")
        os.replace(now, tmp)
        os.replace(old, now)
        os.replace(tmp, old)
        os.utime(now)
    return jsonify(view(rid))


@app.post("/api/reels/<rid>/music/file")
def add_music(rid):
    f, up = folder(rid), request.files.get("file") or abort(400)
    kind = Path(up.filename).suffix.lower()
    if kind not in (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"):
        raise Problem("Choose a music file: MP3, WAV, M4A, OGG or FLAC.")
    tmp = f / f"incoming-music{kind}"
    up.save(tmp)
    try:
        film.score.decode(tmp, ("-t", "2"))
    except ValueError:
        tmp.unlink(missing_ok=True)
        raise Problem("This app can't read that music file.")
    for p in f.glob("music.*"):
        p.unlink()
    os.replace(tmp, f / f"music{kind}")
    save(rid, lambda r: r.setdefault("music", {}).update(mode="file", name=Path(up.filename).name))
    return jsonify(view(rid))


def direct(f, work_dir, r, say):
    """Claude decides what moves. Up to three work side by side, each on a few scenes in a row."""
    check, n = f'"{Path(sys.executable).as_posix()}" "{(HERE / "puppet.py").as_posix()}" "{f.as_posix()}"', len(r["lines"])
    many = min(3, n) if any(not film.clip_path(f, i) for i in range(n)) else 1        # around clips there is little to do, and one head keeps the whole in view
    cuts = [round(n * k / many) for k in range(many + 1)]
    groups = [list(range(a + 1, b + 1)) for a, b in zip(cuts, cuts[1:])]
    ask, wrong, who = settings()["video_prompt"], [], desklog.current()

    def one(scenes):
        name = f"Claude, scene {scenes[0]}" + (f" to {scenes[-1]}" if len(scenes) > 1 else "")
        try:
            desklog.tag(who)
            makers.direct_claude(work_dir, makers.video_prompt(ask, check, scenes, r.get("page_name", "")), [f], lambda t: say(f"{name}: {t}"))
            say(f"{name}: finished")
        except Exception as e:
            wrong.append(e)
            say(f"{name}: stopped. {e}")
    crew = [threading.Thread(target=one, args=(g,), daemon=True) for g in groups]
    for t in crew:
        t.start()
    for t in crew:
        t.join()
    missing = [k for k in range(1, n + 1) if not (work_dir / "acting" / f"{k}.json").exists()]
    if missing and len(missing) < n:
        one(missing)
    if len(missing) == n:
        raise wrong[0] if wrong else Problem("Claude finished but didn't write any acting. Try again.")


def render(f, say):
    """Render in a process of its own: it uses several cores and leaves nothing behind in the app."""
    p = subprocess.Popen([sys.executable, str(HERE / "film.py"), str(f), "--acting"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", cwd=HERE)
    last, error = "", ""
    for line in p.stdout:
        last = line.strip() or last
        try:
            e = json.loads(line)
        except ValueError:
            continue
        error = e.get("error") or error
        if e.get("what"):
            say(e["what"])
    if p.wait():
        raise Problem("The video couldn't be drawn: " + (error or last)[:300])


def brief(f):
    """What Claude gets: the pictures with a grid, and brief.json. It writes acting/1.json, acting/2.json... next to them."""
    reel, d = film.load(f), f / "claude-video"
    for old in ("frames", "look", "check"):                              # this app's own, from an earlier video
        shutil.rmtree(d / old, ignore_errors=True)
    d.mkdir(exist_ok=True)
    if (d / "acting").exists():                                          # kept, in case the earlier one was better
        shutil.rmtree(d / "acting-before", ignore_errors=True)
        os.replace(d / "acting", d / "acting-before")
    (d / "acting").mkdir()
    beat, beats = film.timing(reel)
    scenes, at = [], 0.0
    for i, (line, k) in enumerate(zip(reel["lines"], beats)):
        sc, sec = film.Scene(f, reel, i), k * beat
        words = [[w["text"], round(w["at"], 2)] for w in sc.words(sec).words]
        scenes.append(dict(scene=i + 1, look=f"look/{i + 1}.png", caption=line["text"], picture_shows=line.get("picture", ""), seconds=round(sec, 2), mood=line.get("mood", ""), words=words))
        if sc.clip:
            scenes[-1].update(clip=True, note=puppet.CLIP_NOTE)
        at += sec
    puppet.main([str(f), "look"])
    write(d / "brief.json", json.dumps(dict(title=reel.get("title", ""), quote=reel.get("quote", ""), characters=reel.get("characters", ""), page=[film.W, film.H], seconds=round(at, 2), scenes=scenes),
                                       ensure_ascii=False, indent=1))
    return d


@app.get("/api/reels/<rid>/reel.mp4")
def video(rid):
    p = folder(rid) / "reel.mp4"
    return send_file(p, conditional=True, as_attachment="download" in request.args, download_name=f"{rid}.mp4") if p.exists() else abort(404)


@app.get("/")
def home():
    return send_file(HERE / "static" / "index.html")


if __name__ == "__main__":
    REELS.mkdir(exist_ok=True)
    desklog.start()
    print(f"\n  Reel desk is running at http://localhost:{PORT}\n  Keep this window open. Close it to stop.\n  Everything the app does is logged below.\n", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    import logging
    import flask.cli
    logging.getLogger("werkzeug").setLevel(logging.ERROR)                # keep the window readable
    flask.cli.show_server_banner = lambda *_: None
    app.run("127.0.0.1", PORT, threaded=True)
