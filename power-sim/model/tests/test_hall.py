"""The hall view: one hall's jobs, power, coolant and heat, and network, derived from the live site."""

import pytest

from dtpower.live import hall as hallmod
from dtpower.live.hall import hall_view
from dtpower.live.runtime import LiveSite

DT = 0.05


def run(s, seconds):
    for _ in range(round(seconds / DT)):
        s.step()


@pytest.fixture()
def site():
    s = LiveSite()
    run(s, 2)
    return s


def test_every_rack_in_the_hall_and_no_other(site):
    h = hall_view(site, "H1")
    ids = {r["id"] for r in h["racks"]}
    assert len(ids) == 48 and all(i.startswith("H1-") for i in ids)
    assert h["block"] == 1


def test_unknown_hall_is_a_key_error(site):
    with pytest.raises(KeyError):
        hall_view(site, "H9")


def test_heat_balances_and_power_matches_the_site(site):
    h = hall_view(site, "H1")
    for r in h["racks"]:
        assert r["liquid_kw"] + r["air_kw"] == pytest.approx(r["ac_kw"], abs=0.02)
        assert r["liquid_kw"] == pytest.approx(r["ac_kw"] * hallmod.LIQUID_SHARE, abs=0.02)
    assert h["totals"]["dc_kw"] == pytest.approx(site.summary()["blocks"]["B1"]["rack_dc_kw"], rel=1e-3)
    # every CDU's share adds back to the hall's heat to liquid
    assert sum(c["kw"] for c in h["cdus"]) == pytest.approx(h["totals"]["liquid_kw"], rel=1e-3)
    # the fan walls take the racks' air share and the support racks
    assert sum(f["kw"] for f in h["fan_walls"]) == pytest.approx(h["totals"]["air_kw"], rel=1e-3)


def test_return_temperature_follows_the_load(site):
    r = hall_view(site, "H1")["racks"][0]
    m = hallmod._flow_kg_s(142.0)
    assert r["return_c"] == pytest.approx(hallmod.SUPPLY_C + r["liquid_kw"] / (m * hallmod.CP_KJ_KGK), abs=0.01)
    # at a rack's maximum the rise is the design rise
    assert hallmod.LIQUID_SHARE * 142.0 / (m * hallmod.CP_KJ_KGK) == pytest.approx(hallmod.DESIGN_DT_K)


def test_training_phases_drive_the_network(site):
    site.command("start")
    run(site, 40)
    phases, nv, so = set(), [], []
    for _ in range(60):
        run(site, 0.25)
        h = hall_view(site, "H1")
        phases.add(h["racks"][0]["phase"])
        nv.append(h["totals"]["nvlink_tbps"])
        so.append(h["totals"]["scaleout_tbps"])
    assert {"compute", "comm"} <= phases
    assert max(so) > 10 * min(so)          # the comm phase floods scale-out
    assert max(nv) > 0


def test_busways_and_cdus_are_the_halls_own(site):
    h = hall_view(site, "H2")
    assert len(h["busways"]) == 24 and all(b["id"].startswith("B2-BUSWAY") for b in h["busways"])
    assert len(h["cdus"]) == 9 and all(c["id"].startswith("B2-CDU") for c in h["cdus"])
    assert {tuple(c["rows"]) for c in h["cdus"]} == {("A", "B"), ("C", "D"), ("E", "F")}
    assert all(b["rating_a"] == 800 for b in h["busways"])


def test_every_constant_has_a_basis(site):
    h = hall_view(site, "H1")
    assert set(h["basis"]) == {"power", "heat", "coolant", "network"}
    assert all("estimate" in v or "live simulation" in v for v in h["basis"].values())


def test_rack_figures_come_from_the_site(site):
    sp = hall_view(site, "H1")["spec"]
    assert sp["name"] == "GB300 NVL72" and sp["gpus"] == 72 and sp["max_kw"] == 142.0
    assert sp["scaleout_tbps"] == pytest.approx(57.6) and sp["nvlink_tbps"] == 130
    assert sp["busways_per_rack"] == 4 and sp["busway_rating_a"] == 800
    assert len(sp["elevation"]["compute_u"]) == 18 and len(sp["elevation"]["switch_u"]) == 9
    assert sp["gpus_per_tray"] == 4 and sp["cpus_per_tray"] == 2


def _other_site(tmp_path):
    """The same site with a different rack: other maximum, line rates, name and no elevation."""
    import json
    from dtpower.live import graph as graphmod
    g = json.loads(graphmod.DATA.read_text())
    for r in g["racks"]:
        r["max_kw"], r["idle_kw"] = 200.0, 60.0
    g["profile"]["rack"] = {"name": "Test rack", "gpus": 72, "nvlink_tbps": 50, "scaleout_gbps_per_gpu": 400,
                            "source": "test"}
    p = tmp_path / "other.json"
    p.write_text(json.dumps(g))
    return LiveSite(graph=graphmod.SiteGraph(p))


def test_a_different_rack_changes_every_figure_the_page_shows(tmp_path):
    s = _other_site(tmp_path)
    run(s, 2)
    h = hall_view(s, "H1")
    sp = h["spec"]
    assert sp["name"] == "Test rack" and sp["max_kw"] == 200.0
    assert sp["scaleout_tbps"] == pytest.approx(28.8) and sp["nvlink_tbps"] == 50
    # no elevation in the profile: a plain one from the rack model's counts, every U used once
    e = sp["elevation"]
    us = e["shelf_u"] + e["compute_u"] + e["switch_u"]
    assert len(e["compute_u"]) == 18 and len(e["switch_u"]) == 9 and len(us) == len(set(us))
    for r in h["racks"]:
        assert r["nvlink_tbps"] <= 50 + 1e-9 and r["scaleout_gbps"] <= 400 * 72 + 1e-9
    assert "test" in h["basis"]["network"]
