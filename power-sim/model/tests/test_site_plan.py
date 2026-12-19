"""The block layout plan built from the live site graph (tools/build_site_plan.py)."""

import importlib.util
import json
from pathlib import Path

from dtpower.live.graph import DATA

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_site_plan", ROOT / "tools" / "build_site_plan.py")
bsp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bsp)


def _plan():
    return bsp.build(json.loads(DATA.read_text()))


def _walk(a, ox=0.0, oy=0.0, parent=None):
    x, y = ox + a["x"], oy + a["y"]
    yield a, x, y, parent
    for c in a.get("children", []):
        yield from _walk(c, x, y, (a, x, y))


def test_every_rack_and_drawn_asset_once():
    g = json.loads(DATA.read_text())
    items = [a for a, *_ in _walk(_plan()["root"]) if a["kind"] != "area"]
    racks = [a["rack"] for a in items if a.get("rack")]
    assert sorted(racks) == sorted(r["id"] for r in g["racks"])
    assets = [a["asset"] for a in items if a.get("asset")]
    assert len(assets) == len(set(assets))
    ids = {n["id"] for n in g["nodes"]}
    assert set(assets) <= ids
    assert {"chiller", "ups", "generator", "transformer", "cdu"} <= {a["kind"] for a in items}


def test_children_sit_inside_their_parent():
    for a, x, y, parent in _walk(_plan()["root"]):
        if parent is None:
            continue
        p, px, py = parent
        assert px - 1e-6 <= x and x + a["w"] <= px + p["w"] + 1e-6, a["id"]
        assert py - 1e-6 <= y and y + a["h"] <= py + p["h"] + 1e-6, a["id"]


def test_checked_in_plan_is_current():
    built = _plan()
    on_disk = json.loads(DATA.with_name(DATA.stem + ".plan.json").read_text())
    assert on_disk == json.loads(json.dumps(built)), "rerun tools/build_site_plan.py"
