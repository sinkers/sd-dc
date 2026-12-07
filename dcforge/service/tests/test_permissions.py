"""Who can see and do what: private data, reviewer-only approval, admin-only roles, CSRF, tokens, usage log."""
import pytest

from refarch_service import db as D
from refarch_service.service import Conflict, Forbidden, NotFound, Unauthorized

from conftest import dev_login

REQ = {"arch": "nvidia-enterprise-ra-hgx-b300", "nodes": 16}
NODE = "supermicro-sys-822gs-nb3rt"
EV = {"url": "https://example.com/ds.pdf", "document": "SYS-822GS datasheet", "page": "2"}


def test_anonymous_cannot_do_anything(svc):
    with pytest.raises(Unauthorized):
        svc.generate(None, REQ)
    with pytest.raises(Unauthorized):
        svc.list_layouts(None)


def test_private_layouts_and_overrides(svc, users):
    a, b = users["alice"], users["bob"]
    lid = svc.generate(a, REQ, save={"title": "mine"})["layout_id"]
    oid = svc.set_override(a, "equipment", NODE, "weight_kg", 130)["id"]
    assert svc.list_layouts(b) == [] and svc.list_overrides(b) == []
    for fn in (lambda: svc.get_layout(b, lid), lambda: svc.delete_layout(b, lid), lambda: svc.share_layout(b, lid),
               lambda: svc.update_layout(b, lid, title="x"), lambda: svc.get_override(b, oid),
               lambda: svc.delete_override(b, oid), lambda: svc.export(b, lid), lambda: svc.explain_check(b, lid, "0"),
               lambda: svc.generate(b, REQ, layout_id=lid)):
        with pytest.raises(NotFound):
            fn()
    # admins do not read private layouts through the API either
    with pytest.raises(NotFound):
        svc.get_layout(users["ada"], lid)
    # a reviewer cannot submit someone else's override
    with pytest.raises(NotFound):
        svc.submit_correction(users["rita"], override_id=oid, basis="published", evidence=EV)


def test_share_link(svc, users):
    a = users["alice"]
    lid = svc.generate(a, REQ, save={"title": "mine"})["layout_id"]
    with pytest.raises(NotFound):
        svc.get_shared("guess")
    tok = svc.share_layout(a, lid)["links"]["share"].split("share=")[1]
    assert svc.get_shared(tok, "summary")["read_only"]
    svc.share_layout(a, lid, enabled=False)
    with pytest.raises(NotFound):
        svc.get_shared(tok)


def test_review_rules(svc, users):
    a, b, rita, ada = users["alice"], users["bob"], users["rita"], users["ada"]
    o = svc.set_override(a, "equipment", NODE, "weight_kg", 130, note="weighed")
    c = svc.submit_correction(a, override_id=o["id"], basis="published", evidence=EV)
    cid = c["id"]
    assert c["old_value"] == 119 and c["new_value"] == 130
    # bob sees nothing of it; alice sees hers; the reviewer sees the queue
    with pytest.raises(NotFound):
        svc.get_correction(b, cid)
    assert svc.list_corrections(b) == []
    assert [x["id"] for x in svc.list_corrections(a)] == [cid]
    with pytest.raises(Forbidden):
        svc.review_queue(b)
    assert [x["id"] for x in svc.review_queue(rita)] == [cid]
    # users cannot approve; nobody approves their own
    with pytest.raises(Forbidden):
        svc.review_correction(b, cid, "approve")
    own = svc.submit_correction(rita, scope="equipment", target=NODE, path="ru", value=9, basis="published",
                                evidence=EV)
    with pytest.raises(Forbidden):
        svc.review_correction(rita, own["id"], "approve")
    with pytest.raises(Exception):
        svc.review_correction(rita, cid, "reject")          # rejection needs a comment
    r = svc.review_correction(rita, cid, "approve", "datasheet p.2 agrees")
    assert r["status"] == "approved" and r["provenance"]["conf"] == "approved-correction"
    assert [t["action"] for t in svc.get_correction(a, cid)["trail"]] == ["correction.submit", "correction.approve"]
    with pytest.raises(Conflict):
        svc.review_correction(ada, cid, "approve")          # already reviewed
    with pytest.raises(Forbidden):
        svc.apply_correction(a, cid)                        # only reviewers apply
    # evidence is required, and a no-op is refused
    with pytest.raises(Exception):
        svc.submit_correction(a, scope="equipment", target=NODE, path="ru", value=9, basis="published", evidence={})
    with pytest.raises(Exception):
        svc.submit_correction(a, scope="equipment", target=NODE, path="weight_kg", value=119, basis="published",
                              evidence=EV)


