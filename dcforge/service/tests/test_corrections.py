"""Approved correction -> YAML patch -> commit or branch + PR on a temporary git repo, and back through the catalogue."""
import json
import os
import pathlib
import shutil
import stat
import subprocess

import pytest
import yaml

from refarch_service import gitapply
from refarch_service.catalogue import core
from refarch import paths
from refarch_service.service import Conflict

NODE = "supermicro-sys-822gs-nb3rt"
NODE_FILE = "catalogue/models/supermicro/sys-822gs-nb3rt.yaml"
ARCH = "nvidia-enterprise-ra-hgx-b300"
ARCH_FILE = f"catalogue/architectures/{ARCH}.yaml"
REQ = {"arch": ARCH, "nodes": 16}
EV = {"url": "https://www.supermicro.com/datasheet/SYS-822GS-NB3RT.pdf", "document": "SYS-822GS-NB3RT datasheet",
      "page": "2", "note": "net weight with rails", "public": True}


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """A bare 'GitHub' remote (the data repo) with branch main holding two real catalogue files, and the service's clone."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(remote), str(seed))
    for rel in (NODE_FILE, ARCH_FILE):
        dst = seed / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(paths.data_root() / rel, dst)
    git(seed, "checkout", "-q", "-B", "main")
    git(seed, "add", ".")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", "origin", "main")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(remote), str(clone))
    return remote, clone, tmp_path


def remote_file(tmp_path, remote, branch, rel):
    out = tmp_path / "check"
    if out.exists():
        shutil.rmtree(out)
    git(tmp_path, "clone", "-q", "-b", branch, str(remote), str(out))
    return (out / rel).read_text(), git(out, "log", "-1", "--format=%B")


def approved(svc, users, scope="equipment", target=NODE, path="weight_kg", value=130):
    a, rita = users["alice"], users["rita"]
    o = svc.set_override(a, scope, target, path, value, note="weighed on site")
    c = svc.submit_correction(a, override_id=o["id"], basis="published", evidence=EV)
    return svc.review_correction(rita, c["id"], "approve", "matches the datasheet")


def test_commit_mode_round_trip(svc, users, repo, catalogue):
    remote, clone, tmp = repo
    svc.settings.git_repo, svc.settings.apply_mode = str(clone), "commit"
    c = approved(svc, users)
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "applied", done.get("apply_error")
    text, msg = remote_file(tmp, remote, "main", NODE_FILE)
    assert len(done["applied_ref"]) == 40
    assert f"Correction-Id: {c['id']}" in msg and "Approved-by: rita@example.com" in msg
    doc = yaml.safe_load(text)
    key = f"corr-{c['id']}"
    assert doc["weight_kg"]["v"] == 130 and doc["weight_kg"]["conf"] == "published" and doc["weight_kg"]["src"] == [key]
    assert "approved-correction" in doc["weight_kg"]["note"]
    src = [s for s in doc["sources"] if s["key"] == key][0]
    assert src["url"] == EV["url"] and "rita@example.com" in src["note"]
    # the rest of the file is untouched apart from the field and the new source (comments and order kept)
    orig = (paths.data_root() / NODE_FILE).read_text().splitlines()
    new = text.splitlines()
    import difflib
    removed = [ln for ln in difflib.unified_diff(orig, new, lineterm="", n=0)
               if ln.startswith("-") and not ln.startswith("---")]
    assert removed == ["-weight_kg: 119"]          # one line replaced; the rest is additions
    # validator: no new errors
    assert set(gitapply.model_errors(text)) <= set(gitapply.model_errors("\n".join(orig)))
    # back through the catalogue loader: the published value is now 130 with conf published, src corr-N ...
    from refarch.catalogue import unwrap
    prov = {}
    item = unwrap(yaml.safe_load(text), prov)
    assert item["weight_kg"] == 130 and prov["weight_kg"]["src"] == [key]
    item = json.loads(json.dumps(item, default=str))
    item["_prov"], item["_file"] = prov, NODE_FILE
    cat = dict(catalogue.data, equipment=dict(catalogue.data["equipment"], **{NODE: item}))
    rebuilt = core.generate(REQ, cat)
    # ... and a layout from the rebuilt catalogue has the same weights as alice's layout with her override
    mine = svc.generate(users["alice"], REQ)["layout"]
    assert rebuilt["totals"]["weight_kg"] == mine["totals"]["weight_kg"]
    assert [r["totals"]["weight_kg"] for r in rebuilt["racks"]] == [r["totals"]["weight_kg"] for r in mine["racks"]]
    # bob (no override) sees the old catalogue until it is rebuilt and reloaded
    assert svc.generate(users["bob"], REQ)["layout"]["totals"]["weight_kg"] != rebuilt["totals"]["weight_kg"]


def test_pr_mode_with_fake_gh(svc, users, repo):
    remote, clone, tmp = repo
    log = tmp / "gh-args.json"
    gh = tmp / "gh"
    gh.write_text(f"#!/bin/sh\npython3 -c 'import json,sys; json.dump(sys.argv[1:], open(\"{log}\", \"w\"))' \"$@\"\n"
                  "echo https://github.com/example/dcforge-data/pull/42\n")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    svc.settings.git_repo, svc.settings.apply_mode, svc.settings.gh_bin = str(clone), "pr", str(gh)
    svc.settings.gh_token = "ghp_not_a_real_token"
    c = approved(svc, users, "architecture", ARCH, "facility.compute_rack_kw", 132)
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "applied", done.get("apply_error")
    assert done["applied_ref"] == "https://github.com/example/dcforge-data/pull/42"
    args = json.loads(log.read_text())
    assert args[:2] == ["pr", "create"] and args[args.index("--base") + 1] == "main"
    assert args[args.index("--repo") + 1] == "sinkers/dcforge-data"
    branch = args[args.index("--head") + 1]
    assert branch == f"refarch/correction-{c['id']}"
    text, msg = remote_file(tmp, remote, branch, ARCH_FILE)
    doc = yaml.safe_load(text)
    assert doc["facility"]["compute_rack_kw"] == 132
    assert doc["corrections"][-1]["id"] == f"corr-{c['id']}" and doc["corrections"][-1]["basis"] == "published"
    assert doc["corrections"][-1]["old"] == 65
    assert "compute_rack_kw: 132" in text and text.count("\n") - (paths.data_root() / ARCH_FILE).read_text().count("\n") < 15
    # base branch untouched until a maintainer merges
    base_text, _ = remote_file(tmp, remote, "main", ARCH_FILE)
    assert base_text == (paths.data_root() / ARCH_FILE).read_text()
    # the token never lands in the repo config or the remote URL
    assert "ghp_not_a_real_token" not in (clone / ".git" / "config").read_text()
    # no worktree or local branch left behind
    assert git(clone, "worktree", "list").count("\n") == 0 and branch not in git(clone, "branch")
    trail = [t["action"] for t in svc.get_correction(users["alice"], c["id"])["trail"]]
    assert trail == ["correction.submit", "correction.approve", "correction.apply"]


def test_apply_failure_then_retry(svc, users, repo):
    remote, clone, tmp = repo
    svc.settings.git_repo, svc.settings.apply_mode = str(tmp / "missing"), "commit"
    c = approved(svc, users)
    r = svc.apply_correction(users["rita"], c["id"])
    assert r["status"] == "apply_failed" and r["apply_error"]
    svc.settings.git_repo = str(clone)
    assert svc.apply_correction(users["rita"], c["id"])["status"] == "applied"
    with pytest.raises(Conflict):
        svc.apply_correction(users["rita"], c["id"])


def test_rule_corrections_are_manual(svc, users):
    c = approved(svc, users, "rule", None, "power.distribution_factor", 1.25)
    assert c["old_value"] == 1.125
    with pytest.raises(Conflict):
        svc.apply_correction(users["rita"], c["id"])
    assert svc.mark_applied(users["rita"], c["id"], "abc1234")["status"] == "applied"


def test_unapproved_cannot_apply(svc, users):
    a = users["alice"]
    o = svc.set_override(a, "equipment", NODE, "weight_kg", 131)
    c = svc.submit_correction(a, override_id=o["id"], basis="published", evidence=EV)
    with pytest.raises(Conflict):
        svc.apply_correction(users["rita"], c["id"])
