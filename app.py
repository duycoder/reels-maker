"""Reel desk. Start it, then open http://localhost:8917"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path

import cv2
from flask import Flask, abort, jsonify, request, send_file

import film
import makers
import styles
import tune
import web_ai
from makers import Problem

HERE = Path(__file__).resolve().parent
REELS = Path(os.environ.get("REEL_FOLDER", HERE / "reels"))
SETTINGS = Path(os.environ.get("REEL_SETTINGS", HERE / "settings.json"))
PORT = int(os.environ.get("REEL_PORT", 8917))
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


# ---------- files ----------
def write(path, text):
    tmp = Path(str(path) + ".new")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def settings():
    s = dict(gemini_key="", gemini_model="", picture_size="1K", draw_with="web", write_with="web", review_with="claude", claude_model="opus", clean_with="auto", page_name="Quiet Fuel",
             web_mode="", video_prompt=makers.VIDEO_PROMPT, **{f"{site}_{k}": "" for site in web_ai.SITES for k in BROWSER_KEYS})
    if SETTINGS.exists():
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        for old, new in (("browser_path", "gemini_browser_path"), ("cdp_port", "gemini_cdp_port")):     # from before ChatGPT got its own browser
            if saved.get(old) and not saved.get(new):
                saved[new] = saved[old]
        s.update(saved)
    s["gemini_key"] = s["gemini_key"] or os.environ.get("GEMINI_API_KEY", "")
    s["video_prompt"] = s["video_prompt"].strip() or makers.VIDEO_PROMPT
    return s


def cleaner(s):
    """Who removes Gemini's marker: Codex if chosen (or if it's installed, on auto), else ChatGPT on the web."""
    return s["clean_with"] if s["clean_with"] in ("codex", "web") else "codex" if makers.codex_bin() else "web"


def asker(s, log=lambda t: None):
    """Who writes: ChatGPT on the web, or Codex."""
    if s["write_with"] == "codex":
        return makers.ask
    return lambda prompt, schema, search=False, timeout=900: makers.ask_web(lambda text: web_ai.ask("chatgpt", text, [], s, log, timeout), prompt, schema, search)


def reviewer(s, log=lambda t: None):
    """Who reviews the story: Claude by default (another AI than the writer), ChatGPT in a new chat, Gemini, or Codex."""
    who = s["review_with"]
    if who == "codex":
        return makers.ask
    if who == "claude":
        return lambda prompt, schema, search=False, timeout=600: makers.ask_claude(prompt, schema, s["claude_model"], timeout)
    site = "chatgpt" if who == "chatgpt" else "gemini"
    return lambda prompt, schema, search=False, timeout=600: makers.ask_web(lambda text: web_ai.ask(site, text, [], s, log, timeout), prompt, schema, search)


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
    for i, l in enumerate(r["lines"]):
        l["has"] = stamp(film.clip_path(f, i) or film.picture_path(f, i))
        l["clip"] = bool(film.clip_path(f, i))
        l["marked"] = bool(l.get("marked")) and bool(l["has"]) and not l["clip"]
    if not r.get("style"):
        r["style"] = styles.default_id() if r["lines"] else ""          # reels made before the style library
    r["video"] = stamp(f / "reel.mp4")
    r["seconds"] = round(film.timing(r)[0] * sum(film.timing(r)[1]), 1) if r["lines"] else 0
    r["busy"] = {j["what"]: k for k, j in jobs.items() if j["reel"] == rid and j["state"] == "running"}
    return r


# ---------- background work ----------
def start(rid, what, work):
    with lock:
        for k, j in jobs.items():
            if j["reel"] == rid and j["what"] == what and j["state"] == "running":
                return jsonify(job=k)
        k = uuid.uuid4().hex
        jobs[k] = dict(reel=rid, what=what, state="running", done=0, total=0, text="", began=time.time())

    def run():
        j = jobs[k]
        try:
            work(j)
            j["state"] = "done"
        except Problem as e:
            j.update(state="failed", text=str(e), blocked=e.blocked)
        except Exception as e:
            app.logger.exception("work failed")
            j.update(state="failed", text=f"Something broke: {e}", blocked=False)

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
        keys = ("gemini_model", "picture_size", "draw_with", "write_with", "review_with", "claude_model", "clean_with", "page_name", "web_mode", "video_prompt") + tuple(f"{site}_{k}" for site in web_ai.SITES for k in BROWSER_KEYS)
        s.update({k: str(b[k]).strip() for k in keys if k in b})
        if b.get("gemini_key"):
            s["gemini_key"] = b["gemini_key"].strip()
        if b.get("forget_key"):
            s["gemini_key"] = ""
        write(SETTINGS, json.dumps(s, ensure_ascii=False, indent=1))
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
    return jsonify(codex=makers.codex_status(), gemini=g, web={k: web_ai.status(s, k) for k in web_ai.SITES}, claude=makers.claude_status())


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
            for name, allowed in (("text", None), ("picture", None), ("motion", film.MOTIONS), ("mood", tune.MOODS), ("sound", tune.SOUNDS)):
                if name in v and (allowed is None or v[name] in allowed):
                    l[name] = v[name]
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

    def work(j):
        r = film.load(folder(rid))
        if not r["quote"].strip():
            raise Problem("Type the quote first.")
        s = makers.write_story(r["quote"], r.get("idea", ""), r if r["lines"] else None, note, style_of(r), asker(settings(), lambda t: j.update(text=t)))

        earlier = r.get("review") if b.get("fix") else None

        def change(r):
            if r["lines"]:                                                  # one step back stays possible
                r["previous"] = {k: r[k] for k in STORY_KEYS + ("review",) if k in r}
            swap_story(rid, r, dict({k: s[k] for k in ("title", "characters", "credit", "post", "checks", "lines")}, summary=s["idea"]))
        save(rid, change)
        run_review(rid, j, earlier)
    return start(rid, "story", work)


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


def set_aside(f, i):
    """Move a replaced picture to old/ instead of deleting it."""
    for p in (film.picture_path(f, i), film.clip_path(f, i)):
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
        save(rid, lambda r: r["lines"][i].update(picture=new))
    return start(rid, f"draw{i}", work)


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
        f = folder(rid)
        tmp = f / f"{i + 1}.incoming.mp4"
        up.save(tmp)
        ok = cv2.VideoCapture(str(tmp)).read()[0]
        if not ok:
            tmp.unlink(missing_ok=True)
            raise Problem("Can't play that clip. Use an MP4.")
        with lock:
            if film.clip_path(f, i):
                set_aside(f, i)
            os.replace(tmp, f / f"{i + 1}.mp4")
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
        j.update(text="Getting the frames and music ready for Claude", began=time.time())
        work_dir = brief(f)
        before = stamp(f / "reel.mp4")
        said = makers.make_video_claude(work_dir, settings()["video_prompt"].replace("{page_name}", r.get("page_name", "")), [f, HERE / "fonts"],
                                        lambda t: j.update(text="Claude: " + t))
        if stamp(f / "reel.mp4") <= before:
            raise Problem("Claude finished but didn't save reel.mp4. It said: " + (said or "nothing")[:300])
    return start(rid, "film", work)


def brief(f):
    """What Claude gets: captioned frames, the clean pictures, the music timed to the scenes, and brief.json."""
    reel = film.load(f)
    d = f / "claude-video"
    (d / "frames").mkdir(parents=True, exist_ok=True)
    beat, beats = film.timing(reel)
    scenes, pens, at = [], [], 0.0
    for i, (line, k) in enumerate(zip(reel["lines"], beats)):
        sc = film.Scene(f, reel, i)
        pens.append([c["at"] for c in sc.cap["lines"]])
        cv2.imwrite(str(d / "frames" / f"{i + 1}.png"), sc.still())
        pic, clip = film.picture_path(f, i), film.clip_path(f, i)
        scenes.append(dict(frame=f"frames/{i + 1}.png", picture=f"../{pic.name}" if pic else None, clip=f"../{clip.name}" if clip else None,
                           caption=line["text"], start=round(at, 3), seconds=round(k * beat, 3), movement=line.get("motion", "still"), mood=line.get("mood", "")))
        at += k * beat
    tune.compose([dict(beats=k, mood=l.get("mood", "playful"), sound=l.get("sound", "none"), pen=p) for k, l, p in zip(beats, reel["lines"], pens)],
                 reel.get("seed", 1), str(d / "music.wav"))
    fonts = {p.stem: str(p) for p in (HERE / "fonts").glob("*.ttf")}
    write(d / "brief.json", json.dumps(dict(title=reel.get("title", ""), page_name=reel.get("page_name", ""), size=[film.W, film.H], fps=film.FPS,
                                             seconds=round(at, 3), music="music.wav", fonts=fonts, scenes=scenes), ensure_ascii=False, indent=1))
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
    print(f"\n  Reel desk is running at http://localhost:{PORT}\n  Keep this window open. Close it to stop.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    import logging
    import flask.cli
    logging.getLogger("werkzeug").setLevel(logging.ERROR)                # keep the window readable
    flask.cli.show_server_banner = lambda *_: None
    app.run("127.0.0.1", PORT, threaded=True)
