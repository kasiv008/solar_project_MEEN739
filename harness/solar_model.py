"""Portfolio model for the Claude harness: a Python port of webapp/model.js.

It reads the same files the web page loads (webapp/data/sites_<v>.json, common.json, written by
scripts/12_build_webapp.py), takes capex from scripts/costs.py (the model.js cost function mirrors it),
and computes selection and summary the way model.js does, so a portfolio scored here shows the same
numbers on the page. Keep this file in sync with webapp/model.js.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "webapp" / "data"
sys.path.insert(0, str(ROOT / "scripts"))
from costs import COMPONENTS, capex_breakdown  # noqa: E402

VINTAGES = ("2017", "2025")
LANDS = ("roof", "garage top", "parking", "open land")
LAND_ORDER = {k: i for i, k in enumerate(LANDS)}
M2_PER_ACRE = 4046.86
HOURS = 8760


# ---------------------------------------------------------------- data
@lru_cache(maxsize=1)
def common() -> dict:
    return json.loads((DATA / "common.json").read_text())


@lru_cache(maxsize=2)
def sites(vintage: str) -> tuple[dict, ...]:
    if vintage not in VINTAGES:
        raise ValueError(f"vintage must be one of {VINTAGES}, got {vintage!r}")
    return tuple(json.loads((DATA / f"sites_{vintage}.json").read_text()))


@lru_cache(maxsize=2)
def site_index(vintage: str) -> dict[str, dict]:
    return {s["id"]: s for s in sites(vintage)}


def reload() -> None:
    """Forget cached data (after scripts/12_build_webapp.py rebuilt webapp/data)."""
    common.cache_clear(), sites.cache_clear(), site_index.cache_clear()


# ---------------------------------------------------------------- settings (the page's state S)
@dataclass
class Settings:
    scenario: str = "central"                    # campus use: low / central / high
    land_value_usd_per_acre: float | None = None  # None -> common.json default (Optimal only)
    max_export_frac: float | None = None          # None -> common.json default (Optimal only)
    min_site_kwdc: float | None = None            # None -> common.json default
    usd_per_wdc: dict = field(default_factory=dict)   # overrides of base $/W by cost key
    om_usd_per_kwdc_yr: dict = field(default_factory=dict)

    def resolved(self) -> "Settings":
        C = common()
        return Settings(
            scenario=self.scenario,
            land_value_usd_per_acre=C["land_value_usd_per_acre"] if self.land_value_usd_per_acre is None else self.land_value_usd_per_acre,
            max_export_frac=C["max_export_frac"] if self.max_export_frac is None else self.max_export_frac,
            min_site_kwdc=C.get("min_site_kwdc", 0) if self.min_site_kwdc is None else self.min_site_kwdc,
            usd_per_wdc={**C["costs"]["usd_per_wdc"], **self.usd_per_wdc},
            om_usd_per_kwdc_yr={**C["costs"]["om"], **self.om_usd_per_kwdc_yr},
        )


def _num(v):
    return np.nan if v is None else float(v)


# ---------------------------------------------------------------- per-option economics (model.js metrics)
def metrics(site: dict, opt: dict, s: Settings) -> dict:
    C = common()
    f = C["costs"]["finance"]
    d = site.get("cost") or {}
    costs = {"installed_usd_per_wdc": s.usd_per_wdc, "model": C["costs"]["model"]}
    parts = capex_breakdown(opt["cost_key"], site["land"], opt["kwdc"], opt["new_land_m2"],
                            _num(d.get("height_m")), _num(d.get("age_yr")), _num(d.get("dist_m")), costs)
    capex = float(sum(parts.values()))
    om = s.om_usd_per_kwdc_yr[opt["cost_key"]] * opt["kwdc"]
    kwh_l = opt["kwh"] * f["levelized_energy_factor"]
    lcoe = (capex * f["crf"] + om) / kwh_l
    land_pen = opt["new_land_m2"] * (s.land_value_usd_per_acre / M2_PER_ACRE) * f["crf"] / kwh_l
    return dict(capex=capex, parts=parts, om=om, lcoe=lcoe, land_pen=land_pen,
                usd_per_w=capex / (opt["kwdc"] * 1000), kwh_per_m2=opt["kwh"] / max(opt["area_m2"], 1))


# ---------------------------------------------------------------- selection (model.js candidates + select)
@dataclass
class Choice:
    site: dict
    opt: dict
    m: dict
    frac: float = 1.0


def find_option(site: dict, design: str) -> dict:
    for o in site["options"]:
        if o["design"] == design:
            return o
    raise ValueError(f"site {site['id']} has no design {design!r}; options: {[o['design'] for o in site['options']]}")


def candidates(vintage: str, strategy: str, s: Settings, include=LANDS, polo=True,
               allow_east_west=True, open_fixed=True, open_tracker=True) -> list[tuple[float, Choice]]:
    out = []
    for site in sites(vintage):
        if site["land"] not in include or (site["polo"] and not polo):
            continue
        best = None
        for o in site["options"]:
            if site["land"] != "open land" and o["kwdc"] < s.min_site_kwdc:
                continue
            if o["design"].startswith("east-west") and not allow_east_west:
                continue
            if site["land"] == "open land" and not (open_tracker if o["design"].startswith("tracker") else open_fixed):
                continue
            m = metrics(site, o, s)
            key = -m["kwh_per_m2"] if strategy == "land" else m["lcoe"] if strategy == "cost" else m["lcoe"] + m["land_pen"]
            if best is None or key < best[0]:
                best = (key, Choice(site, o, m))
        if best:
            out.append(best)
    if strategy == "land":
        out.sort(key=lambda kc: (LAND_ORDER[kc[1].site["land"]], -kc[1].opt["kwh"]))
    else:
        out.sort(key=lambda kc: kc[0])
    return out


def _profile_of(c: Choice, kwh: float) -> np.ndarray:
    C = common()
    return np.asarray(C["shapes"][c.opt["shape"]]) * (kwh / C["shape_scale"] / 1000)  # MW per hour


def load_mw(scenario: str) -> np.ndarray:
    return np.asarray(common()["residual_load_mw"][scenario])


def export_frac(prof: np.ndarray, load: np.ndarray) -> float:
    t = prof.sum()
    return float(np.maximum(prof - load, 0).sum() / t) if t > 0 else 0.0


def select(vintage: str, strategy: str, target_pct: float, s: Settings, **filters) -> dict:
    """The slider: fill the target with the strategy's candidate order (model.js select)."""
    if strategy not in ("land", "cost", "optimal"):
        raise ValueError("strategy must be 'land', 'cost' or 'optimal'")
    C = common()
    campus = C["campus_gwh"][s.scenario]
    target = target_pct / 100 * campus * 1e6
    load = load_mw(s.scenario)
    prof = np.zeros(HOURS)
    chosen, tot, capped = [], 0.0, False
    for _, c in candidates(vintage, strategy, s, **filters):
        if tot >= target - 1:
            break
        frac = min(1.0, (target - tot) / c.opt["kwh"])
        add = _profile_of(c, c.opt["kwh"] * frac)
        if strategy == "optimal" and export_frac(prof + add, load) > s.max_export_frac:
            capped = True
            continue
        prof += add
        chosen.append(Choice(c.site, c.opt, c.m, frac))
        tot += c.opt["kwh"] * frac
    return dict(chosen=chosen, target_kwh=target, reached_kwh=tot, grid_capped=capped)


