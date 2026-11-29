"""solar-repo: MCP server that lets Claude plan campus PV portfolios on this repo's data.

Run by an MCP client over stdio (see .mcp.json at the repo root):
    <solar env python> harness/mcp_server.py

Every number comes from harness/solar_model.py, a port of the web page's model (webapp/model.js), so a
portfolio Claude submits shows the same energy, cost and grid figures on the page. submit_portfolio writes
webapp/data/claude_selection.json, which the web app draws like a slider portfolio.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
import solar_model as sm  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

Vintage = Literal["2017", "2025"]
Land = Literal["roof", "garage top", "parking", "open land"]
Strategy = Literal["land", "cost", "optimal"]
Scenario = Literal["low", "central", "high"]
SortKey = Literal["mwh_yr", "kwdc", "lcoe_c_kwh", "lcoe_with_land_c_kwh", "kwh_per_m2", "usd_per_w",
                  "capex_kusd", "area_m2", "height_m", "age_yr", "dist_substation_m"]

OUT = Path(os.environ.get("SOLAR_HARNESS_OUT", sm.DATA))  # tests point this elsewhere
SELECTION = OUT / "claude_selection.json"
HISTORY = OUT / "claude_history"
SCRATCH = Path(__file__).resolve().parent / "scratch"

INSTRUCTIONS = f"""\
Plan rooftop / parking-canopy / open-land solar portfolios for the Texas A&M main campus from the repo's
site inventory (LiDAR-measured roofs, parking lots, open-land tracts; PySAM energy; cost model v2).

Workflow:
1. campus_context: campus use, targets, cost assumptions, site counts, design names, data paths.
2. run_strategy: the web page's slider portfolios (least land / least cost / optimal) as baselines.
3. query_sites / get_site: explore candidates with your own filters and sort orders.
4. evaluate_portfolio: score any set of (site_id, design, frac) - iterate until it meets the request.
5. submit_portfolio: the final answer; the web app draws it like a slider portfolio.

