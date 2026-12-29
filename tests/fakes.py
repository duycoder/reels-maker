"""Stand-ins for Codex and Google, so the whole app can be tested without accounts."""
import base64, http.server, json, os, stat, sys, textwrap
from pathlib import Path

REFUSE_ONCE = {"done": False}


def gemini(port, pictures):
    class H(http.server.BaseHTTPRequestHandler):
        seen = []

        def log_message(self, *a): pass

        def send(self, code, d):
            b = json.dumps(d).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if self.headers.get("x-goog-api-key") != "good-key":
                return self.send(400, {"error": {"message": "API key not valid. Please pass a valid API key."}})
            self.send(200, {"models": [{"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]}, {"name": "models/gemini-9-flash-image", "supportedGenerationMethods": ["generateContent"]},
                                       {"name": "models/gemini-3.1-flash-image", "supportedGenerationMethods": ["generateContent"]}]})

        def do_POST(self):
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            parts = b["contents"][0]["parts"]
            H.seen.append((self.path, len(parts) - 1, b["generationConfig"]))
            if "imageConfig" in b["generationConfig"]:
                return self.send(400, {"error": {"message": "Unknown name \"imageConfig\""}})
            if "bus seat" in parts[0]["text"] and not REFUSE_ONCE["done"]:
                REFUSE_ONCE["done"] = True
                return self.send(200, {"candidates": [{"finishReason": "PROHIBITED_CONTENT"}]})
            n = (len(H.seen) % 9) + 1
            self.send(200, {"candidates": [{"content": {"parts": [{"text": "Here"}, {"inlineData": {"mimeType": "image/png", "data": base64.b64encode((pictures / f"{n}.png").read_bytes()).decode()}}]}, "finishReason": "STOP"}]})
    s = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    s.handler = H
    return s


def runnable(p):
    """On Windows a script runs through a .cmd next to it."""
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    if os.name != "nt":
        return p
    cmd = p.with_suffix(".cmd")
    cmd.write_text(f'@"{sys.executable}" "{p}" %*\n', encoding="utf-8")
    return cmd


def codex(where, picture):
    """An executable that behaves like `codex`, including not knowing a newer flag."""
    p = Path(where) / "codex"
    p.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys, json, os, shutil, pathlib
        a = sys.argv[1:]
        if a[:2] == ["login", "status"]: print("Logged in using ChatGPT"); sys.exit(0)
        if "--web-search" in a: print("error: unexpected argument '--web-search' found", file=sys.stderr); sys.exit(2)
        text = sys.stdin.read()
        print(json.dumps(dict(type="thread.started", thread_id="t-1")))
        if "--output-schema" in a:
            shape = json.load(open(a[a.index("--output-schema") + 1]))
            if "lines" in shape["properties"]:
                assert "THE QUOTE" in text
                note = "changed" if "COMMENT ON IT" in text else "new"
                L = [dict(text=f"Line {{k}} is {{note}}.", picture=f"A man and a cat, scene {{k}}.", motion="breathe", mood="playful", sound="none") for k in range(1, 10)]
                out = dict(title="A test story", idea="It says something.", characters="A man.", credit="", post="Post", lines=L, checks=[dict(claim="X", verdict="unsure", note="Could not confirm.", url="")])
            elif "directions" in shape["properties"]:
                assert "DIRECTIONS FIRST" in text and "THE QUOTE" in text
                out = dict(claim="It works.", directions=[dict(title=f"Idea {{k}}", premise=f"Premise {{k}}.", twist="Twist.", vi_title=f"Ý {{k}}", vi_premise=f"Tóm tắt {{k}}.", vi_twist="Bất ngờ.") for k in range(1, 5)])
            elif "criteria" in shape["properties"]:
                assert "Judge it; do not rewrite it" in text
                out = dict(score=6, summary="The turn has no cause.", criteria=[dict(name="turn", ok=False, note="Line 7 has no cause.")], problems=[dict(line=7, problem="Why?", fix="Show it.")])
            else: out = dict(picture="A completely different scene on a train.")
            open(a[a.index("-o") + 1], "w").write(json.dumps(out))
        else:
            d = pathlib.Path(os.environ["CODEX_HOME"]) / "generated_images" / "t-1"; d.mkdir(parents=True, exist_ok=True)
            assert all(pathlib.Path(a[i + 1]).exists() for i, x in enumerate(a) if x == "--image")
            shutil.copy({str(picture)!r}, d / "ig_1.png")
        """), encoding="utf-8")
    return runnable(p)


def claude(where):
    """An executable that behaves like `claude -p`: checks the brief, says what it does, writes the acting of its scenes."""
    p = Path(where) / "claude"
    p.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys, json, pathlib, re
        if "--version" in sys.argv: print("9.9 (Claude Code)"); sys.exit(0)
        prompt = sys.stdin.read()
        assert "brief.json" in prompt and "puppet.py" in prompt and "{{" + "guide}}" not in prompt and '"outline"' in prompt
        b = json.load(open("brief.json", encoding="utf-8"))
        assert b["scenes"] and all(pathlib.Path(s["look"]).exists() and s["words"] for s in b["scenes"])
        print(json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read", input=dict(file_path="brief.json"))]))))
        part = dict(name="all", outline=[[200, 900], [880, 900], [880, 1500], [200, 1500]], pivot=[540, 1500], sway=[dict(turn=5, every=1)])
        mine = re.search(r"Do only scenes? ([0-9, ]+)", prompt).group(1).split(", ")
        assert len(mine) == 3, mine
        for n in mine:
            json.dump(dict(parts=[dict(part, on="nobody") if n == "2" else part]), open(f"acting/{{n}}.json", "w"))
        print(json.dumps(dict(type="result", subtype="success", is_error=False, result="ready")))
        """), encoding="utf-8")
    return runnable(p)
