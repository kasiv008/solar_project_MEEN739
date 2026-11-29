"""The harness model must reproduce the pipeline's own portfolios (outputs/<v>/portfolios/summary.csv).

    python -m pytest harness/tests -q
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import solar_model as sm  # noqa: E402

# summary.csv row -> (strategy, target %, slider filters)
CASES = {
    "A least land": ("land", {}),
    "B least cost": ("cost", {}),
    "B1 least cost, without Polo Fields": ("cost", {"polo": False}),
    "B0 least cost, no open land": ("cost", {"include": ("roof", "garage top", "parking")}),
}


@pytest.mark.parametrize("vintage", sm.VINTAGES)
@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("pct", [5, 10])
def test_matches_pipeline_summary(vintage, name, pct):
    summ = pd.read_csv(sm.ROOT / f"outputs/{vintage}/portfolios/summary.csv").set_index("portfolio")
    want = summ.loc[f"{name} {pct}%"]
    strategy, filters = CASES[name]
    s = sm.Settings().resolved()
    sel = sm.select(vintage, strategy, pct, s, **filters)
    got = sm.summarize(sel["chosen"], s)
    assert got["sites"] == want.sites
    assert got["GWh"] == pytest.approx(want.GWh, abs=0.02)
    assert got["capex_musd"] == pytest.approx(want.capex_musd, rel=2e-3)
    assert got["lcoe_c_kwh"] == pytest.approx(want.lcoe_c_kwh, abs=0.02)
    assert got["new_land_ha"] == pytest.approx(want.new_land_ha, abs=0.02)


def test_explicit_portfolio_and_validation():
    s = sm.Settings().resolved()
    sel = sm.select("2025", "cost", 10, s)
    picks = [dict(site_id=c.site["id"], design=c.opt["design"], frac=c.frac) for c in sel["chosen"]]
    a = sm.summarize(sel["chosen"], s)
    b = sm.summarize(sm.choices_from("2025", picks, s), s)
    assert a == b
    with pytest.raises(ValueError, match="unknown site_id 'NOPE'.*no design 'bogus'"):
        sm.choices_from("2025", [{"site_id": "NOPE"}, {"site_id": picks[0]["site_id"], "design": "bogus"}], s)


def test_cost_override_changes_capex():
    base = sm.Settings().resolved()
    dear = sm.Settings(usd_per_wdc={"roof": 3.0, "roof_east_west": 3.0}).resolved()
    sel = sm.select("2025", "land", 5, base)  # roofs only
    assert sm.summarize(sm.choices_from("2025", [dict(site_id=c.site["id"], design=c.opt["design"], frac=c.frac)
                                                 for c in sel["chosen"]], dear), dear)["capex_musd"] > \
        sm.summarize(sel["chosen"], base)["capex_musd"]
