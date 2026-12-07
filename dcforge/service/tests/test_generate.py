"""Generate through the service equals core.generate with the same request (and the same overrides applied by hand)."""
import copy
import json

from refarch_service import mcp
from refarch_service.catalogue import core

REQ = {"arch": "nvidia-enterprise-ra-hgx-b300", "nodes": 16}
NODE = "supermicro-sys-822gs-nb3rt"


def strip(layout):
    out = dict(layout)
    out.pop("service_overrides", None)
    out.pop("catalogue_version", None)
    return json.loads(json.dumps(out, sort_keys=True))


def norm(layout):
    return json.loads(json.dumps(layout, sort_keys=True))


def test_no_overrides_equals_core(svc, users, catalogue):
    got = svc.generate(users["alice"], REQ)["layout"]
    assert got["service_overrides"] == []
    assert strip(got) == norm(core.generate(REQ, catalogue.data))


def test_overrides_equal_core_with_same_request_overrides(svc, users, catalogue):
    a = users["alice"]
    o1 = svc.set_override(a, "equipment", NODE, "electrical.max_system_w", 14300, note="vendor email 3 Dec")
    o2 = svc.set_override(a, "rule", None, "power.distribution_factor", 1.25)
    before = json.dumps(catalogue.data["equipment"][NODE], sort_keys=True)
    got = svc.generate(a, REQ)["layout"]
    day = o1["updated_at"][:10]
    req = dict(REQ, overrides=[
        {"target": f"equipment:{NODE}.electrical.max_system_w", "value": 14300,
         "note": f"override #{o1['id']} {day}; vendor email 3 Dec", "by": "alice@example.com"},
        {"target": "rule:power.distribution_factor", "value": 1.25, "note": f"override #{o2['id']} {day}",
         "by": "alice@example.com"}])
    assert strip(got) == norm(core.generate(req, catalogue.data))
    # visible in the figures and their basis; the shared catalogue is untouched
    p = got["equipment_power"][NODE]
    # core keeps a user figure out of the vendor max-demand sum but says so in the basis
    assert p["basis"]["max_demand_kw"].startswith("user") and "14300" in p["basis"]["max_demand_kw"]
    assert abs(p["distribution_kw"] - p["nameplate_kw"] * 1.25) < 0.01
    assert all(o["applied"] for o in got["overrides"])
    assert json.dumps(catalogue.data["equipment"][NODE], sort_keys=True) == before
    assert {o["provenance"]["conf"] for o in got["service_overrides"]} == {"user"}
    assert got["provenance_summary"]["counts"].get("user")


def test_other_users_overrides_do_not_leak(svc, users, catalogue):
    svc.set_override(users["alice"], "equipment", NODE, "electrical.max_system_w", 14300)
    bob = svc.generate(users["bob"], REQ)["layout"]
    assert strip(bob) == json.loads(json.dumps(core.generate(REQ, catalogue.data), sort_keys=True))


def test_per_layout_override_and_inline(svc, users):
    a = users["alice"]
    l1 = svc.generate(a, REQ, save={"title": "one"})["layout_id"]
    l2 = svc.generate(a, REQ, save={"title": "two"})["layout_id"]
    svc.set_override(a, "rule", None, "power.distribution_factor", 1.5, layout_id=l1)
    svc.update_layout(a, l1, regenerate=True)
    svc.update_layout(a, l2, regenerate=True)
    f1 = svc.get_layout(a, l1, "overrides")["data"]
    f2 = svc.get_layout(a, l2, "overrides")["data"]
    assert len(f1) == 1 and f2 == []
    inline = svc.generate(a, REQ, overrides=[{"scope": "rule", "path": "power.distribution_factor", "value": 1.3}])
    assert inline["layout"]["overrides"][0]["value"] == 1.3


def test_private_equipment_only_for_owner(svc, users):
    a = users["alice"]
    r = svc.add_private_equipment(a, {"category": "it.network.switch.ethernet", "model": "My Switch", "ru": 1,
                                      "power": {"nameplate_kw": 0.5}})
    assert r["equipment_id"].startswith(f"u{a['id']}-")
    assert svc.search_equipment(a, "my switch")
    assert not svc.search_equipment(users["bob"], "my switch")


def test_mcp_tools(svc, users):
    a = users["alice"]
    tools = mcp.handle(svc, a, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"list_architectures", "list_servers", "compatibility", "generate_layout", "get_layout", "explain_check",
            "override", "submit_correction", "export"} <= names

    def call(name, **args):
        r = mcp.handle(svc, a, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                "params": {"name": name, "arguments": args}})["result"]
        assert not r["isError"], r
        return r["structuredContent"]

    assert call("list_architectures")["items"]
    assert call("list_servers", gpu="b300", arch="nvidia-enterprise-ra-hgx-b300")["items"]
    g = call("generate_layout", request=REQ, title="mcp")
    lid = g["layout_id"]
    assert g["summary"]["totals"]["gpu_nodes"] == 16
    assert call("get_layout", id=lid, part="checks")["data"]
    assert call("explain_check", id=lid, check="0")["index"] == 0
    assert call("export", id=lid, format="request")["filename"].startswith("request-")
    o = call("override", scope="equipment", target=NODE, path="weight_kg", value=125, note="scale")
    assert o["value"] == 125
    c = call("submit_correction", override_id=o["id"], basis="published",
             evidence={"url": "https://example.com/ds.pdf", "page": "3"})
    assert c["status"] == "submitted"
    # export formats not built yet answer clearly
    r = mcp.handle(svc, a, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "export", "arguments": {"id": lid, "format": "pdf"}}})["result"]
    assert r["isError"] and "not available yet" in r["content"][0]["text"]