def choices_from(vintage: str, picks: list[dict], s: Settings) -> list[Choice]:
    """[{site_id, design, frac}] -> Choices; raises ValueError naming every bad entry."""
    idx, out, errs, seen = site_index(vintage), [], [], set()
    for i, p in enumerate(picks):
        sid = p.get("site_id")
        site = idx.get(sid)
        if site is None:
            errs.append(f"#{i}: unknown site_id {sid!r}")
            continue
        if sid in seen:
            errs.append(f"#{i}: site {sid} listed twice (one design per site)")
            continue
        seen.add(sid)
        design = p.get("design") or max(site["options"], key=lambda o: o["kwh"])["design"]
        try:
            opt = find_option(site, design)
        except ValueError as e:
            errs.append(f"#{i}: {e}")
            continue
        frac = float(p.get("frac", 1.0))
        if not 0 < frac <= 1:
            errs.append(f"#{i}: frac must be in (0, 1], got {frac}")
            continue
        out.append(Choice(site, opt, metrics(site, opt, s), frac))
    if errs:
        raise ValueError("; ".join(errs))
    return out


# ---------------------------------------------------------------- summary (model.js summarize)
def summarize(chosen: list[Choice], s: Settings) -> dict:
    C = common()
    f = C["costs"]["finance"]
    campus = C["campus_gwh"][s.scenario]
    load = load_mw(s.scenario)
    prof = np.zeros(HOURS)
    T = dict(kwdc=0.0, kwh=0.0, area=0.0, new_land=0.0, capex=0.0, om=0.0, sites=0)
    by: dict[str, dict] = {}
    parts = dict.fromkeys(COMPONENTS, 0.0)
    for c in chosen:
        k, L = c.frac, c.site["land"]
        b = by.setdefault(L, dict(kwdc=0.0, kwh=0.0, area=0.0, new_land=0.0, capex=0.0, sites=0))
        add = dict(kwdc=c.opt["kwdc"] * k, kwh=c.opt["kwh"] * k, area=c.opt["area_m2"] * k,
                   new_land=c.opt["new_land_m2"] * k, capex=c.m["capex"] * k)
        for n, v in add.items():
            b[n] += v
            T[n] += v
        b["sites"] += 1
        T["sites"] += 1
        T["om"] += c.m["om"] * k
        for n, v in c.m["parts"].items():
            parts[n] += v * k
        prof += _profile_of(c, c.opt["kwh"] * k)
    kwh_l = T["kwh"] * f["levelized_energy_factor"]
    lcoe = (T["capex"] * f["crf"] + T["om"]) / kwh_l if T["kwh"] else 0.0
    lcoe_itc = (T["capex"] * (1 - f["itc_sensitivity"]) * f["crf"] + T["om"]) / kwh_l if T["kwh"] else 0.0
    used = float(np.minimum(prof, load).sum())
    gwh, used_gwh = T["kwh"] / 1e6, used / 1e3
    price = f["electricity_price_usd_per_kwh"]
    payback = lambda p: T["capex"] / (T["kwh"] * p - T["om"]) if T["kwh"] * p > T["om"] else float("inf")  # noqa: E731
    r = lambda v, n=2: round(float(v), n)  # noqa: E731
    return dict(
        sites=T["sites"], buildings=by.get("roof", {}).get("sites", 0) + by.get("garage top", {}).get("sites", 0),
        lots=by.get("parking", {}).get("sites", 0), tracts=by.get("open land", {}).get("sites", 0),
        MWdc=r(T["kwdc"] / 1e3), GWh=r(gwh), pct_campus=r(100 * gwh / campus), campus_gwh=campus,
        new_land_ha=r(T["new_land"] / 1e4), built_area_ha=r(T["area"] / 1e4),
        capex_musd=r(T["capex"] / 1e6), om_musd_yr=r(T["om"] / 1e6, 3),
        lcoe_c_kwh=r(100 * lcoe), lcoe_c_kwh_itc30=r(100 * lcoe_itc),
        payback_yr_at_5_6c=r(payback(price["base_purchase_fy23"]), 1), payback_yr_at_10c=r(payback(price["ues_rate_fy27"]), 1),
        peak_MWac=r(prof.max() if T["sites"] else 0, 1), used_on_campus_GWh=r(used_gwh),
        exported_GWh=r(max(gwh - used_gwh, 0)), export_pct_of_pv=r(100 * max(gwh - used_gwh, 0) / gwh if gwh else 0),
        by_land={L: {k: (r(v / 1e3) if k == "kwdc" else r(v / 1e6) if k in ("kwh", "capex") else r(v / 1e4) if k in ("area", "new_land") else v)
                     for k, v in b.items()} for L, b in by.items()},
        by_land_units="kwdc MWdc, kwh GWh, capex $M, area / new_land ha",
        capex_parts_musd={k: r(v / 1e6, 3) for k, v in parts.items()},
    )