Rules: take every number (energy, cost, LCOE, export) from these tools - do not compute them yourself.
One design per site; frac < 1 builds part of a site (use it to land exactly on a target).
If the request needs analysis these tools do not cover (e.g. clustering, distances, custom ranking), you
may write a helper script in {SCRATCH} and run it with {sys.executable}; read the data from the paths in
campus_context, then score the result with evaluate_portfolio. Do not modify files outside {SCRATCH}.
"""

server = MCPServer("solar-repo", instructions=INSTRUCTIONS, version="0.1.0")


class SitePick(BaseModel):
    site_id: str = Field(description="site id, e.g. R0002 (roof), G..., P... (parking), O0001 (open land)")
    design: str | None = Field(None, description="design name from the site's options; omit for its highest-energy design")
    frac: float = Field(1.0, gt=0, le=1, description="share of the site built (1 = all)")


class CostOverrides(BaseModel):
    usd_per_wdc: dict[str, float] = Field(default_factory=dict, description="base $/Wdc by cost key (roof, roof_east_west, carport, garage_canopy, ground_fixed, ground_tracker)")
    om_usd_per_kwdc_yr: dict[str, float] = Field(default_factory=dict, description="O&M $/kWdc-yr by cost key")
    land_value_usd_per_acre: float | None = Field(None, description="open-land value used by the 'optimal' strategy")
    max_export_frac: float | None = Field(None, ge=0, le=1, description="grid cap for 'optimal': max share of PV exported")
    min_site_kwdc: float | None = Field(None, ge=0, description="drop roofs / garages / lots smaller than this")


@contextlib.contextmanager
def _anticipated():
    """Bad site ids / designs / fractions: return the message to Claude instead of a generic crash."""
    try:
        yield
    except ValueError as e:
        raise ToolError(str(e)) from e


def _settings(scenario: str, o: CostOverrides | None) -> sm.Settings:
    o = o or CostOverrides()
    return sm.Settings(scenario=scenario, land_value_usd_per_acre=o.land_value_usd_per_acre,
                       max_export_frac=o.max_export_frac, min_site_kwdc=o.min_site_kwdc,
                       usd_per_wdc=o.usd_per_wdc, om_usd_per_kwdc_yr=o.om_usd_per_kwdc_yr).resolved()


@server.tool()
def campus_context(vintage: Vintage = "2025") -> dict:
    """Campus electricity use, targets, cost and finance assumptions, site counts and design names,
    and file paths for helper scripts. Call this first."""
    C = sm.common()
    S = sm.sites(vintage)
    counts = {L: sum(s["land"] == L for s in S) for L in sm.LANDS}
    designs = {L: sorted({o["design"] for s in S if s["land"] == L for o in s["options"]}) for L in sm.LANDS}
    return dict(
        vintage=vintage, lidar={"2017": "USGS 3DEP, flown 2017-01-08", "2025": "StratMap 50 cm, flown 2025-01-13"}[vintage],
        campus_use_gwh_fy2026=C["campus_gwh"], chp_gwh=C["chp_gwh"],
        note_load="PV is compared hour by hour with campus load minus CHP output (residual load); export = PV above it.",
        targets="the page's slider is % of campus use (central scenario); the pipeline reports 5 % and 10 %",
        sites_by_land=counts, designs_by_land=designs,
        costs=dict(base_usd_per_wdc=C["costs"]["usd_per_wdc"], om_usd_per_kwdc_yr=C["costs"]["om"],
                   adders=C["costs"]["model"], finance=C["costs"]["finance"],
                   land_value_usd_per_acre=C["land_value_usd_per_acre"], max_export_frac=C["max_export_frac"],
                   min_site_kwdc=C.get("min_site_kwdc", 0)),
        polo_fields="site O0001 (in use as fields); strategies can exclude it",
        paths=dict(sites_json=str(sm.DATA / f"sites_{vintage}.json"),
                   site_options_csv=str(sm.ROOT / f"outputs/{vintage}/portfolios/site_options.csv"),
                   roofs_csv=str(sm.ROOT / f"outputs/{vintage}/roofs.csv"),
                   parking_csv=str(sm.ROOT / f"outputs/{vintage}/parking_lots.csv"),
                   open_land_csv=str(sm.ROOT / f"outputs/{vintage}/open_land.csv"),
                   scratch_dir=str(SCRATCH), python=sys.executable),
        coordinates=(f"x_m / y_m in query_sites and get_site are the site's centre in metres (x east, y north) in the "
                     f"campus tile {C['tile']}; distance between sites = hypot(dx, dy). query_sites can filter to a "
                     f"radius around a point (near_x_m, near_y_m, within_m). Outlines: 'geom' in sites_json, same frame."),
    )


@server.tool()
def query_sites(vintage: Vintage = "2025", land: list[Land] | None = None, design_contains: str | None = None,
                name_contains: str | None = None, include_polo: bool = True,
                min_kwdc: float | None = None, max_kwdc: float | None = None,
                max_lcoe_c_kwh: float | None = None, max_height_m: float | None = None,
                near_x_m: float | None = None, near_y_m: float | None = None, within_m: float | None = None,
                sort_by: SortKey = "lcoe_c_kwh", descending: bool = False, best_design_only: bool = True,
                limit: int = Field(25, ge=1, le=500), offset: int = 0,
                scenario: Scenario = "central", costs: CostOverrides | None = None) -> dict:
    """List candidate sites with energy, cost and position (x_m, y_m) per design option, filtered and sorted.
    near_x_m / near_y_m / within_m keep sites whose centre is within within_m metres of that point.
    best_design_only keeps one row per site: the option that ranks first by sort_by."""
    s = _settings(scenario, costs)
    near = None not in (near_x_m, near_y_m, within_m)
    rows = []
    for site in sm.sites(vintage):
        if land and site["land"] not in land:
            continue
        if near:
            x, y = sm.centroid(site)
            if math.hypot(x - near_x_m, y - near_y_m) > within_m:
                continue
        if site["polo"] and not include_polo:
            continue
        if name_contains and name_contains.lower() not in site["name"].lower():
            continue
        for o in site["options"]:
            if design_contains and design_contains.lower() not in o["design"].lower():
                continue
            r = sm.option_row(site, o, sm.metrics(site, o, s))
            if (min_kwdc is not None and r["kwdc"] < min_kwdc) or (max_kwdc is not None and r["kwdc"] > max_kwdc):
                continue
            if max_lcoe_c_kwh is not None and r["lcoe_c_kwh"] > max_lcoe_c_kwh:
                continue
            if max_height_m is not None and r["height_m"] is not None and r["height_m"] > max_height_m:
                continue
            rows.append(r)
    missing = float("-inf") if descending else float("inf")
    rows.sort(key=lambda r: r[sort_by] if r[sort_by] is not None else missing, reverse=descending)
    if best_design_only:
        seen, uniq = set(), []
        for r in rows:
            if r["site_id"] not in seen:
                seen.add(r["site_id"])
                uniq.append(r)
        rows = uniq
    return dict(total=len(rows), offset=offset, rows=rows[offset:offset + limit],
                units="kwdc kWdc, mwh_yr MWh/yr, capex_kusd k$, lcoe c/kWh (no tax credit), distances m")


@server.tool()
def get_site(site_id: str, vintage: Vintage = "2025", scenario: Scenario = "central",
             costs: CostOverrides | None = None) -> dict:
    """One site: building / lot / tract info, cost drivers, and every design option with its capex breakdown."""
    site = sm.site_index(vintage).get(site_id)
    if site is None:
        raise ToolError(f"unknown site_id {site_id!r}; find ids with query_sites")
    s = _settings(scenario, costs)
    opts = []
    for o in site["options"]:
        m = sm.metrics(site, o, s)
        opts.append({**sm.option_row(site, o, m), "capex_parts_kusd": {k: round(v / 1e3, 1) for k, v in m["parts"].items()}})
    return dict(site_id=site_id, name=site["name"], land=site["land"], polo=site["polo"], info=site.get("info"),
                cost_drivers=site.get("cost"), options=opts)


@server.tool()
def run_strategy(strategy: Strategy, target_pct: float = Field(10, gt=0, le=100), vintage: Vintage = "2025",
                 land: list[Land] | None = None, include_polo: bool = True, allow_east_west: bool = True,
                 open_fixed: bool = True, open_tracker: bool = True, scenario: Scenario = "central",
                 costs: CostOverrides | None = None) -> dict:
    """The web page's slider portfolio: 'land' = least land (roofs, then garages, parking, open land;
    most kWh per m2), 'cost' = cheapest kWh first, 'optimal' = cheapest kWh with open land priced
    and export to the grid capped. Returns the chosen sites and the portfolio summary."""
    s = _settings(scenario, costs)
    with _anticipated():
        sel = sm.select(vintage, strategy, target_pct, s, include=tuple(land or sm.LANDS), polo=include_polo,
                        allow_east_west=allow_east_west, open_fixed=open_fixed, open_tracker=open_tracker)
    return dict(target_gwh=round(sel["target_kwh"] / 1e6, 2), reached_gwh=round(sel["reached_kwh"] / 1e6, 2),
                grid_capped=sel["grid_capped"], summary=sm.summarize(sel["chosen"], s),
                sites=[sm.choice_row(c) for c in sel["chosen"]])


@server.tool()
def evaluate_portfolio(sites: list[SitePick], vintage: Vintage = "2025", scenario: Scenario = "central",
                       costs: CostOverrides | None = None) -> dict:
    """Score any set of sites exactly as the web page does: energy, % of campus, capex, LCOE, payback,
    peak, used on campus vs exported, by land type, capex by component."""
    s = _settings(scenario, costs)
    with _anticipated():
        chosen = sm.choices_from(vintage, [p.model_dump() for p in sites], s)
    return dict(summary=sm.summarize(chosen, s), sites=[sm.choice_row(c) for c in chosen])


@server.tool()
def submit_portfolio(title: str, rationale: str, sites: list[SitePick], prompt: str = "",
                     vintage: Vintage = "2025", scenario: Scenario = "central",
                     costs: CostOverrides | None = None) -> dict:
    """Final answer: save the portfolio for the web app (webapp/data/claude_selection.json), which draws it
    on the map with the same tiles and table as a slider portfolio. rationale: a few sentences on why
    these sites, the trade-offs and anything the user should check. prompt: the user's request, verbatim."""
    s = _settings(scenario, costs)
    with _anticipated():
        chosen = sm.choices_from(vintage, [p.model_dump() for p in sites], s)
    if not chosen:
        raise ToolError("a portfolio needs at least one site")
    summary = sm.summarize(chosen, s)
    rec = dict(created=dt.datetime.now().isoformat(timespec="seconds"), title=title, prompt=prompt, rationale=rationale,
               vintage=vintage, scenario=scenario, costs=(costs or CostOverrides()).model_dump(),
               summary=summary, sites=[sm.choice_row(c) for c in chosen])
    HISTORY.mkdir(parents=True, exist_ok=True)
    text = json.dumps(rec, indent=1)
    SELECTION.write_text(text)
    stamp = re.sub(r"[^0-9]", "", rec["created"])
    (HISTORY / f"{stamp}_{re.sub(r'[^a-z0-9]+', '_', title.lower()).strip('_')[:40]}.json").write_text(text)
    return dict(saved=str(SELECTION), summary=summary,
                view="the web app shows it: harness/web_server.py, then 'Show last suggestion' "
                     "(or http://localhost:8000/#claude=last)")


if __name__ == "__main__":
    SCRATCH.mkdir(exist_ok=True)
    server.run("stdio")
