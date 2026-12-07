"""Public tests: build the catalogue from the public data repo and generate layouts from it.

    DCFORGE_DATA=<dcforge-data checkout> python3 -m pytest dcforge/tests

Fixtures come only from public data. A project's own reproduction tests (rack templates imported from a private
workbook) live with that project's private overlay, not here.
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import sys

import pytest

CODE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE / "tools"))

from refarch import cabling, core, paths  # noqa: E402

try:
    DATA = paths.data_root()
except paths.DataNotFound:
    DATA = None

pytestmark = pytest.mark.skipif(DATA is None, reason="set DCFORGE_DATA to a dcforge-data checkout")

GENERIC = re.compile(r"\.ts\.net\b|op://|sharepoint\.com|onedrive", re.I)


def private_hits(text):
    """Names on the data repo's hashed deny list (scripts/privacy-tokens.txt), plus generic leak patterns."""
    f = DATA / "scripts" / "privacy-tokens.txt" if DATA else None
    hashes = {ln.strip() for ln in f.read_text().splitlines() if ln.strip() and not ln.startswith("#")} if f and f.exists() else set()
    words = re.findall(r"[a-z0-9]+", text.lower())
    cands = set(words) | {f"{a} {b}" for a, b in zip(words, words[1:])}
    found = sorted(w for w in cands if hashlib.sha256(w.encode()).hexdigest()[:16] in hashes)
    return found + sorted(set(m.group(0) for m in GENERIC.finditer(text)))


@pytest.fixture(scope="module")
def cat():
    os.environ.pop("DCFORGE_PROJECT", None)
    os.environ.pop("REFARCH_PROJECT", None)
    from refarch.catalogue import load_catalogue
    return load_catalogue(with_compat=True, project=False)


def test_catalogue_is_public(cat):
    assert cat["public"] is True and "project" not in cat
    assert cat["architectures"] and cat["equipment"]
    for eid, e in cat["equipment"].items():
        assert e.get("public") is not False, eid
        for s in e.get("sources") or []:
            if isinstance(s, dict):
                assert s.get("public") is not False, (eid, s.get("key"))
    blob = json.dumps({k: cat[k] for k in ("equipment", "architectures", "storage_sizing", "thermal_config")})
    hits = private_hits(blob)
    assert not hits, f"{len(hits)} private names or leak patterns in the public catalogue"


def test_no_private_default_storage_capacity(cat):
    tb = ((cat.get("storage_sizing") or {}).get("defaults") or {}).get("tb_per_gpu") or {}
    assert tb.get("v") is None


@pytest.mark.parametrize("arch,nodes", [("nvidia-enterprise-ra-hgx-b300", 16), ("nvidia-dgx-superpod-b300-xdr", 72),
                                        ("nvidia-enterprise-ra-gb300-nvl72", 4)])
def test_generate_public_architectures(cat, arch, nodes):
    lay = core.generate({"arch": arch, "nodes": nodes}, cat)
    assert lay["schema"].startswith("sd-dc/rack-layout@")
    assert lay["totals"]["racks"] > 0 and lay["cables"]
    assert all(c["status"] in ("OK", "WARN", "INFO", "SHORT") for c in lay["checks"])


def test_ontology_check_runs(cat, tmp_path):
    lay = core.generate({"arch": "nvidia-enterprise-ra-hgx-b300", "nodes": 16}, cat)
    p = tmp_path / "layout.json"
    p.write_text(json.dumps(lay, default=str))
    spec = importlib.util.spec_from_file_location("check_ontology", CODE / "tools" / "check_ontology.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    layout, rows, unmatched, ov = m.run(p)
    assert rows and ov is not None


def test_overlay_merges_and_marks_private(tmp_path):
    from refarch.catalogue import load_catalogue
    proj = tmp_path / "proj"
    (proj / "equipment").mkdir(parents=True)
    (proj / "equipment" / "example-widget-1u.yaml").write_text(
        "id: example-widget-1u\ncategory: it.passive.blank\nvendor: example\nmodel: widget\nru: 1\nweight_kg: 3\n"
        "power: {nameplate_kw: 0}\npublic: false\n")
    (proj / "defaults.yaml").write_text("storage: {tb_per_gpu: 1.5}\n")
    c = load_catalogue(with_compat=False, project=proj)
    assert c["public"] is False and c["project"] == "proj"
    assert c["equipment"]["example-widget-1u"]["_file"].startswith("project:")
    assert c["project_defaults"]["storage"]["tb_per_gpu"] == 1.5


def test_cabling_rules_load(cat):
    assert cat["cabling_rules"]
    lay = core.generate({"arch": "nvidia-enterprise-ra-hgx-b300", "nodes": 16}, cat)
    out = cabling.optimise(lay, {"rules": cat["cabling_rules"], "placement": {"enabled": False}})
    assert out["trays"]
