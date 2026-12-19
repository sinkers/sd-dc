"""Thin data layer (TOOLKIT.md section 13.3).

Two stores sit behind one interface, chosen by the URL given to `open_db`:

- `SqlDB`: SQLAlchemy Core, Postgres in production, SQLite in dev and tests.
- `DynamoDB` (`db_dynamo.py`, URL `dynamodb://<table>?region=..&endpoint=..`): one DynamoDB table for serverless
  deployments.

The interface is the generic table calls (`insert`, `one`, `all`, `update`, `delete`, `count`), the layout blob
store, events and purge, plus four named queries (`active_overrides`, `overrides_at`, `list_corrections`,
`usage_counts`). The service never builds SQL itself, so a store only has to implement this class's methods.
`order=` is a column name, `-name` for descending.

Timestamps are ISO-8601 UTC text so every store sorts and compares them the same way. JSON columns use the generic
JSON type (json on Postgres, text on SQLite). `create_all` makes the schema; Alembic comes with the first change
after go-live.
"""
from __future__ import annotations

import datetime as _dt
import gzip
import hashlib
import json

from sqlalchemy import (JSON, Boolean, Column, ForeignKey, Integer, LargeBinary, MetaData, String, Table, Text,
                        create_engine, delete, func, insert, or_, select, update)
from sqlalchemy.pool import StaticPool

md = MetaData()

users = Table(
    "users", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("email", String(320), unique=True, nullable=False),
    Column("name", String(200)),
    Column("sub", String(255), unique=True),
    Column("hd", String(255)),
    Column("role", String(16), nullable=False, default="user"),
    Column("disabled", Boolean, nullable=False, default=False),
    Column("created_at", String(32), nullable=False),
    Column("last_login_at", String(32)),
)

