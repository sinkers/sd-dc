"""Management clusters, hypervisor host load and the physical server list (TOOLKIT.md section 11.1).

    DCFORGE_DATA=<dcforge-data checkout> python3 -m pytest dcforge/tests/test_clusters.py
"""
import copy
import os
import pathlib
import sys

import pytest

CODE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE / "tools"))

from refarch import core, paths  # noqa: E402

try:
    DATA = paths.data_root()
except paths.DataNotFound:
    DATA = None

pytestmark = pytest.mark.skipif(DATA is None, reason="set DCFORGE_DATA to a dcforge-data checkout")
ARCH = "nvidia-dgx-superpod-b300-xdr"


@pytest.fixture(scope="module")
def cat():
    os.environ.pop("DCFORGE_PROJECT", None)
    os.environ.pop("REFARCH_PROJECT", None)
    from refarch.catalogue import load_catalogue
    return load_catalogue(with_compat=False, project=False)


@pytest.fixture(scope="module")
def virt(cat):
    return core.generate({"arch": ARCH, "nodes": 72, "mgmt": {"deploy": "virtualised", "hypervisor": "proxmox-ve"}}, cat)


@pytest.fixture(scope="module")
def bare(cat):
    return core.generate({"arch": ARCH, "nodes": 72}, cat)


def test_every_vm_in_exactly_one_cluster(virt):
    m = virt["mgmt"]
    assert m["vms"]
    seen = [mb["vm"] for c in m["clusters"] for mb in c["members"] if mb["vm"]]
    assert sorted(seen) == sorted(v["name"] for v in m["vms"])  # every VM once, no VM twice
    for c in m["clusters"]:
        assert c["kind"] and c["grouping"]["conf"] == "derived" and c["ha"]["conf"] in ("derived", "unpublished", "published")


def test_hypervisor_host_sums(virt):
    m = virt["mgmt"]
    hh = m["hypervisor_hosts"]
    assert len(hh["hosts"]) == hh["count"]
    assert sum(len(h["vms"]) for h in hh["hosts"]) == len(m["vms"])
    for h in hh["hosts"]:
        vms = [v for v in m["vms"] if v["host"] == h["host"]]
        assert h["load"]["vcpu"] == sum(v["vcpu"] or 0 for v in vms)
        assert h["load"]["ram_gb"] == sum(v["ram_gb"] or 0 for v in vms)
        assert all(v["host_device"] == h["device"] for v in vms)
        flagged = any(c["check"] == f"mgmt: hypervisor host {h['host']} capacity" for c in m["checks"])
        assert h["fits"] or flagged
        assert (h["load"]["ram_gb"] <= h["usable"]["ram_gb"] and h["load"]["vcpu"] <= h["usable"]["vcpu"]) or flagged


def test_overloaded_host_and_shared_replicas_are_flagged(virt, cat):
    lay = copy.deepcopy(virt)
    m = lay["mgmt"]
    first = m["hypervisor_hosts"]["hosts"][0]
    for v in m["vms"]:  # every VM onto one host, oversized (the management VMs alone fit one host): replicas share it
        v["host"], v["host_device"] = first["host"], first["device"]
        v["vcpu"] = (v.get("vcpu") or 0) + first["usable"]["vcpu"]
    for i in m["instances"]:
        if i["placement"] == "vm":
            i["host"], i["host_device"] = first["host"], first["device"]
    checks = core.plan_clusters(lay, cat)
    names = {c["check"]: c["status"] for c in checks}
    assert names.get(f"mgmt: hypervisor host {first['host']} capacity") == "SHORT"
    assert any(k.startswith("mgmt: anti-affinity ") for k in names)
    assert not next(h for h in m["hypervisor_hosts"]["hosts"] if h["host"] == first["host"])["fits"]


def test_replicas_on_distinct_hosts(virt):
    for c in virt["mgmt"]["clusters"]:
        if c["placement"] == "vm" and len(c["members"]) > 1:
            assert c["anti_affinity"]["ok"], c["id"]


