"""Serve the Campus Solar Explorer with an "Ask Claude" endpoint (local use only).

    <solar env python> harness/web_server.py                 # http://localhost:8000
    <solar env python> harness/web_server.py --model sonnet --port 8000 --budget 2

Static files come from webapp/ as with `python -m http.server`. POST /api/ask {prompt, vintage, scenario}
runs Claude Code non-interactively (`claude -p`, your Claude login) with only the solar-repo MCP server
(harness/mcp_server.py) attached, and streams progress back as newline-delimited JSON:
    {"kind": "start"}  {"kind": "tool", "name", "detail"}  {"kind": "text", "text"}
    {"kind": "done", "ok", "result", "cost_usd", "turns", "seconds", "selection"}   or   {"kind": "error", "message"}
Claude's portfolio arrives as `selection` (webapp/data/claude_selection.json, written by submit_portfolio).
One request runs at a time. The server listens on 127.0.0.1 only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WEB = ROOT / "webapp"
SCRATCH = HERE / "scratch"
SELECTION = WEB / "data" / "claude_selection.json"
VINTAGES, SCENARIOS = ("2017", "2025"), ("low", "central", "high")
MAX_PROMPT = 4000


def find_claude(explicit: str | None) -> str | None:
    """claude on PATH, else the binary bundled with the VS Code extension (newest)."""
    if explicit:
        return explicit
    if os.environ.get("CLAUDE_BIN"):
        return os.environ["CLAUDE_BIN"]
    found = shutil.which("claude")
    if found:
        return found
    exe = "claude.exe" if os.name == "nt" else "claude"
    hits = glob.glob(str(Path.home() / ".vscode" / "extensions" / "anthropic.claude-code-*" / "resources" / "native-binary" / exe))
    return max(hits, key=os.path.getmtime) if hits else None


def mcp_config() -> Path:
    """Attach only the harness, started with this server's Python (the solar env)."""
    SCRATCH.mkdir(exist_ok=True)
    p = SCRATCH / ".mcp_web.json"
    p.write_text(json.dumps({"mcpServers": {"solar-repo": {
        "command": sys.executable, "args": [str(HERE / "mcp_server.py")]}}}, indent=1))
    return p


def system_prompt(vintage: str, scenario: str) -> str:
    py = Path(sys.executable).as_posix()
    return (
        "You are answering a request typed into the Campus Solar Explorer web page (Texas A&M campus PV). "
        f"Use the solar-repo tools. Unless the request says otherwise, use LiDAR vintage {vintage} and the "
        f"'{scenario}' campus-use scenario. Take every number from the tools. "
        "Always finish by calling submit_portfolio, passing the user's request verbatim as `prompt`; the page "
        "draws that portfolio on its map. If the request is not about planning a portfolio, still submit the "
        "closest sensible portfolio and say what you assumed. "
        f"For analysis the tools do not cover, you may write helper scripts in harness/scratch/ and run them "
        f"with {py}; do not change other files. "
        "Your final reply is shown next to the map: 3-5 plain sentences, no tables or headings - what you "
        "chose, how it compares with the closest slider portfolio, and the main trade-off or caveat."
    )


def allowed_tools() -> list[str]:
    """Harness tools, reading the repo, and writing / running Python scripts in harness/scratch only."""
    # "Bash(<cmd> *)" wildcard form: the older "Bash(<cmd>:*)" never matches a Windows path (the C: drive
    # colon); checked with claude -p. Only this env's Python, only scripts in harness/scratch.
    py, sc = Path(sys.executable).as_posix(), SCRATCH.as_posix()
    return ["mcp__solar-repo", "Read", "Glob", "Grep",
            "Edit(./harness/scratch/**)", "Write(./harness/scratch/**)",
            *(f"Bash({py} {path}*)" for path in ("harness/scratch/", "./harness/scratch/", f"{sc}/"))]


def short(v, n=90) -> str:
    s = v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))
    return s if len(s) <= n else s[: n - 1] + "…"


def events(line: str):
    """claude stream-json line -> page events."""
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        return
    if m.get("type") == "assistant":
        for b in (m.get("message") or {}).get("content", []):
            if b.get("type") == "tool_use":
                name = b.get("name", "").removeprefix("mcp__solar-repo__")
                inp = b.get("input") or {}
                if name == "submit_portfolio":
                    detail = f"{inp.get('title', '')} ({len(inp.get('sites', []))} sites)"
                elif "sites" in inp and isinstance(inp["sites"], list):
                    detail = f"{len(inp['sites'])} sites"
                elif name in ("Write", "Edit", "Read"):
                    detail = Path(inp.get("file_path", "")).name
                elif name == "Bash":
                    detail = short(inp.get("command", ""))
                else:
                    detail = short({k: v for k, v in inp.items() if k != "costs"})
                yield {"kind": "tool", "name": name, "detail": detail}
            elif b.get("type") == "text" and b.get("text", "").strip():
                yield {"kind": "text", "text": b["text"].strip()}
    elif m.get("type") == "result":
        yield {"kind": "result", "ok": not m.get("is_error") and m.get("subtype") == "success",
               "result": m.get("result") or "", "cost_usd": m.get("total_cost_usd"), "turns": m.get("num_turns"),
               "seconds": round((m.get("duration_ms") or 0) / 1000)}


