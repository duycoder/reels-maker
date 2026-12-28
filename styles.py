"""The art style library. Each style is a folder in styles/ holding style.json and up to six sample pictures."""
import json
import os
import re
import shutil
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("REEL_STYLES", HERE / "styles"))
MAX_SAMPLES = 6
INK_NOTES = ("Say which one thing is the big solid black shape in each picture (a coat, a suit, the cat, a table).\n"
             "Pictures are black, grey and cream. Only the last one has colour: name three simple colour spots, usually with a yellow sun in the top right.")


def _write(path, text):
    tmp = Path(str(path) + ".new")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _ok(sid):
    return bool(re.fullmatch(r"[a-z0-9-]{1,60}", sid or "")) and (ROOT / sid / "style.json").exists()


def seed(old_text=""):
    """The first start makes the library from the original ink style (and a style text that was changed in the old Settings)."""
    if ROOT.exists() and any(ROOT.glob("*/style.json")):
        return
    d = ROOT / "ink-cartoon"
    d.mkdir(parents=True, exist_ok=True)
    if (HERE / "style" / "ink-sample.png").exists():
        shutil.copy(HERE / "style" / "ink-sample.png", d / "sample-1.png")
    text = old_text.strip() or (HERE / "style" / "style.txt").read_text(encoding="utf-8")
    _write(d / "style.json", json.dumps(dict(id="ink-cartoon", name="Ink gag cartoon", prompt=text, notes=INK_NOTES, colour_last=True, made=0), ensure_ascii=False, indent=1))


def get(sid):
    if not _ok(sid):
        raise KeyError(sid)
    return json.loads((ROOT / sid / "style.json").read_text(encoding="utf-8"))


def samples(sid):
    return sorted((ROOT / sid).glob("sample-*.png"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)) if _ok(sid) else []


def public(s):
    return dict(s, samples=[p.name for p in samples(s["id"])])


def everything():
    out = [json.loads(p.read_text(encoding="utf-8")) for p in ROOT.glob("*/style.json")] if ROOT.exists() else []
    return sorted(out, key=lambda s: (s.get("made", 0), s["name"]))


def default_id():
    s = everything()
    return s[0]["id"] if s else ""


def create(name, prompt="", notes="", colour_last=False):
    base = re.sub(r"[^a-z0-9]+", "-", (name or "style").lower()).strip("-")[:40].strip("-") or "style"
    sid, n = base, 2
    while (ROOT / sid).exists():
        sid, n = f"{base}-{n}", n + 1
    (ROOT / sid).mkdir(parents=True)
    s = dict(id=sid, name=(name or "New style").strip(), prompt=prompt, notes=notes, colour_last=bool(colour_last), made=time.time())
    _write(ROOT / sid / "style.json", json.dumps(s, ensure_ascii=False, indent=1))
    return s


def update(sid, **fields):
    s = get(sid)
    for k in ("name", "prompt", "notes"):
        if k in fields and fields[k] is not None:
            s[k] = str(fields[k]).strip()
    if "colour_last" in fields and fields["colour_last"] is not None:
        s["colour_last"] = bool(fields["colour_last"])
    _write(ROOT / sid / "style.json", json.dumps(s, ensure_ascii=False, indent=1))
    return s


def delete(sid):
    get(sid)
    shutil.rmtree(ROOT / sid)


def add_sample(sid, png):
    """png: the picture already converted to PNG bytes."""
    get(sid)
    have = samples(sid)
    if len(have) >= MAX_SAMPLES:
        raise ValueError(f"A style can have {MAX_SAMPLES} samples. Remove one first.")
    n = max([int(re.sub(r"\D", "", p.stem) or 0) for p in have] + [0]) + 1
    (ROOT / sid / f"sample-{n}.png").write_bytes(png)


def sample_path(sid, name):
    p = ROOT / sid / name
    if not _ok(sid) or not re.fullmatch(r"sample-\d+\.png", name) or not p.exists():
        raise KeyError(name)
    return p
