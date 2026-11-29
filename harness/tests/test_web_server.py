"""harness/web_server.py without calling Claude: stream parsing, permission rules, HTTP endpoints."""
import json
import sys
import threading
import urllib.error
import urllib.request
from argparse import Namespace
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import web_server as w  # noqa: E402


def test_events_from_claude_stream():
    tool = {"type": "assistant", "message": {"content": [
        {"type": "text", "text": " Looking at roofs. "},
        {"type": "tool_use", "name": "mcp__solar-repo__run_strategy", "input": {"strategy": "cost", "target_pct": 5}},
        {"type": "tool_use", "name": "mcp__solar-repo__submit_portfolio", "input": {"title": "T", "sites": [{}, {}]}}]}}
    ev = list(w.events(json.dumps(tool)))
    assert ev[0] == {"kind": "text", "text": "Looking at roofs."}
    assert ev[1]["name"] == "run_strategy" and '"target_pct":5' in ev[1]["detail"]
    assert ev[2] == {"kind": "tool", "name": "submit_portfolio", "detail": "T (2 sites)"}
    res = {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "total_cost_usd": 0.5,
           "num_turns": 3, "duration_ms": 4200}
    assert list(w.events(json.dumps(res))) == [{"kind": "result", "ok": True, "result": "ok", "cost_usd": 0.5,
                                                 "turns": 3, "seconds": 4}]
    assert list(w.events("not json")) == []


def test_permission_rules():
    rules = w.allowed_tools()
    assert "mcp__solar-repo" in rules
    bash = [r for r in rules if r.startswith("Bash(")]
    assert bash and all(r.endswith("*)") and ":*" not in r for r in bash)   # ':*' never matches C:/ paths
    assert all(Path(sys.executable).as_posix() in r and "harness/scratch/" in r for r in bash)
    assert not any(r in ("Bash", "Write", "Edit") for r in rules)            # no unrestricted shell or writes


@pytest.fixture()
def server():
    w.Handler.cfg = Namespace(claude=None, model="sonnet", budget=2.0)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(w.Handler, directory=str(w.WEB)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http(server):
    with urllib.request.urlopen(server + "/api/status") as r:
        assert json.loads(r.read()) == {"claude": False, "model": "sonnet", "busy": False, "budget_usd": 2.0}
    with urllib.request.urlopen(server + "/") as r:
        assert b"Ask Claude" in r.read() and r.headers["Cache-Control"] == "no-store"
    assert post(server + "/api/ask", {"prompt": ""})[0] == 400
    assert post(server + "/api/ask", {"prompt": "x" * 4001})[0] == 400
    assert post(server + "/api/ask", {"prompt": "hi", "vintage": "1999"})[0] == 400
    code, body = post(server + "/api/ask", {"prompt": "hi"})
    assert code == 503 and "not found" in body["error"]      # no claude configured in this fixture
