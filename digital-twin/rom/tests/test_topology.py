import json
import math
import shutil
from pathlib import Path

import pytest

from dthall import topology


def test_example_spec_matches_its_export_contract():
    spec = topology.load_hall("example")
    assert spec.name == "EXAMPLE"
    assert len(spec.racks) == 24
    assert spec.rack_names[:2] == ["A01", "A02"]
    assert spec.rack_names[-1] == "B12"
    # 16 x 40 kW high-density + network + three spares, from the export's own
    # rack_schedule_kw through the hall's class rules
    assert spec.design_load_kw == pytest.approx(747.0, abs=0.1)
    assert sum(1 for r in spec.racks if r.rack_class == "b300") == 16
    assert sum(1 for r in spec.racks if r.design_kw == 0.0) == 3
    # two independently failable modules at each end
    assert spec.module_names == ["W1", "W2", "E1", "E2"]
    assert spec.installed_capacity_kw == pytest.approx(950.0)
    assert all(m.airflow_m3h == pytest.approx(65000.0) for m in spec.modules)
    # the hall directory supplies its viewer geometry
    assert spec.notes["geometry"] and spec.notes["params"] is None


def test_zones_split_by_row_and_half():
    spec = topology.load_hall("example")
    assert spec.zone_names == [
        "cold_A_west",
        "cold_A_east",
        "cold_B_west",
        "cold_B_east",
    ]
    # 12 racks per row, so 6 per zone
    counts = {z: 0 for z in spec.zone_names}
    for r in spec.racks:
        counts[r.zone] += 1
    assert set(counts.values()) == {6}
    assert all(z.volume_m3 > 0 for z in spec.zones)
    assert spec.hot_aisle_volume_m3 > 0
    assert spec.return_volume_m3 > spec.hot_aisle_volume_m3


def test_export_geometry_derives_from_the_json_not_a_transcription():
    spec = topology.load_hall("example")
    # room 22.0 x 7.8 x 4.0 m to the eave
    assert spec.notes["room_volume_m3"] == pytest.approx(22.0 * 7.8 * 4.0, rel=1e-3)
    # hot aisle: 1.8 m wide, 7.2 m pod, baffled channel to 3.8 m
    assert spec.hot_aisle_volume_m3 == pytest.approx(1.8 * 7.2 * 3.8, rel=1e-3)


def test_hall_dir_options(tmp_path):
    """A hall directory's own schedule, duty, params and name are honoured."""
    src = Path(topology.PACKAGED_HALLS) / "example"
    hall = tmp_path / "site-x"
    shutil.copytree(src, hall)
    cfg = json.loads((hall / "hall.json").read_text())
    cfg["name"] = "SITE-X"
    cfg["schedule"] = {f"{r}{i:02d}": [10.0, "b300"] for r in "AB" for i in range(1, 13)}
    cfg["fanwall"]["duty_kgs"] = 10.0
    cfg["params"] = "params.json"
    (hall / "hall.json").write_text(json.dumps(cfg))
    (hall / "params.json").write_text(json.dumps({"supply_reach": 0.5}))

    spec = topology.load_hall(hall)  # a path is used as is
    assert spec.name == "SITE-X"
    assert spec.design_load_kw == pytest.approx(240.0)
    from dthall.constants import density, to_kelvin

    m3h = 10.0 / density(to_kelvin(28.0)) * 3600.0
    assert all(m.airflow_m3h == pytest.approx(m3h) for m in spec.modules)

    from dthall.params import RomParams

    assert RomParams.for_spec(spec).supply_reach == 0.5


def test_hall_names_resolve_on_dthall_halls_dir(tmp_path, monkeypatch):
    shutil.copytree(Path(topology.PACKAGED_HALLS) / "example", tmp_path / "mine")
    monkeypatch.setenv("DTHALL_HALLS_DIR", str(tmp_path))
    assert "mine" in topology.available_halls()
    assert topology.resolve_hall_dir("mine") == (tmp_path / "mine").resolve()
    monkeypatch.setenv("DTHALL_HALL", "mine")
    assert topology.load_hall().notes["hall_dir"] == str((tmp_path / "mine").resolve())
    with pytest.raises(FileNotFoundError, match="Available"):
        topology.resolve_hall_dir("no-such-hall")


def test_schedule_from_export_class_rules():
    p = {"rack_schedule_kw": {"A01-C01": 35.0, "A02-C02": 20.0, "A03-L1": 20.0, "A04-CV1": 12.0}}
    rules = [["^C\\d+$", "b300"], ["^L\\d+$", "ib_leaf"], ["^C[VP]\\d+$", "net"]]
    s = topology.schedule_from_export(p, rules, driven_min_kw=25.0)
    assert s == {
        "A01": (35.0, "b300"),
        "A02": (20.0, "hd"),
        "A03": (20.0, "ib_leaf"),
        "A04": (12.0, "net"),
    }


def test_case_hall_spec_uses_cfd_function_object_names():
    spec = topology.from_hall_parameters()
    assert spec.name == "case-hall"
    assert len(spec.racks) == 24
    # These are the postProcessing channel tags, so calibration joins on them.
    assert spec.rack_names[0] == "rA00"
    assert spec.rack_names[-1] == "rB11"
    assert spec.design_load_kw == pytest.approx(864.0)
    assert spec.installed_capacity_kw == pytest.approx(950.0)
    assert spec.supply_temp_c == pytest.approx(28.0)
    assert spec.design_delta_t_k == pytest.approx(15.0)
    assert spec.module_names == ["A1", "A2", "B1", "B2"]


def test_case_hall_load_overrides():
    spec = topology.from_hall_parameters(rack_loads_kw={"rA00": 45.0})
    by_name = {r.name: r.design_kw for r in spec.racks}
    assert by_name["rA00"] == 45.0
    assert by_name["rA01"] == 36.0


def test_volumes_are_finite_and_sane():
    for spec in (topology.load_hall("example"), topology.from_hall_parameters()):
        vols = [z.volume_m3 for z in spec.zones] + [
            spec.hot_aisle_volume_m3,
            spec.return_volume_m3,
        ]
        assert all(math.isfinite(v) and v > 1.0 for v in vols)
