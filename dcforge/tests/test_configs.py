"""Saved-config list logic (tools/viewer/static/configs.js, WORKFLOWS.md section 3), run in node.

    python3 -m pytest dcforge/tests/test_configs.py        (skips when node is not installed)
"""
import json
import pathlib
import shutil
import subprocess

import pytest

JS = pathlib.Path(__file__).resolve().parent.parent / "tools" / "viewer" / "static" / "configs.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")

HARNESS = """
const C = require(%s);
class Mem { constructor() { this.d = {}; } getItem(k) { return k in this.d ? this.d[k] : null; } setItem(k, v) { this.d[k] = String(v); } }
const s = new Mem(), out = {};
const req = {arch: 'nvidia-dgx-superpod-b300-xdr', sus: 1, mgmt: {deploy: 'virtualised'}};
const a = C.upsert(s, {request: req}, 1000);
const b = C.upsert(s, {title: 'Second', request: {arch: 'x', nodes: 16}}, 2000);
out.default_title = a.title; out.store = a.store; out.count = C.load(s).length;
const a2 = C.upsert(s, {id: a.id, request: Object.assign({}, req, {sus: 2})}, 3000);
out.update_same_id = a2.id === a.id && C.load(s).length === 2 && C.get(s, a.id).request.sus === 2 && a2.title === a.title;
out.rename = C.rename(s, b.id, '  Renamed ', 4000).title;
out.rename_blank = C.rename(s, b.id, '   ');
const srv = [{id: 7, title: 'On account', request: req, created_at: '2026-12-08T00:00:00Z', updated_at: 1.5, stale: true}];
const m = C.merged(s, srv);
out.merged = m.map(c => [c.title, c.store]);
out.href_browser = C.href(m.find(c => c.store === 'browser'));
out.href_account = C.href(m.find(c => c.store === 'account'));
out.href_new = C.href(null);
out.href_site = C.href({kind: 'site', id: 'z', request: {}});
out.removed = C.remove(s, a.id); out.removed_again = C.remove(s, a.id); out.after = C.load(s).length;
s.setItem(C.KEY, 'not json'); out.corrupt = C.load(s).length;
let threw = false; try { C.upsert(s, {title: 'no request'}); } catch (e) { threw = true; } out.needs_request = threw;
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def out():
    r = subprocess.run([NODE, "-e", HARNESS % json.dumps(str(JS))], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_new_config_gets_a_default_title_and_browser_store(out):
    assert out["default_title"] == "nvidia-dgx-superpod-b300-xdr · 1 SU · virtualised"
    assert out["store"] == "browser" and out["count"] == 2


def test_upsert_same_id_updates_in_place(out):
    assert out["update_same_id"] is True


def test_rename_trims_and_rejects_blank(out):
    assert out["rename"] == "Renamed" and out["rename_blank"] is None


def test_merged_newest_first_with_store_labels(out):
    # browser configs updated at 3000 ms and 4000 ms; the account row at 1.5 s = 1500 ms
    assert out["merged"] == [["Renamed", "browser"], ["nvidia-dgx-superpod-b300-xdr · 1 SU · virtualised", "browser"],
                             ["On account", "account"]]


def test_hrefs_open_the_right_tool(out):
    assert out["href_browser"].startswith("builder.html#cfg=")
    assert out["href_account"] == "builder.html#layout=7"
    assert out["href_new"] == "builder.html#new"
    assert out["href_site"] == "#site"  # approach 3 is not implemented: stays on the home page


def test_remove_and_corrupt_storage(out):
    assert out["removed"] is True and out["removed_again"] is False and out["after"] == 1
    assert out["corrupt"] == 0 and out["needs_request"] is True