sessions = Table(
    "sessions", md,
    Column("id_hash", String(64), primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("created_at", String(32), nullable=False),
    Column("expires_at", String(32), nullable=False),
    Column("dev", Boolean, nullable=False, default=False),
)

api_tokens = Table(
    "api_tokens", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("name", String(200)),
    Column("token_hash", String(64), unique=True, nullable=False),
    Column("created_at", String(32), nullable=False),
    Column("last_used_at", String(32)),
    Column("revoked_at", String(32)),
)

layout_blobs = Table(
    "layout_blobs", md,
    Column("hash", String(64), primary_key=True),
    Column("gz", LargeBinary, nullable=False),
    Column("size", Integer, nullable=False),
    Column("created_at", String(32), nullable=False),
)

layouts = Table(
    "layouts", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("title", String(300)),
    Column("request", JSON, nullable=False),
    Column("overrides", JSON),
    Column("layout_hash", String(64), ForeignKey("layout_blobs.hash")),
    Column("catalogue_version", String(64)),
    Column("visibility", String(16), nullable=False, default="private"),
    Column("share_token", String(64), unique=True),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
)

overrides = Table(
    "overrides", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("scope", String(16), nullable=False),          # equipment | architecture | rule
    Column("target", String(300), nullable=False),
    Column("path", JSON, nullable=False),                 # list of keys
    Column("value", JSON),
    Column("note", Text),
    Column("evidence", JSON),
    Column("layout_id", Integer, ForeignKey("layouts.id", ondelete="CASCADE")),
    Column("active", Boolean, nullable=False, default=True),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
)

private_equipment = Table(
    "private_equipment", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("equipment_id", String(300), nullable=False),
    Column("item", JSON, nullable=False),
    Column("note", Text),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
)

corrections = Table(
    "corrections", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("submitter_id", Integer, ForeignKey("users.id"), nullable=False, index=True),
    Column("override_id", Integer),
    Column("scope", String(16), nullable=False),
    Column("target", String(300), nullable=False),
    Column("path", JSON, nullable=False),
    Column("old_value", JSON),
    Column("new_value", JSON),
    Column("basis", String(32), nullable=False),
    Column("evidence", JSON, nullable=False),
    Column("status", String(16), nullable=False, index=True),
    Column("reviewer_id", Integer, ForeignKey("users.id")),
    Column("review_comment", Text),
    Column("reviewed_at", String(32)),
    Column("applied_ref", String(500)),
    Column("applied_at", String(32)),
    Column("apply_error", Text),
    Column("created_at", String(32), nullable=False),
)

events = Table(
    "events", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("at", String(32), nullable=False, index=True),
    Column("user_id", Integer, index=True),
    Column("kind", String(8), nullable=False),            # usage | audit
    Column("action", String(64), nullable=False),
    Column("object_kind", String(32)),
    Column("object_id", String(64)),
    Column("detail", JSON),
    Column("ip", String(64)),
)


def now():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def ago(days):
    return (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def later(days):
    return (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _order(table, order):
    """order: a column name ("id"), "-name" for descending, or (older callers) a SQLAlchemy column clause."""
    if order is None or not isinstance(order, str):
        return order
    return table.c[order[1:]].desc() if order.startswith("-") else table.c[order]


def open_db(url):
    """The store for a database URL: dynamodb://... -> DynamoDB, anything else -> SQLAlchemy."""
    if url.startswith("dynamodb://"):
        from .db_dynamo import DynamoDB
        return DynamoDB(url)
    return SqlDB(url)


class SqlDB:
    def __init__(self, url):
        kw = {}
        if url.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False}
            if url in ("sqlite://", "sqlite:///:memory:"):
                kw["poolclass"] = StaticPool
        self.engine = create_engine(url, future=True, **kw)
        md.create_all(self.engine)

    # generic helpers ----------------------------------------------------------------------------------------
    def insert(self, table, **values):
        with self.engine.begin() as c:
            r = c.execute(insert(table).values(**values))
            pk = r.inserted_primary_key
            return pk[0] if pk else None

    def one(self, table, **where):
        with self.engine.connect() as c:
            row = c.execute(select(table).where(*[table.c[k] == v for k, v in where.items()])).mappings().first()
            return dict(row) if row else None

    def all(self, table, order=None, limit=None, **where):
        q = select(table).where(*[table.c[k] == v for k, v in where.items() if v is not None])
        if order is not None:
            q = q.order_by(_order(table, order))
        if limit:
            q = q.limit(limit)
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def query(self, q):
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def update(self, table, where: dict, **values):
        with self.engine.begin() as c:
            return c.execute(update(table).where(*[table.c[k] == v for k, v in where.items()]).values(**values)).rowcount

    def delete(self, table, **where):
        with self.engine.begin() as c:
            return c.execute(delete(table).where(*[table.c[k] == v for k, v in where.items()])).rowcount

    def count(self, table, **where):
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(table).where(
                *[table.c[k] == v for k, v in where.items()])).scalar_one()

    # named queries (the only ones that are not plain equality on one table) -----------------------------------
    def active_overrides(self, owner_id, layout_id=None):
        """Active overrides of owner_id that apply to all layouts, plus those of layout_id when given."""
        o = overrides.c
        return self.query(select(overrides).where(o.owner_id == owner_id, o.active.is_(True),
                                                  or_(o.layout_id.is_(None), o.layout_id == (layout_id or -1))))

    def overrides_at(self, owner_id, scope, target, layout_id=None):
        """Active overrides with this scope and target and exactly this layout_id (None = all-layout overrides)."""
        o = overrides.c
        return self.query(select(overrides).where(o.owner_id == owner_id, o.scope == scope, o.target == target,
                                                  o.active.is_(True),
                                                  o.layout_id.is_(None) if layout_id is None
                                                  else o.layout_id == layout_id))

    def list_corrections(self, submitter_id=None, status=None):
        q = select(corrections).order_by(corrections.c.id)
        if submitter_id is not None:
            q = q.where(corrections.c.submitter_id == submitter_id)
        if status:
            q = q.where(corrections.c.status == status)
        return self.query(q)

    def usage_counts(self, since):
        """[{user_id, action, n, last}] for events at or after `since` (both kinds)."""
        e = events.c
        return self.query(select(e.user_id, e.action, func.count().label("n"), func.max(e.at).label("last"))
                          .where(e.at >= since).group_by(e.user_id, e.action))

    # layout blobs (content-addressed) ---------------------------------------------------------------------
    def put_layout(self, layout):
        data = canonical(layout).encode()
        h = hashlib.sha256(data).hexdigest()
        if not self.one(layout_blobs, hash=h):
            try:
                self.insert(layout_blobs, hash=h, gz=gzip.compress(data, 6), size=len(data), created_at=now())
            except Exception:  # a concurrent insert of the same content is fine
                if not self.one(layout_blobs, hash=h):
                    raise
        return h

    def get_layout(self, h):
        row = self.one(layout_blobs, hash=h)
        return json.loads(gzip.decompress(row["gz"])) if row else None

    # events ------------------------------------------------------------------------------------------------
    def event(self, action, user_id=None, kind="usage", object_kind=None, object_id=None, detail=None, ip=None):
        self.insert(events, at=now(), user_id=user_id, kind=kind, action=action, object_kind=object_kind,
                    object_id=None if object_id is None else str(object_id), detail=detail or {}, ip=ip)

    def purge(self, usage_days, audit_days=0):
        n = 0
        with self.engine.begin() as c:
            if usage_days and usage_days > 0:
                n += c.execute(delete(events).where(events.c.kind == "usage", events.c.at < ago(usage_days))).rowcount
            if audit_days and audit_days > 0:
                n += c.execute(delete(events).where(events.c.kind == "audit", events.c.at < ago(audit_days))).rowcount
            c.execute(delete(sessions).where(sessions.c.expires_at < now()))
        return n


DB = SqlDB          # older name, kept for callers outside this package
