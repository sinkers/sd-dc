"""OpenUSD export (tools/export_usd.py): the stage holds every rack and item, and usd-core reads and validates it.

    DCFORGE_DATA=<dcforge-data checkout> python3 -m pytest dcforge/tests/test_export_usd.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import zipfile

import pytest

CODE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE / "tools"))

from refarch import core, paths  # noqa: E402

try:
    DATA = paths.data_root()
except paths.DataNotFound:
    DATA = None

pytestmark = pytest.mark.skipif(DATA is None, reason="set DCFORGE_DATA to a dcforge-data checkout")
_spec = importlib.util.spec_from_file_location("export_usd", CODE / "tools" / "export_usd.py")
eu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eu)


@pytest.fixture(scope="module")
def layout(tmp_path_factory):
    os.environ.pop("DCFORGE_PROJECT", None)
    from refarch.catalogue import load_catalogue
    L = core.generate({"arch": "nvidia-dgx-superpod-b300-xdr", "nodes": 72, "node": "hpe-proliant-compute-xd685-b300-dlc"},
                      load_catalogue(with_compat=False, project=False))
    p = tmp_path_factory.mktemp("usd") / "layout.json"
    p.write_text(json.dumps(L))
    return L, p


def slots(L):
    return sum(len(r.get("slots") or []) for r in L["racks"])


@pytest.mark.parametrize("flat", [False, True])
def test_every_rack_and_item(layout, tmp_path, flat):
    L, p = layout
    out = tmp_path / "hall.usda"
    info = eu.main([str(p), str(out)] + (["--flat"] if flat else []))
    text = out.read_text()
    assert text.startswith("#usda 1.0") and 'upAxis = "Z"' in text and "metersPerUnit = 0.001" in text
    assert info["racks"] == len(L["racks"]) and info["items"] == slots(L)
    assert text.count("custom string dcforge:device") == slots(L)
    assert ("instanceable = true" in text) != flat
    # the PSU-redundancy estimate travels with the item
    assert "redundancy assumed N+N" in text


def test_usdz_is_aligned(layout, tmp_path):
    _, p = layout
    out = tmp_path / "hall.usdz"
    eu.main([str(p), str(out), "--flat"])
    z = zipfile.ZipFile(out)
    info = z.infolist()[0]
    assert info.filename.startswith("hall.usd") and info.compress_type == zipfile.ZIP_STORED
    with open(out, "rb") as fh:  # USDZ: file data starts on a 64-byte boundary
        fh.seek(info.header_offset + 26)
        n, m = int.from_bytes(fh.read(2), "little"), int.from_bytes(fh.read(2), "little")
        assert (info.header_offset + 30 + n + m) % 64 == 0


def test_opens_and_validates_in_usd(layout, tmp_path):
    pxr = pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom, UsdValidation
    L, p = layout
    ctx = UsdValidation.ValidationContext(UsdValidation.ValidationRegistry().GetOrLoadAllValidators())
    for name, flat in (("hall.usda", False), ("hall.usdz", False), ("flat.usdz", True)):
        out = tmp_path / name
        eu.main([str(p), str(out)] + (["--flat"] if flat else []))
        st = Usd.Stage.Open(str(out))
        assert not ctx.Validate(st), name
        meshes = [x for x in Usd.PrimRange.Stage(st, Usd.TraverseInstanceProxies()) if x.IsA(UsdGeom.Mesh)]
        assert len(meshes) >= slots(L)
        rng = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"]).ComputeWorldBound(st.GetPrimAtPath("/Hall")).ComputeAlignedRange()
        ext = L["hall"]["extent_mm"]
        assert abs(rng.GetMax()[0] - ext["w"]) < 1 and abs(rng.GetMin()[1] + ext["d"]) < 1
