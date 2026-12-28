"""Clips from Google Flow: a picture and one sentence about what happens become a few seconds of real animation (Veo).

The clicking in Flow is done by google-flow-browser-mcp, the tool vidgen uses, through flow_clip.mjs."""
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

import desklog
import film
from makers import Problem

HERE = Path(__file__).resolve().parent
VIDGEN = HERE.parent / "yt-vidgen" / "settings.json"
MODEL, CREDITS = "Veo 3.1 - Lite", 5
PAUSE = (15, 40)                                       # seconds between two clips, like a person; Flow stops accounts that hurry
RULES = ("Hand-drawn 2D cartoon animation of this exact drawing. {action} "
         "Calm, unhurried timing with clear pauses between the movements; at the end everyone holds the last pose. "
         "Everyone stays in the picture and roughly in the same place; nobody stands up, walks away or grows. The empty upper part of the page stays empty. "
         "Every object keeps its size, shape and number. Locked camera: no zoom, no pan, no cut. "
         "Keep the exact line work, faces, clothes, colours and plain background of the drawing. No text, no letters, no new people, animals or objects.")
_one, _last = threading.Lock(), {"t": 0.0}


def tool(s):
    """Where google-flow-browser-mcp is: from the settings, else where vidgen has it."""
    d = s.get("flow_dir") or os.environ.get("FLOW_MCP_DIR") or ""
    if not d and VIDGEN.exists():
        try:
            d = json.loads(VIDGEN.read_text(encoding="utf-8")).get("FLOW_MCP_DIR") or ""
        except (OSError, ValueError):
            d = ""
    return Path(d) if d else None


def status(s):
    d = tool(s)
    if not d or not (d / "src" / "tools" / "generate-video.js").exists():
        return dict(ok=False, text="The Flow tool (google-flow-browser-mcp) wasn't found. Give its folder below.")
    if not shutil.which("node"):
        return dict(ok=False, text="Node.js isn't installed.")
    return dict(ok=True, text=f"Ready, {MODEL}, {CREDITS} credits a clip")


def seconds_for(scene):
    """The shortest clip Flow makes that covers a scene; film.py speeds it up or slows it down a little to fit."""
    return next((n for n in film.LENGTHS if n * 1.25 >= scene), film.LENGTHS[-1])


def clip(s, picture, action, scene, project="", say=lambda t: None, keep=lambda project: None):
    """-> the bytes of an MP4. keep() gets the address of the Flow project, for the next clip. One at a time: two clips at once couldn't be told apart."""
    ready = status(s)
    if not ready["ok"]:
        raise Problem(ready["text"])
    if _one.locked():
        say("Waiting for the clip before this one")
    with _one:
        wait = _last["t"] + random.uniform(*PAUSE) - time.time()
        if _last["t"] and wait > 0:
            say(f"A short pause before the next clip, {wait:.0f} s")
            time.sleep(wait)
        with tempfile.TemporaryDirectory(prefix="reel-flow-") as d:
            job = dict(prompt=RULES.format(action=" ".join(action.split())), start_frame=str(picture), out_dir=str(Path(d) / "out"), model=MODEL,
                       duration=seconds_for(scene), max_credits=CREDITS * 2, project_url=project or None)
            (Path(d) / "job.json").write_text(json.dumps(job), encoding="utf-8")
            desklog.say(f"Flow: {MODEL}, {job['duration']} s, {CREDITS} credits: {action}")
            try:
                got = run(Path(d) / "job.json", tool(s), say)
            finally:
                _last["t"] = time.time()
            keep("" if got.get("code") == "UNKNOWN_UI_CHANGE" else got.get("project_url") or project)   # also after a failure, or every try would leave a new project
            if not got.get("ok"):
                raise Problem(explain(got))
            return Path(got["file"]).read_bytes()


def sheet(path, out, n=16):
    """n frames of a clip, from the first to the last, numbered, in one picture."""
    c = cv2.VideoCapture(str(path))
    total, cells = int(c.get(cv2.CAP_PROP_FRAME_COUNT)), []
    for k in range(n):
        c.set(cv2.CAP_PROP_POS_FRAMES, round(k * (total - 1) / (n - 1)))
        ok, im = c.read()
        im = cv2.resize(im, (270, 480), interpolation=cv2.INTER_AREA) if ok else np.zeros((480, 270, 3), np.uint8)
        cv2.rectangle(im, (0, 0), (269, 479), (150, 150, 150), 1)
        cv2.putText(im, str(k + 1), (10, 32), cv2.FONT_HERSHEY_SIMPLEX, 1, (200, 60, 20), 2, cv2.LINE_AA)
        cells.append(im)
    cv2.imwrite(str(out), np.vstack([np.hstack(cells[k:k + n // 2]) for k in (0, n // 2)]))
    return total / (c.get(cv2.CAP_PROP_FPS) or 24)


def trim(data, scene, look):
    """Flow sometimes lets somebody slide out of the picture near the end. -> (the clip, cut before that; a note for the user).
    look(sheet, frames) -> (how many frames are good, what goes wrong). A clip with too little left for its scene stays whole."""
    n = 16
    with tempfile.TemporaryDirectory(prefix="reel-") as d:
        whole, short = Path(d) / "clip.mp4", Path(d) / "short.mp4"
        whole.write_bytes(data)
        seconds = sheet(whole, Path(d) / "sheet.png", n)
        good, wrong = look(Path(d) / "sheet.png", n)
        if good >= n:
            return data, ""
        keep = max(0, good - 1) / (n - 1) * seconds                    # up to the last good frame
        if keep < 0.75 * min(scene, seconds):
            return data, f"Look at this clip: {wrong} (after {keep:.1f} s). Animate it again?"
        subprocess.run([film.ffmpeg(), "-y", "-loglevel", "error", "-i", str(whole), "-t", f"{keep:.3f}", "-an", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", str(short)], check=True)
        return short.read_bytes(), f"Cut to {keep:.1f} s, because after that: {wrong}"


def run(job, folder, say):
    p = subprocess.Popen([shutil.which("node"), str(HERE / "flow_clip.mjs"), str(job)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         cwd=HERE, env={**os.environ, "FLOW_MCP_DIR": str(folder)})
    timer = threading.Timer(900, p.kill)
    timer.start()
    got, last = None, ""
    try:
        for line in p.stdout:
            line = line.strip()
            last = line or last
            if line.startswith("STEP "):
                say(line[5:])
            elif line.startswith("RESULT "):
                got = json.loads(line[7:])
        p.wait()
    finally:
        timer.cancel()
    return got or dict(ok=False, error="Flow didn't answer: " + last[-200:])


def explain(got):
    code, why = got.get("code"), re.sub(r"\x1b\[\d+m", "", str(got.get("error") or "no reason given")).split("Call log:")[0].strip()
    if code == "GOOGLE_LIMIT_REACHED":
        return f"Google Flow says to slow down: {why}. Wait a few hours before the next clip, so the account isn't blocked."
    return why if code == "SIGN_IN" else "Flow didn't make the clip: " + why[:300]