class Handler(SimpleHTTPRequestHandler):
    cfg: argparse.Namespace
    lock = threading.Lock()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        if "/api/" in (self.path or ""):
            super().log_message(fmt, *args)

    def _json(self, code: int, obj: dict):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status":
            return self._json(200, {"claude": bool(self.cfg.claude), "model": self.cfg.model or "Claude Code default",
                                    "busy": self.lock.locked(), "budget_usd": self.cfg.budget})
        return super().do_GET()

    def do_POST(self):
        if self.path != "/api/ask":
            return self._json(404, {"error": "not found"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except json.JSONDecodeError:
            return self._json(400, {"error": "body must be JSON"})
        prompt = str(req.get("prompt", "")).strip()
        vintage, scenario = str(req.get("vintage", "2025")), str(req.get("scenario", "central"))
        if not prompt or len(prompt) > MAX_PROMPT:
            return self._json(400, {"error": f"prompt must be 1-{MAX_PROMPT} characters"})
        if vintage not in VINTAGES or scenario not in SCENARIOS:
            return self._json(400, {"error": "bad vintage or scenario"})
        if not self.cfg.claude:
            return self._json(503, {"error": "Claude Code (claude) not found; pass --claude PATH or set CLAUDE_BIN"})
        if not self.lock.acquire(blocking=False):
            return self._json(409, {"error": "Claude is already working on a request; wait for it or cancel it"})
        try:
            self._run(prompt, vintage, scenario)
        finally:
            self.lock.release()

    def _send(self, obj: dict):
        self.wfile.write((json.dumps(obj) + "\n").encode())
        self.wfile.flush()

    def _run(self, prompt: str, vintage: str, scenario: str):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        cmd = [self.cfg.claude, "-p", "--output-format", "stream-json", "--verbose",
               "--mcp-config", str(mcp_config()), "--strict-mcp-config",
               "--append-system-prompt", system_prompt(vintage, scenario),
               "--max-budget-usd", str(self.cfg.budget), "--allowedTools", *allowed_tools()]
        if self.cfg.model:
            cmd += ["--model", self.cfg.model]
        started = dt.datetime.now().replace(microsecond=0)
        t0 = time.time()
        env = {**os.environ, "PYTHONUTF8": "1"}
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        err: list[str] = []
        threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()
        result = None
        try:
            self._send({"kind": "start", "model": self.cfg.model or "default"})
            proc.stdin.write(prompt)
            proc.stdin.close()
            for line in proc.stdout:
                for ev in events(line):
                    if ev["kind"] == "result":
                        result = ev
                    else:
                        self._send(ev)
            proc.wait()
            selection = None
            if SELECTION.exists():
                rec = json.loads(SELECTION.read_text(encoding="utf-8"))
                if dt.datetime.fromisoformat(rec["created"]) >= started:
                    selection = rec
            if result is None:
                msg = "".join(err).strip() or f"claude exited with code {proc.returncode}"
                self._send({"kind": "error", "message": msg[-1500:]})
            else:
                result["seconds"] = result["seconds"] or round(time.time() - t0)
                self._send({**result, "kind": "done", "selection": selection})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # the page cancelled
        finally:
            if proc.poll() is None:
                proc.kill()
                self.log_message("cancelled: stopped claude")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--model", default=os.environ.get("SOLAR_CLAUDE_MODEL"),
                    help="Claude model for the requests (e.g. sonnet, opus); default: your Claude Code default")
    ap.add_argument("--budget", type=float, default=2.0, help="max USD per request (claude --max-budget-usd)")
    ap.add_argument("--claude", default=None, help="path to the claude executable")
    cfg = ap.parse_args()
    cfg.claude = find_claude(cfg.claude)
    Handler.cfg = cfg
    srv = ThreadingHTTPServer(("127.0.0.1", cfg.port), partial(Handler, directory=str(WEB)))
    print(f"Campus Solar Explorer on http://localhost:{cfg.port}")
    print(f"  Ask Claude: {cfg.claude or 'NOT AVAILABLE - claude not found (pass --claude PATH)'}; "
          f"model {cfg.model or 'Claude Code default'}; budget ${cfg.budget}/request")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
