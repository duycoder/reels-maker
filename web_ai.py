"""Gemini (gemini.google.com) and ChatGPT (chatgpt.com) on the web, driven in a real browser with your own sign-ins. No keys.

Each site has its own browser settings (path, debugging port, profile folder, profile name), so it can use the same
browser profiles as other tools, such as vidgen's. If a browser already listens on a site's port, it is reused with its
sign-ins; otherwise it is started with that profile. Each request opens a new tab, attaches the pictures, sends the
prompt, waits for the answer, saves it and closes the tab. When something goes wrong the tab stays open and a
screenshot goes to browser-shots/.

These pages are not a public API: each step tries several ways, so when a site changes, adjust SITES below.
"""
import base64
import re
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import desklog
from makers import ChatGone, Problem

HERE = Path(__file__).resolve().parent
SHOTS = HERE / "browser-shots"
BROWSERS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome", "/usr/bin/chromium",
]
SITES = {
    "gemini": dict(
        label="Gemini", url="https://gemini.google.com/app", port=9222, login=r"accounts\.google\.com",
        input=['rich-textarea [contenteditable="true"]', 'div.ql-editor[contenteditable="true"]', 'div[contenteditable="true"][role="textbox"]', "textarea"],
        send=r"^(send|gửi)|send message|gửi tin nhắn|gửi lời nhắc", send_sel='button.send-button, button[aria-label*="Send" i]',
        stop=r"^(stop|dừng|ngừng)", stop_sel=None,
        answer="model-response", mine="user-query",
        download=r"full.?size|kích thước đầy đủ|^download|tải.*xuống",
        upload_menu=r"upload file menu|open upload|add files|^upload|tải tệp|thêm tệp|tải lên",
        upload_menu_sel='[data-test-id="upload-file-menu-button"], button.upload-card-button',
        upload_item=r"^upload files?$|^upload from computer|^tải tệp lên|^tải lên tệp",
        upload_item_sel='[data-test-id="local-images-files-uploader-button"], [data-test-id="local-image-file-uploader-button"]',
        preview="uploader-file-preview, [data-test-id*='file-preview'], .file-preview-container img",
        mode_button=r"mode picker|model picker|chọn chế độ|chọn mô hình|^(fast|thinking|pro|nhanh|tư duy|suy luận)\b",
        mode_sel='[data-test-id="bard-mode-menu-button"], button.input-area-switch, bard-mode-switcher button',
    ),
    "chatgpt": dict(
        label="ChatGPT", url="https://chatgpt.com/", port=9223, login=r"auth\.openai\.com|/auth/login", logged_out=r"^(log in|đăng nhập)$",
        input=['div.ProseMirror[contenteditable="true"]', '[contenteditable="true"][role="textbox"]', "#prompt-textarea", "textarea"],
        send=r"^send|send prompt|gửi", send_sel='[data-testid="send-button"], button[aria-label*="Send" i]',
        stop=r"^stop|dừng|ngừng", stop_sel='[data-testid="stop-button"], button[aria-label*="Stop" i]',
        # December 2026: an answer is [data-dil-response]; a drawn picture sits in the generated-image gallery
        answer='[data-dil-response], [data-response-body], [data-turn="assistant"], [data-message-author-role="assistant"]',
        image_answer='[data-testid="generated-image-gallery"], [data-response-body]',
        mine='[data-turn="user"], [data-message-author-role="user"]',
        download=r"download|tải xuống",
        file_input=True,                       # ChatGPT keeps file fields in the page: no menu needed
        file_sel='input[type="file"][aria-label="Attach files"], input[type="file"][aria-label="Attach photos"], input[type="file"]:not([capture]):not([aria-label*="photo" i])',
        preview='[data-testid*="attachment"], [data-testid*="file-thumbnail"], form img',
    ),
}
LOCKS = {k: threading.Lock() for k in SITES}
REFUSED = ("encountering an error", "can i try something else", "something went wrong", "try again later", "i can't create",
           "i can't generate", "i'm unable to", "i can't help with", "unusual activity", "i can't make", "can't do that",
           "violates our content policies", "content policy")


