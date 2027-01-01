"""Catalogue rules: the fixed category list, plant without ru, electrical port fields under cable sizing's names,
and an explicit NoCompliantItem instead of a silent gap. Made-up items only; no data checkout needed except the
last test."""
from __future__ import annotations

import os
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
sys.path.insert(0, str(HERE.parent / "equipment" / "tools"))
from refarch import core  # noqa: E402
import schema as eqschema  # noqa: E402

CAT = {"schema": "sd-dc/refarch-catalogue@0.1", "seed": {}, "architectures": {},
       "equipment": {
           "acme-ups-500": {"id": "acme-ups-500", "category": "power.ups", "vendor": "Acme", "model": "UPS 500",
                            "power": {"rating_kw": 500}},
           "acme-ups-1000": {"id": "acme-ups-1000", "category": "power.ups", "vendor": "Acme", "model": "UPS 1000",
                             "power": {"rating_kw": 1000}},
           "zeta-ups-800": {"id": "zeta-ups-800", "category": "power.ups", "vendor": "Zeta", "model": "UPS 800",
                            "power": {"rating_kw": 800}},
           "zeta-chiller-1": {"id": "zeta-chiller-1", "category": "cooling.chiller", "vendor": "Zeta", "model": "C1"}}}


def kw(e):
    return (e.get("power") or {}).get("rating_kw") or 0


# ---------------------------------------------------------------- NoCompliantItem

def test_select_returns_what_matches():
    got = core.select_items(CAT, "power.ups", test=lambda e: kw(e) >= 800, need=">= 800 kW")
    assert [e["id"] for e in got] == ["acme-ups-1000", "zeta-ups-800"]


def test_nothing_in_the_category_is_explicit():
    with pytest.raises(core.NoCompliantItem, match="no power.generator item in this catalogue. The search was not widened"):
        core.select_items(CAT, "power.generator")


def test_wrong_vendor_says_who_does_have_one():
    with pytest.raises(core.NoCompliantItem, match="no cooling.chiller item from Acme .* it has cooling.chiller from Zeta"):
        core.select_items(CAT, "cooling.chiller", vendor="Acme")


def test_requirement_not_met_does_not_widen():
    with pytest.raises(core.NoCompliantItem, match="meets >= 900 kW .* 1 checked"):
        core.select_items(CAT, "power.ups", vendor="Zeta", test=lambda e: kw(e) >= 900, need=">= 900 kW")


def test_a_single_vendor_build_names_what_it_left_out():
    acme = core.subset_catalogue(CAT, vendors=["Acme"])
    assert set(acme["equipment"]) == {"acme-ups-500", "acme-ups-1000"}
    assert acme["subset"]["excluded"]["zeta-chiller-1"]["why"] == "vendor"
    with pytest.raises(core.NoCompliantItem) as e:
        core.select_items(acme, "cooling.chiller")
    assert "this build holds only Acme" in str(e.value) and "left out of this build: zeta-chiller-1" in str(e.value)
    # the original catalogue is untouched
    assert "zeta-chiller-1" in CAT["equipment"] and "subset" not in CAT


def test_no_compliant_item_is_a_refarch_error():
    assert issubclass(core.NoCompliantItem, core.RefArchError)


# ---------------------------------------------------------------- the equipment@0.2 validator

def _doc(**kw):
    d = {"schema": "sd-dc/equipment@0.2", "id": "acme-tx-2500", "category": "power.transformer.mv_lv",
         "vendor": "Acme", "model": "TX 2500", "confidence": "published",
         "sources": [{"key": "ds", "url": "https://example.com/ds.pdf"}]}
    d.update(kw)
    return d


@pytest.fixture
def cats(tmp_path):
    data = tmp_path / "data"
    (data / "schema" / "v0.1").mkdir(parents=True)
    (data / "catalogue" / "models").mkdir(parents=True)
    (data / "schema" / "VERSION").write_text("v0.1  made up\n")
    (data / "schema" / "v0.1" / "categories.yaml").write_text(
        "rack_mounted_prefixes: [it.]\ncategories:\n  it.gpu_server: GPU server\n"
        "  power.transformer.mv_lv: MV/LV transformer\n  power.ups: UPS\n")
    return eqschema.load_categories(data / "catalogue" / "models")


def test_plant_needs_no_ru(cats):
    errors, _ = eqschema.validate(_doc(), "tx", cats)
    assert errors == []


def test_rack_equipment_still_needs_ru(cats):
    errors, _ = eqschema.validate(_doc(category="it.gpu_server"), "gpu", cats)
    assert "missing ru (rack-mounted category)" in errors


def test_category_must_be_on_the_list(cats):
    errors, _ = eqschema.validate(_doc(category="power.transfomer"), "typo", cats)
    assert "category 'power.transfomer' is not in schema categories.yaml" in errors


def test_without_a_list_the_category_check_is_skipped():
    assert eqschema.load_categories("/nonexistent/catalogue/models") is None
    errors, _ = eqschema.validate(_doc(category="power.anything"), "old", None)
    assert errors == []


def test_power_ports_take_cable_sizing_names_and_netbox_names(cats):
    ports = [{"name": "LV", "voltage_v": 415, "phase_mode": "3-phase", "kva": {"v": 2500, "conf": "published", "src": "ds"},
              "current_a": 3478},
             {"name": "PSU1", "maximum_draw_w": 3300}]
    errors, _ = eqschema.validate(_doc(power_ports=ports), "tx", cats)
    assert errors == []
    bad = [{"name": "LV", "voltage_v": "415 V", "phase_mode": "three"}]
    errors, _ = eqschema.validate(_doc(power_ports=bad), "tx", cats)
    assert "power_ports.LV: voltage_v must be a number, got '415 V'" in errors
    assert any("phase_mode 'three'" in e for e in errors)


# ---------------------------------------------------------------- the generator, on the public catalogue

def test_generating_from_a_build_without_the_node_says_so():
    data = os.environ.get("DCFORGE_DATA")
    if not data:
        pytest.skip("set DCFORGE_DATA to a dcforge-data checkout")
    from refarch import catalogue as C
    cat = C.load_catalogue(with_compat=False, project=None)
    arch = sorted(cat["architectures"])[0]
    node = cat["architectures"][arch]["node"]["default_equipment"]
    vendor = cat["equipment"][node]["vendor"]
    others = sorted({str(e.get("vendor")) for e in cat["equipment"].values()} - {vendor})
    sub = core.subset_catalogue(cat, vendors=others[:1])
    with pytest.raises(core.NoCompliantItem, match=f"'{node}' .* is not in this build's catalogue"):
        core.generate({"arch": arch, "nodes": 8}, sub)
