"""DynamoDB store behind the data-layer interface in db.py (single-table design).

    REFARCH_DATABASE_URL=dynamodb://<table>?region=ap-southeast-2
    REFARCH_DATABASE_URL=dynamodb://<table>?endpoint=http://127.0.0.1:8000&region=local&create=1   (DynamoDB Local)

The schema (column names, types, defaults) is the SQLAlchemy metadata in db.py, so both stores hold the same rows.
`create=1` creates the table when missing (local and tests only; deployments create it with infrastructure code,
using `table_definition()` below as the reference).

Items (one table, string keys PK/SK, on-demand capacity):

| Item | PK | SK | GSIs |
|---|---|---|---|
| row of table T | `T#<pk>` | `ROW` | GSI1 owner/object, GSI2 status, GSI3 type or time (below) |
| unique value | `T#<col>#<value>` | `UNIQ` | none; `ref` = the row's pk (users.email, users.sub, api_tokens.token_hash, layouts.share_token) |
| id counter | `T#COUNTER` | `COUNTER` | none; atomic ADD gives autoincrement ids |
| layout blob part | `layout_blobs#<sha256>` | `PART#0000`.. | none; gzip split in parts below the 400 KB item limit |

| Index | Holds | Key |
|---|---|---|
| GSI1 `owner` | a user's layouts, overrides, private equipment, tokens, sessions, corrections; a correction's audit trail | `T#<owner col>#<id>` / `updated_at` or padded id; events: `events#obj#<kind>#<id>` / padded id |
| GSI2 `status` | the correction queue by status | `corrections#status#<status>` / padded id |
| GSI3 `bytime` | the audit and usage log by time; every other table by id (admin lists) | `events#<kind>` / `<at>#<id>`; `T#all` / padded id |

Indexes project keys only; rows are then read with a strongly consistent BatchGetItem and the full `where` is
re-checked in Python, so a list never shows stale values. A new row may take under a second to appear in an index
(DynamoDB GSIs are eventually consistent); a read by id, unique value or session is always consistent.
Sessions carry `ttl` (epoch of expires_at) so DynamoDB deletes them; the service checks expiry on every read anyway.
"""
from __future__ import annotations

import datetime as _dt
import decimal
import gzip
import hashlib
import json
import urllib.parse

import boto3
from boto3.dynamodb.types import Binary
from botocore.exceptions import ClientError
from sqlalchemy import JSON, Boolean, Integer, LargeBinary

from . import db as D


class IntegrityError(RuntimeError):
    """A unique value is taken or a row with that key exists."""


TABLES = {t.name: t for t in D.md.sorted_tables}
OWNER = {"sessions": "user_id", "api_tokens": "user_id", "layouts": "owner_id", "overrides": "owner_id",
         "private_equipment": "owner_id", "corrections": "submitter_id"}
OWNER_SORT = {"layouts": "updated_at", "overrides": "updated_at"}
UNIQUE = {"users": ("email", "sub"), "api_tokens": ("token_hash",), "layouts": ("share_token",)}
BLOB_PART = 350_000
INDEXES = ("GSI1", "GSI2", "GSI3")


