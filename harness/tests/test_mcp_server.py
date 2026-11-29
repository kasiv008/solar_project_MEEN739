"""End-to-end: launch harness/mcp_server.py over stdio (as Claude Code does) and call every tool."""
import json
import os
import sys
from pathlib import Path

import anyio
import pytest
from mcp import Client
from mcp.client.client import StdioServerParameters

SERVER = Path(__file__).resolve().parents[1] / "mcp_server.py"


def data(res):
    assert not res.is_error, res.content
    if res.structured_content is not None:
        return res.structured_content.get("result", res.structured_content)
    return json.loads(res.content[0].text)


def test_stdio_roundtrip(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)],
                                   env={**os.environ, "SOLAR_HARNESS_OUT": str(tmp_path)})

    async def go():
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {"campus_context", "query_sites", "get_site", "run_strategy",
                             "evaluate_portfolio", "submit_portfolio"}

            ctx = data(await c.call_tool("campus_context", {"vintage": "2025"}))
            assert ctx["campus_use_gwh_fy2026"]["central"] == 650.0

            q = data(await c.call_tool("query_sites", {"land": ["parking"], "sort_by": "mwh_yr",
                                                       "descending": True, "limit": 3}))
            assert len(q["rows"]) == 3 and q["rows"][0]["mwh_yr"] >= q["rows"][1]["mwh_yr"]
            assert all(r["land"] == "parking" for r in q["rows"])

            top = q["rows"][0]
            near = data(await c.call_tool("query_sites", {"near_x_m": top["x_m"], "near_y_m": top["y_m"],
                                                          "within_m": 400, "limit": 500}))
            assert top["site_id"] in {r["site_id"] for r in near["rows"]}
            assert all(((r["x_m"] - top["x_m"]) ** 2 + (r["y_m"] - top["y_m"]) ** 2) ** 0.5 <= 401 for r in near["rows"])
            assert 1 < near["total"] < 408

            site = data(await c.call_tool("get_site", {"site_id": top["site_id"]}))
            assert site["options"] and "capex_parts_kusd" in site["options"][0]

            b = data(await c.call_tool("run_strategy", {"strategy": "cost", "target_pct": 10}))
            assert b["summary"]["sites"] == 4 and b["summary"]["capex_musd"] == pytest.approx(59.10, abs=0.01)

            picks = [{k: r[k] for k in ("site_id", "design", "frac")} for r in b["sites"]]
            ev = data(await c.call_tool("evaluate_portfolio", {"sites": picks}))
            assert ev["summary"] == b["summary"]

            bad = await c.call_tool("evaluate_portfolio", {"sites": [{"site_id": "NOPE"}]})
            assert bad.is_error and "unknown site_id" in bad.content[0].text

            sub = data(await c.call_tool("submit_portfolio", {"title": "test", "rationale": "r", "sites": picks,
                                                              "prompt": "cheapest 10 %"}))
            saved = json.loads((tmp_path / "claude_selection.json").read_text())
            assert saved["summary"] == sub["summary"] and saved["prompt"] == "cheapest 10 %"
            assert len(list((tmp_path / "claude_history").glob("*.json"))) == 1

    anyio.run(go)
