"""Phase 0: the site file loader and its discipline.

Every numeric value carries a source and a grade; null means not known and
raises with the `pending` note; --set overrides are graded L and marked.
"""

import copy
import json

import pytest

from dtcool import params
from dtcool.params import PendingReference, SiteFileError

from conftest import brief_path, site_data


def minimal():
    return site_data("rs-10")


@pytest.mark.parametrize("rs", ["rs-10", "rs-50", "rs-500"])
def test_reference_sites_validate(rs):
    assert params.validate(site_data(rs)) == []


def test_site_dir_loads(rs10_dir):
    sf = params.load_site(rs10_dir)
    assert sf.id == "rs-10"
    assert [lp["id"] for lp in sf.data["loops"]] == ["FW", "CHW"]


def test_brief_loads_directly():
    assert params.load_site(brief_path("rs-50")).id == "rs-50"


def test_bare_number_is_refused():
    d = minimal()
    d["it"]["kw"] = 5000
    errs = params.validate(d)
    assert any("it.kw" in e and "source" in e for e in errs)


def test_missing_source_or_grade_is_refused():
    d = minimal()
    del d["it"]["kw"]["source"]
    d["electrical"]["tx_eff"]["grade"] = "X"
    errs = params.validate(d)
    assert any("it.kw" in e and "source" in e for e in errs)
    assert any("electrical.tx_eff" in e and "grade" in e for e in errs)


def test_null_needs_a_pending_note():
    d = minimal()
    d["site"]["altitude_m"] = {"v": None, "source": "not held", "grade": "L"}
    errs = params.validate(d)
    assert any("site.altitude_m" in e and "pending" in e for e in errs)


def test_null_loads_but_refuses_on_use():
    d = minimal()
    d["electrical"]["house_kw"] = {"v": None, "source": "not held", "grade": "L", "pending": "house load schedule"}
    sf = params.SiteFile(d)
    assert ("electrical.house_kw", "house load schedule") in sf.pending()
    with pytest.raises(PendingReference) as e:
        sf.root().sub("electrical").num("house_kw")
    assert "house load schedule" in str(e.value)
    assert "electrical.house_kw" in str(e.value)


def test_bare_numbers_allowed_only_where_listed():
    assert "schema_version" in params.BARE_NUMERIC_ALLOWED
    d = minimal()
    d["loops"][0]["units"]["redundancy"]["n_plus"] = 1
    errs = params.validate(d)
    assert any("loops.FW.units.redundancy.n_plus" in e for e in errs)


def test_structure_errors_name_the_path():
    d = minimal()
    del d["loops"][0]["t_supply_c"]
    d["loops"][1]["units"]["type"] = "cooling_tower"
    errs = params.validate(d)
    assert any("loops.FW.t_supply_c" in e for e in errs)
    assert any("loops.CHW.units.type" in e for e in errs)


def test_invalid_file_raises_on_load(tmp_path):
    d = minimal()
    d["it"]["kw"] = 5000
    (tmp_path / "site.json").write_text(json.dumps(d))
    with pytest.raises(SiteFileError):
        params.load_site(tmp_path)


def test_used_values_are_logged_with_provenance():
    sf = params.load_site(brief_path('rs-10'))
    p = sf.root().sub("it").param("kw")
    assert p.path == "it.kw" and p.grade in params.GRADES and p.source
    assert "it.kw" in sf.used


def test_fallback_block():
    sf = params.load_site(brief_path('rs-10'))
    unit = sf.root().loop("CHW").sub("units", fallback=sf.root().sub("approach_band"))
    p = unit.param("eta_carnot")
    assert p.path == "approach_band.eta_carnot"


def test_override_numeric_is_graded_L_and_marked():
    sf = params.load_site(brief_path('rs-10'), sets={"CHW.units.rated_kw": "900", "it.kw": "4000"})
    p = sf.root().loop("CHW").sub("units").param("rated_kw")
    assert p.value == 900 and p.grade == "L" and p.override
    assert sf.root().sub("it").num("kw") == 4000
    assert sf.overrides == ["loops.CHW.units.rated_kw=900", "it.kw=4000"]


def test_override_creates_and_unsets():
    sf = params.load_site(
        brief_path("rs-10"),
        sets={"CHW.units.adiabatic.enabled": "true", "CHW.units.adiabatic.strategy": "E1",
              "CHW.units.adiabatic.effectiveness": "0.7"},
        unsets=["FW.units.adiabatic.max_drop_k"])
    ad = sf.root().loop("CHW").sub("units").sub("adiabatic")
    assert ad.flag("enabled") is True and ad.text("strategy") == "E1"
    assert ad.num("effectiveness") == 0.7
    assert not sf.root().loop("FW").sub("units").sub("adiabatic").has("max_drop_k")


def test_override_unknown_path_component_is_an_error():
    with pytest.raises(SiteFileError):
        params.load_site(brief_path('rs-10'), sets={"XX.units.rated_kw": "1"})


def test_by_grade_lists_L_values():
    sf = params.load_site(brief_path('rs-10'))
    paths = [p for p, _ in sf.by_grade("L")]
    assert "approach_band.eta_carnot" in paths or len(paths) > 0


def test_constants_carry_provenance():
    for name, c in params.CONSTANTS.items():
        assert c.source and c.grade in params.GRADES, name
    assert params.CONSTANTS["cp_air"].value == 1.006
    assert params.CONSTANTS["h_fg"].value == 2450.0


def test_original_not_mutated_by_override():
    d = minimal()
    before = copy.deepcopy(d)
    params.apply_overrides(d, {"it.kw": "1"}, [])
    assert d == before