def choice_row(c: Choice) -> dict:
    """One selected site, as returned to Claude and written for the web page."""
    return dict(site_id=c.site["id"], name=c.site["name"], land=c.site["land"], design=c.opt["design"],
                frac=round(c.frac, 4), kwdc=round(c.opt["kwdc"] * c.frac, 1), mwh=round(c.opt["kwh"] * c.frac / 1e3, 1),
                lcoe_c_kwh=round(100 * c.m["lcoe"], 2))


def centroid(site: dict) -> tuple[float, float]:
    """Area-weighted centre of the site's outer rings, in metres in the campus tile frame (x east, y north)."""
    ax = ay = aa = 0.0
    for poly in site["geom"]:
        ring = poly[0]
        for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
            c = x0 * y1 - x1 * y0
            aa += c
            ax += (x0 + x1) * c
            ay += (y0 + y1) * c
    if abs(aa) < 1e-9:
        pts = [p for poly in site["geom"] for p in poly[0]]
        return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    return ax / (3 * aa), ay / (3 * aa)


def option_row(site: dict, opt: dict, m: dict) -> dict:
    d = site.get("cost") or {}
    x, y = centroid(site)
    return dict(site_id=site["id"], name=site["name"], land=site["land"], polo=site["polo"], x_m=round(x), y_m=round(y),
                design=opt["design"],
                kwdc=round(opt["kwdc"], 1), mwh_yr=round(opt["kwh"] / 1e3, 1), area_m2=round(opt["area_m2"]),
                new_land_m2=round(opt["new_land_m2"]), kwh_per_m2=round(m["kwh_per_m2"], 1),
                capex_kusd=round(m["capex"] / 1e3, 1), usd_per_w=round(m["usd_per_w"], 3),
                lcoe_c_kwh=round(100 * m["lcoe"], 2), lcoe_with_land_c_kwh=round(100 * (m["lcoe"] + m["land_pen"]), 2),
                height_m=d.get("height_m"), age_yr=d.get("age_yr"), dist_substation_m=d.get("dist_m"))