def table_definition(name):
    """create_table arguments (the Terraform module in the infra repo mirrors this)."""
    attrs = [{"AttributeName": a, "AttributeType": "S"} for a in
             ("PK", "SK", "GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK", "GSI3PK", "GSI3SK")]
    return {
        "TableName": name, "BillingMode": "PAY_PER_REQUEST", "AttributeDefinitions": attrs,
        "KeySchema": [{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        "GlobalSecondaryIndexes": [
            {"IndexName": g, "KeySchema": [{"AttributeName": g + "PK", "KeyType": "HASH"},
                                           {"AttributeName": g + "SK", "KeyType": "RANGE"}],
             "Projection": {"ProjectionType": "KEYS_ONLY"}} for g in INDEXES],
    }


def _pad(n):
    return f"{int(n):012d}"


def _epoch(iso):
    return int(_dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=_dt.timezone.utc).timestamp())


class DynamoDB:
    def __init__(self, url):
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.table_name = u.netloc or u.path.lstrip("/")
        if not self.table_name:
            raise ValueError("dynamodb:// URL needs a table name")
        kw = {"region_name": q.get("region") or None}
        if q.get("endpoint"):
            kw["endpoint_url"] = q["endpoint"]
            if q.get("region") in (None, "", "local"):
                kw["region_name"] = "us-east-1"
        self.resource = boto3.resource("dynamodb", **kw)
        self.client = self.resource.meta.client
        if q.get("create") in ("1", "true", "yes"):
            self.create_table()
        self.table = self.resource.Table(self.table_name)

    # ----------------------------------------------------------------------------------------------- schema
    def create_table(self):
        try:
            self.client.create_table(**table_definition(self.table_name))
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceInUseException":
                raise
            return
        self.client.get_waiter("table_exists").wait(TableName=self.table_name)
        try:
            self.client.update_time_to_live(TableName=self.table_name,
                                            TimeToLiveSpecification={"Enabled": True, "AttributeName": "ttl"})
        except ClientError:
            pass

    def drop_table(self):
        try:
            self.client.delete_table(TableName=self.table_name)
        except ClientError:
            pass

    # ------------------------------------------------------------------------------------------- encoding
    @staticmethod
    def _pk(table):
        return list(table.primary_key.columns)[0].name

    def _key(self, table, pkval):
        return {"PK": f"{table.name}#{pkval}", "SK": "ROW"}

    def _encode(self, table, row):
        item = {}
        for col in table.columns:
            v = row.get(col.name)
            if v is None:
                continue
            if isinstance(col.type, JSON):
                v = json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            elif isinstance(col.type, Boolean):
                v = bool(v)
            elif isinstance(col.type, LargeBinary):
                v = Binary(bytes(v))
            item[col.name] = v
        return item

    def _derived(self, table, row):
        """Index keys (and ttl) for a row; None means the attribute is absent."""
        n, pkv = table.name, row.get(self._pk(table))
        d = {g: None for g in ("GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK", "GSI3PK", "GSI3SK", "ttl")}
        if n == "events":
            if row.get("object_kind") and row.get("object_id") is not None:
                d["GSI1PK"], d["GSI1SK"] = f"events#obj#{row['object_kind']}#{row['object_id']}", _pad(pkv)
            d["GSI3PK"], d["GSI3SK"] = f"events#{row.get('kind')}", f"{row.get('at')}#{_pad(pkv)}"
            return d
        sort = _pad(pkv) if isinstance(pkv, int) else str(pkv)
        if n in OWNER and row.get(OWNER[n]) is not None:
            d["GSI1PK"] = f"{n}#{OWNER[n]}#{row[OWNER[n]]}"
            d["GSI1SK"] = f"{row.get(OWNER_SORT[n])}#{sort}" if n in OWNER_SORT else sort
        if n == "corrections":
            d["GSI2PK"], d["GSI2SK"] = f"corrections#status#{row.get('status')}", sort
        d["GSI3PK"], d["GSI3SK"] = f"{n}#all", sort
        if n == "sessions" and row.get("expires_at"):
            d["ttl"] = _epoch(row["expires_at"])
        return d

    def _decode(self, table, item):
        row = {}
        for col in table.columns:
            v = item.get(col.name)
            if v is not None:
                if isinstance(col.type, JSON):
                    v = json.loads(v)
                elif isinstance(col.type, Boolean):
                    v = bool(v)
                elif isinstance(col.type, Integer):
                    v = int(v)
                elif isinstance(col.type, LargeBinary):
                    v = bytes(v.value if isinstance(v, Binary) else v)
                elif isinstance(v, decimal.Decimal):
                    v = int(v) if v == v.to_integral_value() else float(v)
            row[col.name] = v
        return row

    # ---------------------------------------------------------------------------------------------- reads
    def _get(self, table, pkval):
        it = self.table.get_item(Key=self._key(table, pkval), ConsistentRead=True).get("Item")
        return self._decode(table, it) if it else None

    def _batch_get(self, table, keys):
        out, keys = [], list(keys)
        for i in range(0, len(keys), 100):
            req = {self.table_name: {"Keys": keys[i:i + 100], "ConsistentRead": True}}
            while req:
                r = self.resource.batch_get_item(RequestItems=req)
                out += [self._decode(table, it) for it in r["Responses"].get(self.table_name, [])]
                req = r.get("UnprocessedKeys") or None
        return out

    def _query_keys(self, index, pk, sk_cond=None):
        kw = {"IndexName": index, "KeyConditionExpression": "#p = :p",
              "ExpressionAttributeNames": {"#p": index + "PK"}, "ExpressionAttributeValues": {":p": pk}}
        if sk_cond:
            op, val = sk_cond
            kw["KeyConditionExpression"] += f" AND #s {op} :s"
            kw["ExpressionAttributeNames"]["#s"] = index + "SK"
            kw["ExpressionAttributeValues"][":s"] = val
        keys = []
        while True:
            r = self.table.query(**kw)
            keys += [{"PK": it["PK"], "SK": it["SK"]} for it in r["Items"]]
            if "LastEvaluatedKey" not in r:
                return keys
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def _via(self, table, index, pk, sk_cond=None):
        return self._batch_get(table, self._query_keys(index, pk, sk_cond))

    def _candidates(self, table, where):
        """Rows of `table` that may match `where` (equality; None = attribute absent), fetched by the cheapest key."""
        n, pk = table.name, self._pk(table)
        if pk in where:
            r = self._get(table, where[pk]) if where[pk] is not None else None
            rows = [r] if r else []
        elif any(where.get(c) is not None for c in UNIQUE.get(n, ())):
            c = next(c for c in UNIQUE[n] if where.get(c) is not None)
            u = self.table.get_item(Key={"PK": f"{n}#{c}#{where[c]}", "SK": "UNIQ"}, ConsistentRead=True).get("Item")
            r = self._get(table, int(u["ref"]) if isinstance(u["ref"], decimal.Decimal) else u["ref"]) if u else None
            rows = [r] if r else []
        elif n in OWNER and where.get(OWNER[n]) is not None:
            rows = self._via(table, "GSI1", f"{n}#{OWNER[n]}#{where[OWNER[n]]}")
        elif n == "events" and where.get("object_kind") and where.get("object_id") is not None:
            rows = self._via(table, "GSI1", f"events#obj#{where['object_kind']}#{where['object_id']}")
        elif n == "corrections" and where.get("status"):
            rows = self._via(table, "GSI2", f"corrections#status#{where['status']}")
        elif n == "events":
            kinds = [where["kind"]] if where.get("kind") else ["usage", "audit"]
            rows = [r for k in kinds for r in self._via(table, "GSI3", f"events#{k}")]
        else:
            rows = self._via(table, "GSI3", f"{n}#all")
        return [r for r in rows if all(r.get(k) == v for k, v in where.items())]

    @staticmethod
    def _sorted(table, rows, order):
        pk = list(table.primary_key.columns)[0].name
        if order is None:
            return sorted(rows, key=lambda r: r.get(pk))
        if not isinstance(order, str):          # a SQLAlchemy clause from an older caller
            mod = getattr(order, "modifier", None)
            name = order.element.name if mod is not None else order.name
            order = ("-" if mod is not None and mod.__name__ == "desc_op" else "") + name
        desc, col = order.startswith("-"), order.lstrip("-")
        return sorted(rows, key=lambda r: (r.get(col) is not None, r.get(col), r.get(pk)), reverse=desc)

    def one(self, table, **where):
        rows = self._candidates(table, where)
        return self._sorted(table, rows, None)[0] if rows else None

    def all(self, table, order=None, limit=None, **where):
        rows = self._sorted(table, self._candidates(table, {k: v for k, v in where.items() if v is not None}), order)
        return rows[:limit] if limit else rows

    def count(self, table, **where):
        return len(self._candidates(table, where))

    def query(self, q):
        raise NotImplementedError("the DynamoDB store takes named queries only (see db.SqlDB's named queries)")

    # --------------------------------------------------------------------------------------------- writes
    def _defaults(self, table, values):
        row = dict(values)
        for col in table.columns:
            if row.get(col.name) is None and col.default is not None and not callable(col.default.arg):
                row[col.name] = col.default.arg
        return row

    def _next_id(self, table):
        r = self.table.update_item(Key={"PK": f"{table.name}#COUNTER", "SK": "COUNTER"},
                                   UpdateExpression="ADD n :one", ExpressionAttributeValues={":one": 1},
                                   ReturnValues="UPDATED_NEW")
        return int(r["Attributes"]["n"])

    def _transact(self, ops):
        try:
            self.client.transact_write_items(TransactItems=ops)
        except ClientError as e:
            if e.response["Error"]["Code"] in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                raise IntegrityError(f"{e.response['Error']['Code']}: unique value taken or row changed") from None
            raise

    @staticmethod
    def _low(item):
        """Drop absent attributes. The resource's client serialises Python values itself (boto3 injects the
        DynamoDB type transformer into resource.meta.client), so items stay plain Python here."""
        return {k: v for k, v in item.items() if v is not None}

    def insert(self, table, **values):
        pk = self._pk(table)
        row = self._defaults(table, values)
        if row.get(pk) is None:
            row[pk] = self._next_id(table)
        item = dict(self._encode(table, row), **self._key(table, row[pk]))
        item.update({k: v for k, v in self._derived(table, row).items() if v is not None})
        ops = [{"Put": {"TableName": self.table_name, "Item": self._low(item),
                        "ConditionExpression": "attribute_not_exists(PK)"}}]
        for c in UNIQUE.get(table.name, ()):
            if row.get(c) is not None:
                ops.append({"Put": {"TableName": self.table_name,
                                    "Item": self._low({"PK": f"{table.name}#{c}#{row[c]}", "SK": "UNIQ",
                                                       "ref": row[pk]}),
                                    "ConditionExpression": "attribute_not_exists(PK)"}})
        self._transact(ops)
        return row[pk]

    def update(self, table, where: dict, **values):
        pk, n = self._pk(table), 0
        for old in self._candidates(table, where):
            new = dict(old, **values)
            enc = self._encode(table, new)
            sets = {c: enc[c] for c in values if c in enc}
            removes = [c for c in values if c not in enc]
            for k, v in self._derived(table, new).items():
                if v is None:
                    removes.append(k)
                else:
                    sets[k] = v
            names = {f"#a{i}": k for i, k in enumerate(list(sets) + removes)}
            rev = {k: a for a, k in names.items()}
            expr = []
            if sets:
                expr.append("SET " + ", ".join(f"{rev[k]} = :v{i}" for i, k in enumerate(sets)))
            if removes:
                expr.append("REMOVE " + ", ".join(rev[k] for k in removes))
            vals = {f":v{i}": v for i, v in enumerate(sets.values())}
            upd = {"TableName": self.table_name, "Key": self._low(self._key(table, old[pk])),
                   "UpdateExpression": " ".join(expr), "ExpressionAttributeNames": names,
                   "ConditionExpression": "attribute_exists(PK)"}
            if vals:
                upd["ExpressionAttributeValues"] = self._low(vals)
            ops = [{"Update": upd}]
            for c in UNIQUE.get(table.name, ()):
                if c in values and values[c] != old.get(c):
                    if values[c] is not None:
                        ops.append({"Put": {"TableName": self.table_name,
                                            "Item": self._low({"PK": f"{table.name}#{c}#{values[c]}", "SK": "UNIQ",
                                                               "ref": old[pk]}),
                                            "ConditionExpression": "attribute_not_exists(PK)"}})
                    if old.get(c) is not None:
                        ops.append({"Delete": {"TableName": self.table_name,
                                               "Key": self._low({"PK": f"{table.name}#{c}#{old[c]}", "SK": "UNIQ"})}})
            self._transact(ops)
            n += 1
        return n

    def delete(self, table, **where):
        pk, n = self._pk(table), 0
        for old in self._candidates(table, where):
            ops = [{"Delete": {"TableName": self.table_name, "Key": self._low(self._key(table, old[pk]))}}]
            for c in UNIQUE.get(table.name, ()):
                if old.get(c) is not None:
                    ops.append({"Delete": {"TableName": self.table_name,
                                           "Key": self._low({"PK": f"{table.name}#{c}#{old[c]}", "SK": "UNIQ"})}})
            self._transact(ops)
            n += 1
        return n

    # ------------------------------------------------------------------------------------------ named queries
    def active_overrides(self, owner_id, layout_id=None):
        return [r for r in self.all(D.overrides, owner_id=owner_id)
                if r["active"] and (r["layout_id"] is None or (layout_id and r["layout_id"] == layout_id))]

    def overrides_at(self, owner_id, scope, target, layout_id=None):
        return [r for r in self.all(D.overrides, owner_id=owner_id, scope=scope, target=target)
                if r["active"] and r["layout_id"] == layout_id]

    def list_corrections(self, submitter_id=None, status=None):
        return self.all(D.corrections, order="id", submitter_id=submitter_id, status=status or None)

    def usage_counts(self, since):
        agg = {}
        for kind in ("usage", "audit"):
            for e in self._via(D.events, "GSI3", f"events#{kind}", (">=", since)):
                a = agg.setdefault((e["user_id"], e["action"]), {"user_id": e["user_id"], "action": e["action"],
                                                                 "n": 0, "last": ""})
                a["n"] += 1
                a["last"] = max(a["last"], e["at"])
        return list(agg.values())

    # ------------------------------------------------------------------------------- layout blobs (in parts)
    def put_layout(self, layout):
        data = D.canonical(layout).encode()
        h = hashlib.sha256(data).hexdigest()
        if self.table.get_item(Key={"PK": f"layout_blobs#{h}", "SK": "PART#0000"}, ConsistentRead=True,
                               ProjectionExpression="PK").get("Item"):
            return h
        gz = gzip.compress(data, 6)
        parts = [gz[i:i + BLOB_PART] for i in range(0, len(gz), BLOB_PART)] or [b""]
        t = D.now()
        with self.table.batch_writer() as w:   # same hash = same bytes, so a concurrent writer is harmless
            for i, p in enumerate(parts):
                w.put_item(Item={"PK": f"layout_blobs#{h}", "SK": f"PART#{i:04d}", "gz": Binary(p),
                                 "parts": len(parts), "size": len(data), "created_at": t})
        return h

    def get_layout(self, h):
        if not h:
            return None
        kw = {"KeyConditionExpression": "PK = :p", "ExpressionAttributeValues": {":p": f"layout_blobs#{h}"},
              "ConsistentRead": True}
        items = []
        while True:
            r = self.table.query(**kw)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        if not items or len(items) != int(items[0]["parts"]):
            return None
        items.sort(key=lambda it: it["SK"])
        return json.loads(gzip.decompress(b"".join(bytes(it["gz"].value) for it in items)))

    # --------------------------------------------------------------------------------------------- events
    def event(self, action, user_id=None, kind="usage", object_kind=None, object_id=None, detail=None, ip=None):
        self.insert(D.events, at=D.now(), user_id=user_id, kind=kind, action=action, object_kind=object_kind,
                    object_id=None if object_id is None else str(object_id), detail=detail or {}, ip=ip)

    def purge(self, usage_days, audit_days=0):
        n = 0
        for kind, days in (("usage", usage_days), ("audit", audit_days)):
            if days and days > 0:
                keys = self._query_keys("GSI3", f"events#{kind}", ("<", D.ago(days)))
                with self.table.batch_writer() as w:
                    for k in keys:
                        w.delete_item(Key=k)
                n += len(keys)
        # expired sessions: DynamoDB TTL deletes them (within about two days); reads check expires_at regardless
        return n
