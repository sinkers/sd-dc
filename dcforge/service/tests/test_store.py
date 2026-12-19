"""The data-layer interface, run against every store: SQLite always, DynamoDB Local when REFARCH_TEST_DYNAMODB is set.

These pin the behaviour the service relies on, so a new store (db_dynamo.py today) is checked call by call.
"""
import os
import random

import pytest

from refarch_service import db as D

from conftest import DDB, _db_url

STORES = ["sqlite"] + (["dynamodb"] if DDB else [])


@pytest.fixture(params=STORES)
def store(request, tmp_path):
    if request.param == "sqlite":
        yield D.open_db(f"sqlite:///{tmp_path}/s.sqlite")
        return
    db = D.open_db(_db_url(tmp_path, "s"))
    yield db
    db.drop_table()


def _user(db, email, sub=None):
    return db.insert(D.users, email=email, name=email.split("@")[0], sub=sub, role="user", created_at=D.now())


def test_open_db_picks_store(tmp_path):
    assert isinstance(D.open_db(f"sqlite:///{tmp_path}/x.sqlite"), D.SqlDB)
    if DDB:
        from refarch_service.db_dynamo import DynamoDB
        assert isinstance(D.open_db(_db_url(tmp_path, "x")), DynamoDB)


def test_insert_defaults_and_autoincrement(store):
    a, b = _user(store, "a@example.com"), _user(store, "b@example.com")
    assert b > a
    u = store.one(D.users, id=a)
    assert u["role"] == "user" and u["disabled"] is False and u["hd"] is None
    assert store.one(D.users, email="b@example.com")["id"] == b
    assert store.count(D.users) == 2


def test_unique_values_are_enforced_and_released(store):
    uid = _user(store, "a@example.com", sub="g-1")
    with pytest.raises(Exception):
        _user(store, "a@example.com")
    with pytest.raises(Exception):
        _user(store, "other@example.com", sub="g-1")
    store.update(D.users, {"id": uid}, email="new@example.com")
    assert store.one(D.users, email="a@example.com") is None
    assert store.one(D.users, email="new@example.com")["id"] == uid
    _user(store, "a@example.com")                 # the old value is free again
    assert store.delete(D.users, id=uid) == 1
    _user(store, "new@example.com")               # and so is a deleted row's


def test_share_token_lookup_follows_updates(store):
    uid = _user(store, "a@example.com")
    t = D.now()
    lid = store.insert(D.layouts, owner_id=uid, title="x", request={"arch": "a"}, created_at=t, updated_at=t)
    store.update(D.layouts, {"id": lid}, share_token="tok1", visibility="link")
    assert store.one(D.layouts, share_token="tok1")["id"] == lid
    store.update(D.layouts, {"id": lid}, share_token=None, visibility="private")
    assert store.one(D.layouts, share_token="tok1") is None
    assert store.one(D.layouts, id=lid)["share_token"] is None


def test_json_bool_and_none_round_trip(store):
    uid = _user(store, "a@example.com")
    t = D.now()
    val = {"a": [1, 2.5, None, "x"], "b": {"c": True}}
    oid = store.insert(D.overrides, owner_id=uid, scope="equipment", target="e1", path=["p", "q"], value=val,
                       note=None, evidence=None, layout_id=None, active=True, created_at=t, updated_at=t)
    r = store.one(D.overrides, id=oid)
    assert r["value"] == val and r["path"] == ["p", "q"] and r["active"] is True and r["layout_id"] is None
    store.update(D.overrides, {"id": oid}, value=0, note="n")
    r = store.one(D.overrides, id=oid)
    assert r["value"] == 0 and r["note"] == "n"


def test_owner_lists_and_order(store):
    a, b = _user(store, "a@example.com"), _user(store, "b@example.com")
    ids = []
    for i, ts in enumerate(("2026-01-01T00:00:00.000000Z", "2026-03-01T00:00:00.000000Z",
                            "2026-02-01T00:00:00.000000Z")):
        ids.append(store.insert(D.layouts, owner_id=a, title=str(i), request={}, created_at=ts, updated_at=ts))
    store.insert(D.layouts, owner_id=b, title="b", request={}, created_at=D.now(), updated_at=D.now())
    assert [r["id"] for r in store.all(D.layouts, order="-updated_at", owner_id=a)] == [ids[1], ids[2], ids[0]]
    assert [r["id"] for r in store.all(D.layouts, order="id", owner_id=a)] == ids
    assert len(store.all(D.layouts, order="id", limit=2, owner_id=a)) == 2
    assert store.count(D.layouts, owner_id=b) == 1