# ---------- the browser of each site ----------
def config(s, site):
    """Settings keys: <site>_browser_path, <site>_cdp_port, <site>_user_data_dir, <site>_profile."""
    try:
        port = int(s.get(f"{site}_cdp_port") or SITES[site]["port"])
    except ValueError:
        port = SITES[site]["port"]
    return dict(port=port, path=s.get(f"{site}_browser_path", ""), data=s.get(f"{site}_user_data_dir") or str(HERE / f"browser-profile-{site}"),
                profile=s.get(f"{site}_profile", ""))


def alive(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2):
            return True
    except OSError:
        return False


def find_browser(path):
    for p in [path] + BROWSERS:
        if p and Path(p).exists():
            return p
    raise Problem("No Chrome, Edge or Brave found. Put the browser's path in Settings.")


def status(s, site):
    try:
        import playwright  # noqa: F401
    except ImportError:
        return dict(ok=False, text="A part is missing. Run restart.bat.")
    c = config(s, site)
    where = f"port {c['port']}, profile {Path(c['data']).name}" + (f" › {c['profile']}" if c["profile"] else "")
    if alive(c["port"]):
        return dict(ok=True, text=f"Browser is open ({where}). Make sure you're signed in to {SITES[site]['label']} in it.")
    try:
        find_browser(c["path"])
    except Problem as e:
        return dict(ok=False, text=str(e))
    return dict(ok=True, text=f"The browser opens when it's needed ({where}).")