def test_roles_only_by_admin(svc, users):
    a, rita, ada = users["alice"], users["rita"], users["ada"]
    with pytest.raises(Forbidden):
        svc.set_user(a, a["id"], role="admin")
    with pytest.raises(Forbidden):
        svc.set_user(rita, a["id"], role="reviewer")
    assert svc.set_user(ada, a["id"], role="reviewer")["role"] == "reviewer"
    with pytest.raises(Forbidden):
        svc.list_users(rita)
    with pytest.raises(Forbidden):
        svc.usage(rita)
    roles = [e for e in svc.db.all(D.events, action="user.update")]
    assert roles and roles[-1]["kind"] == "audit"


def test_disabled_user_loses_sessions(svc, users):
    a, ada = users["alice"], users["ada"]
    sid = svc.create_session(a)
    assert svc.user_for_session(sid)["id"] == a["id"]
    svc.set_user(ada, a["id"], disabled=True)
    assert svc.user_for_session(sid) is None
    with pytest.raises(Forbidden):
        svc.sign_in("alice@example.com", sub="dev:alice")


def test_http_csrf_and_tokens(dev_client):
    make, svc = dev_client
    c = dev_login(make, "alice@example.com")
    assert c.get("/api/whoami").json()["user"]["email"] == "alice@example.com"
    # state-changing calls must be JSON and same-origin
    assert c.post("/api/layouts", content="request=x", headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 415
    assert c.post("/api/generate", json={"request": REQ}, headers={"origin": "https://evil.test"}).status_code == 403
    assert c.post("/api/generate", json={"request": REQ}).status_code == 200
    # API token for MCP
    tok = c.post("/api/tokens", json={"name": "laptop"}).json()
    anon = make()
    h = {"authorization": "Bearer " + tok["token"]}
    r = anon.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=h)
    assert r.status_code == 200 and r.json()["result"]["tools"]
    assert anon.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    c.delete(f"/api/tokens/{tok['id']}")
    assert anon.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=h).status_code == 401
    # tokens are stored hashed
    assert tok["token"] not in str(svc.db.all(D.api_tokens))
    # dev mode says so
    assert c.get("/api/meta").json()["warning"] == "DEV LOGIN - NOT FOR PRODUCTION"


def test_reviewer_http_flow(dev_client):
    make, svc = dev_client
    alice = dev_login(make, "alice@example.com")
    rita = dev_login(make, "rita@example.com", "reviewer")
    o = alice.post("/api/overrides", json={"scope": "equipment", "target": NODE, "path": "weight_kg", "value": 130}).json()
    c = alice.post("/api/corrections", json={"override_id": o["id"], "basis": "published", "evidence": EV}).json()
    assert alice.post(f"/api/corrections/{c['id']}/review", json={"decision": "approve"}).status_code == 403
    assert rita.get("/api/corrections/queue").json()[0]["id"] == c["id"]
    r = rita.post(f"/api/corrections/{c['id']}/review", json={"decision": "reject", "comment": "datasheet says 119"})
    assert r.json()["status"] == "rejected"
    assert alice.get(f"/api/corrections/{c['id']}").json()["review_comment"] == "datasheet says 119"


def test_usage_log_and_retention(svc, users):
    a, ada = users["alice"], users["ada"]
    svc.generate(a, REQ)
    ev = svc.db.all(D.events, action="generate")
    assert ev and ev[0]["detail"] == {"arch": REQ["arch"], "nodes": 16, "overrides": 0}
    u = svc.usage(ada, 1)
    assert any(x["email"] == "alice@example.com" and x["actions"].get("generate") for x in u["users"])
    # age the usage rows past retention; audit rows stay
    svc.db.update(D.events, {"kind": "usage"}, at="2000-01-01T00:00:00.000000Z")
    svc.db.update(D.events, {"kind": "audit"}, at="2000-01-01T00:00:00.000000Z")
    svc.purge(ada)
    assert svc.db.count(D.events, kind="usage") == 0
    assert svc.db.count(D.events, kind="audit") > 0