def test_physical_list_covers_every_mgmt_server(virt, bare):
    for lay in (virt, bare):
        ids = {p["device"] for p in lay["mgmt"]["physical"]}
        mg_devs = {d["id"] for d in lay["devices"] if d["role"] in core.MGMT_DEVICE_ROLES}
        assert mg_devs and mg_devs <= ids
        assert {h["device"] for h in lay["software"]["hosts"]} <= ids
    kinds = {p["kind"] for p in virt["mgmt"]["physical"]}
    assert {"hypervisor", "appliance"} <= kinds  # Proxmox hosts and the UFM appliances
    hv = [p for p in virt["mgmt"]["physical"] if p["kind"] == "hypervisor"]
    assert len(hv) == virt["mgmt"]["hypervisor_hosts"]["count"]
    assert all(p["runs"][0]["as"] == "hypervisor" for p in hv)
    assert sum(len(p["vms"]) for p in hv) == len(virt["mgmt"]["vms"])


def test_bare_metal_clusters_have_device_members(bare):
    m = bare["mgmt"]
    assert not m["vms"] and m["clusters"]
    devs = {d["id"] for d in bare["devices"]}
    for c in m["clusters"]:
        assert c["placement"] in ("bare-metal", "appliance")
        for mb in c["members"]:
            assert mb["vm"] is None
            if c["placement"] == "bare-metal":
                assert mb["device"] in devs, (c["id"], mb)


def test_same_logical_clusters_in_both_modes(virt, bare):
    assert {c["id"] for c in virt["mgmt"]["clusters"]} == {c["id"] for c in bare["mgmt"]["clusters"]}


def test_ha_kinds_from_catalogue_notes(bare):
    cl = {c["id"]: c for c in bare["mgmt"]["clusters"]}
    assert cl["mission_control/bcm-head"]["kind"] == "active-standby"
    k8s = cl["mission_control/admin-k8s"]
    assert k8s["kind"] == "k8s" and k8s["ha"]["quorum"] == 2 and k8s["ha"]["tolerates"] == 1
    assert {"netq_nvue", "nmx"} <= {t["tool"] for t in k8s["tools"]}
    assert cl["ufm/ufm-enterprise"]["kind"] == "ha-pair"
    for c in cl.values():
        if c["ha"]["conf"] == "unpublished":
            assert "not published" in c["ha"]["basis"]


CLUSTER_STACK = {"mission_control/slurm", "mission_control/user-k8s-runai"}


def test_cluster_stack_not_planned(virt, bare):
    """Slurm and user Kubernetes / Run:ai are the cluster stack: listed as RA candidates, never sized or placed."""
    for lay in (virt, bare):
        m = lay["mgmt"]
        cs = m["cluster_stack"]
        assert cs["status"] == "not defined"
        assert {f"{c['tool']}/{c['role']}" for c in cs["candidates"]} == CLUSTER_STACK
        assert not CLUSTER_STACK & {c["id"] for c in m["clusters"]}
        assert not CLUSTER_STACK & {f"{i['tool']}/{i['role']}" for i in m["instances"]}
        assert not any(v["role"] in ("slurm", "user-k8s-runai") for v in m["vms"])
    assert "management stack only" in virt["mgmt"]["hypervisor_hosts"]["scope"]
    # bare metal: the RA's Slurm login servers stay in the racks, marked as cluster stack with nothing planned on them
    login = [p for p in bare["mgmt"]["physical"] if p["kind"] == "cluster-stack"]
    assert login and all(not p["runs"] for p in login)
    assert {p["device"] for p in login} == {h["device"] for h in bare["mgmt"]["cluster_stack"]["ra_hosts"]}
    # the admin Kubernetes cluster stays a management service
    assert "mission_control/admin-k8s" in {c["id"] for c in bare["mgmt"]["clusters"]}


def test_unpublished_vcpu_is_none_not_zero(virt):
    bcm = [v for v in virt["mgmt"]["vms"] if v["role"] == "bcm-head"]
    assert bcm and all(v["vcpu"] is None for v in bcm)  # BCM publishes no core count