def test_named_override_queries(store):
    uid = _user(store, "a@example.com")
    t = D.now()

    def ov(target, layout_id, active=True):
        return store.insert(D.overrides, owner_id=uid, scope="equipment", target=target, path=["x"], value=1,
                            layout_id=layout_id, active=active, created_at=t, updated_at=t)
    g, l7, l8, off = ov("e1", None), ov("e1", 7), ov("e1", 8), ov("e1", None, active=False)
    assert {r["id"] for r in store.active_overrides(uid, None)} == {g}
    assert {r["id"] for r in store.active_overrides(uid, 7)} == {g, l7}
    assert {r["id"] for r in store.overrides_at(uid, "equipment", "e1", None)} == {g}
    assert {r["id"] for r in store.overrides_at(uid, "equipment", "e1", 8)} == {l8}
    assert store.overrides_at(uid, "equipment", "e2", None) == []
    assert off not in {r["id"] for r in store.active_overrides(uid, 8)}


def test_correction_queue_by_status(store):
    a, b = _user(store, "a@example.com"), _user(store, "b@example.com")
    t = D.now()

    def corr(uid, status):
        return store.insert(D.corrections, submitter_id=uid, scope="equipment", target="e", path=["x"], new_value=1,
                            basis="published", evidence={"url": "u"}, status=status, created_at=t)
    c1, c2, c3 = corr(a, "submitted"), corr(b, "submitted"), corr(a, "approved")
    assert [r["id"] for r in store.list_corrections(status="submitted")] == [c1, c2]
    assert [r["id"] for r in store.list_corrections(submitter_id=a)] == [c1, c3]
    assert [r["id"] for r in store.list_corrections()] == [c1, c2, c3]
    store.update(D.corrections, {"id": c1}, status="approved", reviewer_id=b)
    assert [r["id"] for r in store.list_corrections(status="submitted")] == [c2]
    assert [r["id"] for r in store.list_corrections(status="approved")] == [c1, c3]


def test_events_trail_usage_and_purge(store):
    uid = _user(store, "a@example.com")
    store.event("generate", user_id=uid)
    store.event("generate", user_id=uid)
    store.event("correction.submit", user_id=uid, kind="audit", object_kind="correction", object_id=5)
    trail = store.all(D.events, order="id", object_kind="correction", object_id="5")
    assert [e["action"] for e in trail] == ["correction.submit"]
    counts = {(r["user_id"], r["action"]): r["n"] for r in store.usage_counts(D.ago(1))}
    assert counts == {(uid, "generate"): 2, (uid, "correction.submit"): 1}
    store.update(D.events, {"kind": "usage"}, at="2000-01-01T00:00:00.000000Z")
    assert store.usage_counts(D.ago(1)) and all(r["action"] != "generate" for r in store.usage_counts(D.ago(1)))
    assert store.purge(30, 0) == 2
    assert store.count(D.events, kind="usage") == 0 and store.count(D.events, kind="audit") == 1


def test_layout_blob_larger_than_an_item(store):
    rnd = random.Random(1)
    layout = {"devices": [{"id": i, "noise": "%032x" % rnd.getrandbits(128)} for i in range(30000)]}
    h = store.put_layout(layout)
    assert store.put_layout(layout) == h            # content-addressed: same layout, same hash, no second copy
    assert store.get_layout(h) == layout
    assert store.get_layout("0" * 64) is None


def test_sessions(store):
    uid = _user(store, "a@example.com")
    store.insert(D.sessions, id_hash="h1", user_id=uid, created_at=D.now(), expires_at=D.later(14))
    s = store.one(D.sessions, id_hash="h1")
    assert s["user_id"] == uid and s["dev"] is False
    assert store.delete(D.sessions, user_id=uid) == 1
    assert store.one(D.sessions, id_hash="h1") is None


@pytest.mark.skipif(not DDB, reason="DynamoDB Local not configured (REFARCH_TEST_DYNAMODB)")
def test_dynamodb_items_ttl_and_index_keys(tmp_path):
    db = D.open_db(_db_url(tmp_path, "k"))
    try:
        uid = _user(db, "a@example.com")
        db.insert(D.sessions, id_hash="h1", user_id=uid, created_at=D.now(), expires_at=D.later(1))
        it = db.table.get_item(Key={"PK": "sessions#h1", "SK": "ROW"})["Item"]
        assert int(it["ttl"]) > 0 and it["GSI1PK"] == f"sessions#user_id#{uid}"
        assert db.table.get_item(Key={"PK": "users#email#a@example.com", "SK": "UNIQ"})["Item"]["ref"] == uid
        with pytest.raises(NotImplementedError):
            db.query(None)
    finally:
        db.drop_table()