def ensure_browser(s, site, urls=()):
    c = config(s, site)
    if alive(c["port"]):
        desklog.say(f"{SITES[site]['label']}: using the browser already open on port {c['port']}")
        return "reused"
    desklog.say(f"{SITES[site]['label']}: starting its browser on port {c['port']}, profile {c['data']}")
    Path(c["data"]).mkdir(parents=True, exist_ok=True)
    args = [find_browser(c["path"]), f"--remote-debugging-port={c['port']}", f"--user-data-dir={c['data']}", *([f"--profile-directory={c['profile']}"] if c["profile"] else []),
            "--no-first-run", "--no-default-browser-check", "--disable-blink-features=AutomationControlled", "--window-size=1400,1000", *urls]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:      # break away from this app's job, so the browser stays open when the app restarts
        subprocess.Popen(args, creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        subprocess.Popen(args, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    for _ in range(30):
        if alive(c["port"]):
            return "started"
        time.sleep(1)
    raise Problem(f"The browser for {SITES[site]['label']} didn't open its port {c['port']}. Close every window that uses that browser profile "
                  "(also in the tray, and Edge's Startup Boost) and try again.")


def open_signin(s, site):
    """Show the site in its browser so the person can sign in once."""
    from playwright.sync_api import sync_playwright
    with LOCKS[site]:
        if ensure_browser(s, site, [SITES[site]["url"]]) == "reused":
            with sync_playwright() as pw:
                b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{config(s, site)['port']}")
                page = (b.contexts[0] if b.contexts else b.new_context()).new_page()
                page.goto(SITES[site]["url"], wait_until="domcontentloaded")
                page.bring_to_front()


# ---------- page helpers ----------
def _shot(page, step):
    try:
        SHOTS.mkdir(exist_ok=True)
        f = SHOTS / f"{int(time.time())}-{step}.png"
        page.screenshot(path=str(f))
        return f
    except Exception:  # noqa: BLE001
        return None


def _fail(page, step, text, blocked=False):
    f = _shot(page, step)
    raise Problem(text + (f" (screenshot: {f})" if f else ""), blocked=blocked)


def _find(page, pattern, selector=None, scope=None, kinds='button, [role="button"], [role="menuitem"], [role="menuitemradio"], a[download]'):
    scope = scope or page
    if selector:
        loc = scope.locator(selector)
        for k in range(loc.count()):
            if loc.nth(k).is_visible():
                return loc.nth(k)
    rx = re.compile(pattern, re.I)
    loc = scope.locator(kinds)
    for k in range(min(loc.count(), 300)):
        b = loc.nth(k)
        try:
            if not b.is_visible():
                continue
            label = [b.get_attribute("aria-label"), b.get_attribute("mattooltip"), b.get_attribute("data-tooltip"), re.sub(r"\s+", " ", b.inner_text() or "").strip()[:120]]
            if any(x and rx.search(x.strip()) for x in label):
                return b
        except Exception:  # noqa: BLE001
            continue
    return None


def _busy(page, site):
    return _find(page, site["stop"], site.get("stop_sel")) is not None


def _text(page, site, n=300):
    """The last answer. If it has a code block, the longest one, word for word."""
    try:
        return page.evaluate("""([sel, n]) => { const r = [...document.querySelectorAll(sel)].pop(); if (!r) return '';
            const codes = [...r.querySelectorAll('pre code, pre, code-block code, [data-chatgpt-copy-code]')]
                .map(c => (c.getAttribute('data-chatgpt-copy-code') || c.innerText || '').trim()).filter(t => t.length > 50);
            return (codes.length ? codes.sort((a, b) => b.length - a.length)[0] : (r.innerText || '').trim()).slice(0, n); }""", [site["answer"], n])
    except Exception:  # noqa: BLE001
        return ""


MENU_ITEMS = 'button, [role="menuitem"], [role="menuitemradio"], [role="option"], mat-option'
LEVEL_MENU = r"cấp độ tư duy|thinking level|^thinking$|mức suy luận"


def _menu_item(page, word):
    """An item of the open menu that names `word` anywhere in it ("Trợ giúp hằng ngày / Helium / Mới")."""
    rx = rf"(^|\s){re.escape(word)}(\s|$)"
    overlay = page.locator(".cdk-overlay-container")              # older menus live in the overlay, newer ones (gem-menu-item) in the page
    return (_find(page, rx, scope=overlay, kinds=MENU_ITEMS) if overlay.count() else None) or _find(page, rx, kinds=MENU_ITEMS)


def _pick_mode(page, site, mode, log):
    """Choose the model in Gemini's menu: "Helium", or a model and a thinking level, "Neon Cao". Not fatal: Gemini still answers."""
    if not mode.strip() or not site.get("mode_button"):
        return
    model, _, level = mode.strip().partition(" ")
    btn = _find(page, site["mode_button"], site["mode_sel"])
    if not btn:
        return log(f"Couldn't find {site['label']}'s model menu, so it uses its default model instead of {mode}.")
    shown = " ".join((btn.inner_text() or "").split())
    if shown.lower() == mode.strip().lower() or (not level and shown.lower().startswith(model.lower())):
        return
    btn.click()
    page.wait_for_timeout(800)
    item = _menu_item(page, model)
    if not item:
        page.keyboard.press("Escape")
        return log(f"{site['label']}'s model menu has no {model} for this account, so it uses {shown or 'its default'}.")
    item.click()
    page.wait_for_timeout(700)
    if not level:
        now = " ".join((btn.inner_text() or "").split())
        if not now.lower().startswith(model.lower()):
            page.keyboard.press("Escape")
            log(f"Chose {model} in {site['label']}'s menu, but it still shows {now or 'another model'}.")
        return
    if not _find(page, LEVEL_MENU, kinds=MENU_ITEMS):
        btn.click()                         # the menu closed after choosing the model: open it again for the level
        page.wait_for_timeout(800)
    sub = _find(page, LEVEL_MENU, kinds=MENU_ITEMS)
    if sub:
        sub.hover()
        sub.click()
        page.wait_for_timeout(700)
        pick = _menu_item(page, level)
        if pick:
            pick.click()
            page.wait_for_timeout(500)
            page.keyboard.press("Escape")
            return
    page.keyboard.press("Escape")
    log(f"Couldn't choose the thinking level {level} in {site['label']}'s menu, so it uses its default level.")


def _attach(page, site, files, box, log):
    if not files:
        return
    files = [str(f) for f in files]

    def by_field():
        inp = page.locator(site.get("file_sel", 'input[type="file"]'))       # never the camera field
        if inp.count():
            inp.first.set_input_files(files)
            return True
        return False

    done = site.get("file_input") and by_field()
    if not done and site.get("upload_menu"):
        menu = _find(page, site["upload_menu"], site["upload_menu_sel"])
        if menu:
            menu.click()
            page.wait_for_timeout(800)
            item = _find(page, site["upload_item"], site["upload_item_sel"])
            if item:
                try:
                    with page.expect_file_chooser(timeout=8000) as fc:
                        item.click()
                    fc.value.set_files(files)
                    done = True
                except Exception:  # noqa: BLE001
                    pass
            page.keyboard.press("Escape")
    if not done:
        done = by_field()
    if not done:      # last try: drop the files on the text box, as a person would
        data = [dict(name=Path(f).name, b64=base64.b64encode(Path(f).read_bytes()).decode()) for f in files]
        box.evaluate("""(box, files) => { const dt = new DataTransfer();
            for (const f of files) { const b = Uint8Array.from(atob(f.b64), c => c.charCodeAt(0)); dt.items.add(new File([b], f.name, {type: 'image/png'})); }
            for (const t of ['dragenter', 'dragover', 'drop']) box.dispatchEvent(new DragEvent(t, {bubbles: true, cancelable: true, dataTransfer: dt})); }""", data)
    for _ in range(20):              # the previews show up; the send button waits for the upload to finish
        if page.locator(site["preview"]).count() >= len(files):
            break
        page.wait_for_timeout(500)
    else:
        log(f"Couldn't see the {len(files)} attached pictures in {site['label']}. It may answer without some of them.")
    page.wait_for_timeout(1000)


def _answers(page, site):
    """How many answers the page shows, and the last one: to tell a new answer from an old one in a chat that goes on."""
    return page.locator(site["answer"]).count(), _text(page, site, 60000)


def _open(ctx, s, name, files, text, log, chat_url=""):
    """Open the site (or go on in the chat at chat_url), attach the files and send the text."""
    site = SITES[name]
    page = ctx.new_page()
    caught = []
    page.on("response", lambda r: caught.append((r.url, r)) if r.request.resource_type in ("image", "fetch", "xhr") and r.ok
            and "image" in (r.headers.get("content-type") or "") else None)
    desklog.say(f"{site['label']}: " + (f"going on in the same chat, {chat_url}" if chat_url else f"opening {site['url']} in a new tab"))
    page.goto(chat_url or site["url"], wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    signin = f"You're not signed in to {site['label']}. Press 'Open {site['label']} to sign in' in Settings, sign in in that window, and try again."
    if re.search(site["login"], page.url) or (site.get("logged_out") and _find(page, site["logged_out"])):
        _fail(page, f"{name}-signin", signin)
    box = None
    for sel in site["input"]:
        try:
            page.locator(sel).first.wait_for(state="visible", timeout=8000 if box is None else 1000)
            box = page.locator(sel).first
            break
        except Exception:  # noqa: BLE001
            continue
    if box is None:
        _fail(page, f"{name}-input", f"Couldn't find {site['label']}'s text box. " + signin)
    if chat_url:                          # a deleted chat, or one of another account, lands on the home page
        for _ in range(40):
            if chat_url.split("/c/")[-1] not in page.url or page.locator(site["answer"]).count():
                break
            page.wait_for_timeout(500)
        if chat_url.split("/c/")[-1] not in page.url or not page.locator(site["answer"]).count():
            page.close()
            raise ChatGone(f"{site['label']} can't open the earlier chat any more.")
        page.wait_for_timeout(1500)       # the rest of the chat appears
    if name == "gemini":
        _pick_mode(page, site, s.get("web_mode", "Pro"), log)
    if files:
        desklog.say(f"{site['label']}: attaching {', '.join(Path(f).name for f in files)}")
    _attach(page, site, files, box, log)
    before = page.evaluate("() => [...document.images].map(i => i.currentSrc || i.src)")
    old = _answers(page, site)
    box.click()
    page.keyboard.insert_text(text)
    page.wait_for_timeout(800)
    for _ in range(120):          # the button stays off while pictures upload
        b = _find(page, site["send"], site["send_sel"])
        if b and b.is_enabled() and b.get_attribute("aria-disabled") != "true":
            b.click()
            break
        page.wait_for_timeout(500)
    else:
        page.keyboard.press("Enter")
    desklog.say(f"{site['label']}: prompt sent, {len(text)} characters")
    return page, caught, before, old


def _images(page, site, before):
    """Big new pictures in the answers, never the ones we attached."""
    return page.evaluate("""([sel, mine, before]) => {
        const seen = new Set(before), out = [], uniq = new Set();
        const scopes = [...document.querySelectorAll(sel)];
        for (const im of (scopes.length ? scopes : [document.body]).flatMap(s => [...s.querySelectorAll('img')])) {
          const src = im.currentSrc || im.src;
          if (!src || seen.has(src) || uniq.has(src) || im.closest(mine) || !im.complete || im.naturalWidth < 400 || im.naturalHeight < 250) continue;
          uniq.add(src); out.push({src, w: im.naturalWidth, h: im.naturalHeight});
        }
        return out; }""", [site.get("image_answer", site["answer"]), site["mine"], before])


def _save(page, ctx, site, src, caught):
    """The image bytes: the site's own download button, then the full-size address, then what the tab already received."""
    try:
        img = page.locator(f'img[src="{src}"]').first
        img.scroll_into_view_if_needed()
        img.hover()
        page.wait_for_timeout(700)
        resp = page.locator(site["answer"], has=img).last
        btn = _find(page, site["download"], scope=resp if resp.count() else page)
        if btn:
            with page.expect_download(timeout=90000) as dl:
                btn.click()
            data = Path(dl.value.path()).read_bytes()
            if len(data) > 5000:
                return data
    except Exception:  # noqa: BLE001
        pass
    if src.startswith("http"):
        for u in ([re.sub(r"=s\d+[^/]*$", "=s0", src)] if re.search(r"=s\d+[^/]*$", src) else []) + [src]:
            try:
                r = ctx.request.get(u, headers={"Referer": page.url})
                if r.ok and len(r.body()) > 5000:
                    return r.body()
            except Exception:  # noqa: BLE001
                pass
    key = src.split("=s")[0].split("?")[0]
    for u, r in reversed(caught):
        if u.split("=s")[0].split("?")[0] == key:
            try:
                if len(r.body()) > 5000:
                    return r.body()
            except Exception:  # noqa: BLE001
                pass
    if src.startswith(("blob:", "data:")):
        return base64.b64decode(page.evaluate("""async u => { const b = await (await fetch(u)).blob();
            return await new Promise(r => { const f = new FileReader(); f.onload = () => r(String(f.result).split(',')[1]); f.readAsDataURL(b); }); }""", src))
    return page.locator(f'img[src="{src}"]').first.screenshot()


def _session(s, site, work):
    from playwright.sync_api import sync_playwright
    with LOCKS[site]:
        ensure_browser(s, site)
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{config(s, site)['port']}")
            return work(browser.contexts[0] if browser.contexts else browser.new_context())


# ---------- what the app asks for ----------
def image(site, prompt, files, s, log=lambda t: None, timeout=420, shape=9 / 16):
    """One picture from the site, made from the prompt and the attached pictures. Returns the image bytes."""
    st = SITES[site]

    def work(ctx):
        page, caught, before, _ = _open(ctx, s, site, files, prompt, log)
        log(f"{st['label']} is drawing")
        start, imgs, steady, last, idle = time.time(), [], None, -1, None
        while time.time() - start < timeout:
            page.wait_for_timeout(2500)
            imgs, busy = _images(page, st, before), _busy(page, st)
            if not imgs and not busy and time.time() - start > 8:
                said = _text(page, st)
                if any(e in said.lower() for e in REFUSED):
                    _fail(page, f"{site}-refused", f'{st["label"]} wouldn\'t draw this one. It said: "{said[:180]}"', blocked=True)
            if imgs and not busy:
                steady = (steady or time.time()) if len(imgs) == last else None
                if steady and time.time() - steady > 4:
                    break
            last = len(imgs)
            if not imgs and not busy and time.time() - start > 25:          # answered with words only
                idle = idle or time.time()
                if time.time() - idle > 30:
                    break
            else:
                idle = None
        if not imgs:
            said = _text(page, st)
            _fail(page, f"{site}-noimage", f"{st['label']} didn't make a picture" + (f'. It said: "{said[:180]}"' if said else f" in {timeout // 60} minutes") + ".", blocked=bool(said))
        best = max(imgs, key=lambda m: (-abs(m["w"] / m["h"] - shape), m["w"] * m["h"]))
        desklog.say(f"{st['label']}: picture ready after {time.time() - start:.0f} s, saving it")
        data = _save(page, ctx, st, best["src"], caught)
        desklog.say(f"{st['label']}: got {len(data) / 1024:.0f} KB")
        page.close()
        return data
    return _session(s, site, work)


def ask(site, prompt, files, s, log=lambda t: None, timeout=900, chat=None):
    """A text answer from the site. If the answer has a code block, that block.
    chat: a dict. With a "url" the question goes into that chat (ChatGone if it no longer exists); afterwards "url" is the chat used."""
    st = SITES[site]

    def work(ctx):
        page, _, _, old = _open(ctx, s, site, files, prompt, log, (chat or {}).get("url", ""))
        log(f"{st['label']} is answering")
        start, last, steady = time.time(), "", None
        size, moved = 0, time.time()
        while time.time() - start < timeout:
            page.wait_for_timeout(2500)
            shown, busy = _answers(page, st), _busy(page, st)
            txt = shown[1] if shown[0] > old[0] or shown[1] != old[1] else ""          # not the answer that was already there
            now = page.evaluate("() => document.body.innerText.length")         # thinking, searching, writing: the page keeps changing
            if now != size:
                size, moved = now, time.time()
            if txt and not busy and len(txt) < 400 and any(e in txt.lower() for e in REFUSED):
                _fail(page, f"{site}-error", f'{st["label"]} answered with an error: "{txt[:160]}". Try again in a few minutes.')
            if txt and not busy and txt == last:
                steady = steady or time.time()
                if time.time() - steady > 5:
                    break
            else:
                steady = None
            if not txt and not busy and time.time() - moved > 180:
                _fail(page, f"{site}-noanswer", f"{st['label']}'s page stopped changing for 3 minutes without an answer the app can read "
                      "(not signed in, out of messages, a pop-up in the way, or the page changed).")
            last = txt
        if not last:
            _fail(page, f"{site}-noanswer", f"{st['label']} didn't answer.")
        desklog.say(f"{st['label']}: answered, {len(last)} characters in {time.time() - start:.0f} s")
        if chat is not None:
            chat["url"] = page.url if "/c/" in page.url else ""
        page.close()
        return re.sub(r"^\s*(gemini|chatgpt)\s+(said|đã nói)\s*:?\s*", "", last, flags=re.I)
    return _session(s, site, work)
