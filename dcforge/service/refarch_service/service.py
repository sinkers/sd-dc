"""Service layer: every operation once, plain dicts in and out (sd-dc PLAN.md section 1a; TOOLKIT.md section 13).

REST (app.py), MCP over HTTP and MCP over stdio (mcp.py) all call these methods with the acting user, so a
permission check or a calculation cannot differ between the browser and an agent. No HTTP here.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import secrets
import subprocess
import sys
from collections import Counter

from sqlalchemy import and_, desc, func, or_, select

from . import db as D
from . import gitapply, overrides as O
from .catalogue import Catalogue, core
from .config import REFARCH_ROOT, Settings

VERSION = "0.1.0"
ROLES = ("user", "reviewer", "admin")
RANK = {"user": 0, "reviewer": 1, "admin": 2}
ESTIMATE_CONF = ("estimate", "allowance", "not_published", "distributor", "derived")
LAYOUT_PARTS = ("summary", "full", "request", "overrides", "totals", "checks", "racks", "rack_types", "devices",
                "bom", "facility", "hall", "fabric_sizing", "power_distribution", "mgmt", "storage", "software",
                "cables", "estimates")


class ServiceError(Exception):
    status = 400


class BadRequest(ServiceError):
    status = 400


class Unauthorized(ServiceError):
    status = 401


class Forbidden(ServiceError):
    status = 403


class NotFound(ServiceError):
    status = 404


class Conflict(ServiceError):
    status = 409


class NotImplementedYet(ServiceError):
    status = 501


def _uid(actor):
    if not actor or not actor.get("id"):
        raise Unauthorized("sign in first")
    return actor["id"]


def _need(actor, role):
    _uid(actor)
    if RANK.get(actor.get("role"), -1) < RANK[role]:
        raise Forbidden(f"needs role {role}")


def _hash(s):
    return hashlib.sha256(s.encode()).hexdigest()


def request_summary(req):
    req = req or {}
    return {k: req.get(k) for k in ("arch", "variant", "node", "nodes", "sus", "rack_kw") if req.get(k) is not None}


def basis_counts(layout):
    """How many power figures rest on each confidence word (published, derived, estimate, user, ...)."""
    c = Counter()
    for p in (layout.get("equipment_power") or {}).values():
        for txt in (p.get("basis") or {}).values():
            c[str(txt).split(":", 1)[0].strip()] += 1
    return dict(c)


def estimates(layout):
    """Where the layout rests on figures that are not published: core's provenance_summary (counts and the flagged
    fields) plus every equipment power figure whose basis is not published."""
    out = []
    for eid, p in sorted((layout.get("equipment_power") or {}).items()):
        for field, txt in sorted((p.get("basis") or {}).items()):
            conf = str(txt).split(":", 1)[0].strip()
            if conf in ESTIMATE_CONF or conf in ("user", "approved-correction"):
                out.append({"equipment": eid, "field": field, "conf": conf, "basis": txt})
    return {"provenance_summary": layout.get("provenance_summary"), "power_basis": out}


def layout_summary(layout):
    checks = Counter(c.get("status") for c in layout.get("checks") or [])
    t = layout.get("totals") or {}
    return {"architecture": (layout.get("architecture") or {}).get("id"),
            "request": request_summary(layout.get("request")),
            "totals": {k: t.get(k) for k in ("racks", "gpu_nodes", "gpus", "nameplate_kw", "design_kw", "max_demand_kw",
                                             "distribution_kw", "to_liquid_kw", "to_air_kw", "weight_kg", "cables")},
            "rack_types": [{"id": r.get("id"), "title": r.get("title"), "quantity": r.get("quantity"),
                            "members": r.get("member_ranges")} for r in layout.get("rack_types") or []],
            "checks": dict(checks),
            "basis_counts": basis_counts(layout),
            "provenance_counts": (layout.get("provenance_summary") or {}).get("counts"),
            "overrides": len(layout.get("service_overrides") or [])}


class Service:
    def __init__(self, settings: Settings, database: D.DB | None = None, catalogue: Catalogue | None = None):
        self.settings = settings
        self.db = database or D.DB(settings.database_url)
        self.cat = catalogue or Catalogue(settings.catalogue_path, settings.catalogue_sha256 or None,
                                         settings.project_dir or None,
                                         allow_private=settings.dev or settings.allow_private_catalogue)
        self.exporters = {"json": self._export_json, "request": self._export_request}

    # ------------------------------------------------------------------------------------------------ meta
    def health(self):
        return {"ok": True, "version": VERSION}

    def meta(self):
        return {"service": "refarch", "version": VERSION, "mode": self.settings.mode,
                "warning": "DEV LOGIN - NOT FOR PRODUCTION" if self.settings.dev else None,
                "catalogue": self.cat.meta(), "core_schema": core.SCHEMA,
                "auth": {"provider": "dev" if self.settings.dev else "google",
                         "allowed_domains": self.settings.allowed_domains},
                "apply_mode": self.settings.apply_mode,
                "capabilities": ["catalogue", "generate", "layouts", "overrides", "private_equipment", "corrections",
                                 "review", "mcp", "export:" + ",".join(sorted(self.exporters))],
                "conf_words": {"catalogue": list(gitapply.CONF), "service": ["user", "approved-correction"],
                               "estimate": list(ESTIMATE_CONF)}}

    def _event(self, actor, action, kind="usage", object_kind=None, object_id=None, detail=None):
        self.db.event(action, user_id=(actor or {}).get("id"), kind=kind, object_kind=object_kind,
                      object_id=object_id, detail=detail, ip=(actor or {}).get("_ip"))

    # ------------------------------------------------------------------------------------------- identity
    def domain_allowed(self, email, hd=None):
        allowed = self.settings.allowed_domains
        if not allowed:
            return True
        dom = email.rsplit("@", 1)[-1].lower()
        if dom not in allowed:
            return False
        return hd is None or hd.lower() in allowed

    def sign_in(self, email, name=None, sub=None, hd=None, ip=None, dev=False):
        """IdP-verified identity -> user row (created on first sign-in). Raises Forbidden for a disallowed domain
        or a disabled user."""
        email = email.strip().lower()
        if not self.domain_allowed(email, hd):
            self.db.event("auth.denied", kind="audit", detail={"domain": email.rsplit("@", 1)[-1]}, ip=ip)
            raise Forbidden("this Google account's domain is not allowed")
        u = self.db.one(D.users, sub=sub) if sub else None
        u = u or self.db.one(D.users, email=email)
        t = D.now()
        if not u:
            role = "admin" if email in self.settings.bootstrap_admins else "user"
            uid = self.db.insert(D.users, email=email, name=name, sub=sub, hd=hd, role=role, disabled=False,
                                 created_at=t, last_login_at=t)
            self.db.event("user.created", user_id=uid, kind="audit", object_kind="user", object_id=uid,
                          detail={"role": role}, ip=ip)
        else:
            if u["disabled"]:
                raise Forbidden("this account is disabled")
            uid = u["id"]
            self.db.update(D.users, {"id": uid}, name=name or u["name"], sub=sub or u["sub"], hd=hd, email=email,
                           last_login_at=t)
        self.db.event("auth.login", user_id=uid, detail={"dev": dev}, ip=ip)
        return self.db.one(D.users, id=uid)

    def _session_hash(self, sid):
        return hmac.new(self.settings.session_key.encode(), sid.encode(), hashlib.sha256).hexdigest()

    def create_session(self, user, dev=False):
        sid = secrets.token_urlsafe(32)
        self.db.insert(D.sessions, id_hash=self._session_hash(sid), user_id=user["id"], created_at=D.now(),
                       expires_at=D.later(self.settings.session_days), dev=dev)
        return sid

    def user_for_session(self, sid):
        if not sid:
            return None
        s = self.db.one(D.sessions, id_hash=self._session_hash(sid))
        if not s or s["expires_at"] < D.now() or (s["dev"] and not self.settings.dev):
            return None
        u = self.db.one(D.users, id=s["user_id"])
        return None if not u or u["disabled"] else u

    def end_session(self, sid, actor=None):
        if sid:
            self.db.delete(D.sessions, id_hash=self._session_hash(sid))
        if actor:
            self._event(actor, "auth.logout")

    def whoami(self, actor):
        if not actor:
            return {"signed_in": False, "login_url": "/auth/login", "dev": self.settings.dev}
        return {"signed_in": True, "dev": self.settings.dev,
                "user": {k: actor.get(k) for k in ("id", "email", "name", "role")}}

    # API tokens
    def create_token(self, actor, name=None):
        uid = _uid(actor)
        tok = "rfa_" + secrets.token_urlsafe(32)
        tid = self.db.insert(D.api_tokens, user_id=uid, name=name or "token", token_hash=_hash(tok), created_at=D.now())
        self._event(actor, "token.create", "audit", "token", tid)
        return {"id": tid, "name": name or "token", "token": tok, "note": "shown once; store it in a secret manager"}

    def list_tokens(self, actor):
        uid = _uid(actor)
        return [{k: r[k] for k in ("id", "name", "created_at", "last_used_at", "revoked_at")}
                for r in self.db.all(D.api_tokens, order=D.api_tokens.c.id, user_id=uid)]

    def revoke_token(self, actor, tid):
        uid = _uid(actor)
        if not self.db.update(D.api_tokens, {"id": tid, "user_id": uid}, revoked_at=D.now()):
            raise NotFound("no such token")
        self._event(actor, "token.revoke", "audit", "token", tid)
        return {"ok": True}

    def user_for_token(self, tok):
        if not tok or not tok.startswith("rfa_"):
            return None
        r = self.db.one(D.api_tokens, token_hash=_hash(tok))
        if not r or r["revoked_at"]:
            return None
        self.db.update(D.api_tokens, {"id": r["id"]}, last_used_at=D.now())
        u = self.db.one(D.users, id=r["user_id"])
        return None if not u or u["disabled"] else u

    # ------------------------------------------------------------------------------------------ catalogue
    def _my_private(self, uid):
        return {r["equipment_id"]: dict(r["item"], _private=True, _owner=uid)
                for r in self.db.all(D.private_equipment, owner_id=uid)} if uid else {}

    def list_architectures(self, actor):
        _uid(actor)
        return self.cat.architectures()

    def list_servers(self, actor, gpu=None, cooling=None, vendor=None, arch=None):
        uid = _uid(actor)
        eq = {**self.cat.data["equipment"], **self._my_private(uid)}
        try:
            return self.cat.servers(gpu=gpu, cooling=cooling, vendor=vendor, arch=arch, equipment=eq)
        except KeyError as e:
            raise NotFound(str(e))

    def compatibility(self, actor, arch):
        _uid(actor)
        try:
            return self.cat.compatibility(arch)
        except KeyError as e:
            raise NotFound(str(e))

    def search_equipment(self, actor, q=None, category=None, vendor=None, limit=100):
        uid = _uid(actor)
        eq = {**self.cat.data["equipment"], **self._my_private(uid)}
        return self.cat.search(q, category, vendor, equipment=eq, limit=min(int(limit or 100), 500))

    def get_equipment(self, actor, eid):
        """An item as this user sees it: catalogue (or private) item with the user's all-layout overrides applied and
        listed under `_overrides`."""
        uid = _uid(actor)
        priv = self._my_private(uid)
        if eid not in self.cat.data["equipment"] and eid not in priv:
            raise NotFound(f"unknown equipment {eid}")
        ovs = [o for o in self._overrides_for(uid, None) if o["scope"] == "equipment" and o["target"] == eid]
        item = copy.deepcopy(priv.get(eid) or self.cat.data["equipment"][eid])
        for o in ovs:
            O.set_at(item, o["path"], o["value"])
            item.setdefault("_prov", {})[".".join(o["path"])] = {"conf": "user", "src": [o["by"]],
                                                                 "note": O.core_override(o)["note"]}
        item["_overrides"] = [{"id": o["id"], "path": o["path"], "value": o["value"], "provenance": O.provenance(o)}
                              for o in ovs]
        return item

    # ------------------------------------------------------------------------------------------- overrides
    def _ov_row_to_apply(self, r, email):
        return {"id": r["id"], "scope": r["scope"], "target": r["target"], "path": r["path"], "value": r["value"],
                "note": r["note"], "evidence": r["evidence"], "by": email, "when": r["updated_at"], "conf": "user"}

    def _overrides_for(self, uid, layout_id):
        u = self.db.one(D.users, id=uid)
        q = select(D.overrides).where(D.overrides.c.owner_id == uid, D.overrides.c.active.is_(True),
                                      or_(D.overrides.c.layout_id.is_(None),
                                          D.overrides.c.layout_id == (layout_id if layout_id else -1)))
        rows = self.db.query(q)
        # all-layout overrides first, then this layout's; oldest first inside each group (later wins)
        rows.sort(key=lambda r: (r["layout_id"] is not None, r["updated_at"], r["id"]))
        return [self._ov_row_to_apply(r, u["email"]) for r in rows]

    def _check_override(self, uid, scope, target, path, layout_id):
        if scope not in O.SCOPES:
            raise BadRequest(f"scope must be one of {O.SCOPES}")
        try:
            parts = O.norm_path(path)
        except O.OverrideError as e:
            raise BadRequest(str(e))
        if scope == "equipment" and target not in self.cat.data["equipment"] and target not in self._my_private(uid):
            raise NotFound(f"unknown equipment {target}")
        if scope == "architecture" and target not in self.cat.data["architectures"]:
            raise NotFound(f"unknown architecture {target}")
        if scope in ("device", "rack") and not target:
            raise BadRequest(f"{scope} overrides need the {scope} id as target (they belong to one layout: give layout_id)")
        if scope == "rule":
            target = "request"
            if parts[0] in ("arch", "project") or parts[0] not in core.DEFAULTS and parts[0] not in ("variant", "gpu"):
                raise BadRequest(f"rule overrides set request defaults ({', '.join(sorted(core.DEFAULTS))}), "
                                 f"not {parts[0]}")
        if layout_id is not None:
            self._layout_row(uid, layout_id)
        return target, parts

    def set_override(self, actor, scope, target, path, value, note=None, evidence=None, layout_id=None):
        uid = _uid(actor)
        target, parts = self._check_override(uid, scope, target, path, layout_id)
        t = D.now()
        q = select(D.overrides).where(D.overrides.c.owner_id == uid, D.overrides.c.scope == scope,
                                      D.overrides.c.target == target, D.overrides.c.active.is_(True),
                                      D.overrides.c.layout_id.is_(None) if layout_id is None
                                      else D.overrides.c.layout_id == layout_id)
        existing = [r for r in self.db.query(q) if r["path"] == parts]
        if existing:
            oid = existing[0]["id"]
            self.db.update(D.overrides, {"id": oid}, value=value, note=note, evidence=evidence, updated_at=t)
        else:
            oid = self.db.insert(D.overrides, owner_id=uid, scope=scope, target=target, path=parts, value=value,
                                 note=note, evidence=evidence, layout_id=layout_id, active=True, created_at=t,
                                 updated_at=t)
        self._event(actor, "override.set", "audit", "override", oid,
                    {"scope": scope, "target": target, "path": ".".join(parts), "layout_id": layout_id})
        return self.get_override(actor, oid)

    def _override_row(self, uid, oid):
        r = self.db.one(D.overrides, id=oid)
        if not r or r["owner_id"] != uid:
            raise NotFound("no such override")
        return r

    def get_override(self, actor, oid):
        uid = _uid(actor)
        r = self._override_row(uid, oid)
        out = dict(r)
        out["provenance"] = {"conf": "user", "by": actor.get("email"), "when": r["updated_at"],
                             "evidence": r["evidence"], "note": r["note"]}
        if r["scope"] == "equipment" and r["target"] in self.cat.data["equipment"]:
            out["catalogue_value"] = O.get_at(self.cat.data["equipment"][r["target"]], r["path"])
        elif r["scope"] == "architecture":
            out["catalogue_value"] = O.get_at(self.cat.data["architectures"][r["target"]], r["path"])
        return out

    def list_overrides(self, actor, layout_id=None):
        uid = _uid(actor)
        rows = self.db.all(D.overrides, order=D.overrides.c.id, owner_id=uid, active=True)
        if layout_id is not None:
            rows = [r for r in rows if r["layout_id"] in (None, layout_id)]
        return [self.get_override(actor, r["id"]) for r in rows]

    def delete_override(self, actor, oid):
        uid = _uid(actor)
        self._override_row(uid, oid)
        self.db.update(D.overrides, {"id": oid}, active=False, updated_at=D.now())
        self._event(actor, "override.delete", "audit", "override", oid)
        return {"ok": True}

    # private equipment
    def add_private_equipment(self, actor, item, note=None):
        uid = _uid(actor)
        if not isinstance(item, dict) or not item.get("category") or not item.get("model"):
            raise BadRequest("item needs at least category and model (equipment@0.1 fields: ru, power, ...)")
        slug = "".join(ch if ch.isalnum() else "-" for ch in str(item.get("id") or item["model"]).lower()).strip("-")
        eid = f"u{uid}-{slug}"
        item = dict(item, id=eid, confidence=item.get("confidence") or "estimate", public=False)
        item["_prov"] = {}   # facts of a private item fall back to its `confidence` (default estimate)
        item["_owner_note"] = f"private item of {actor.get('email')}"
        t = D.now()
        ex = self.db.one(D.private_equipment, owner_id=uid, equipment_id=eid)
        if ex:
            self.db.update(D.private_equipment, {"id": ex["id"]}, item=item, note=note, updated_at=t)
            pid = ex["id"]
        else:
            pid = self.db.insert(D.private_equipment, owner_id=uid, equipment_id=eid, item=item, note=note,
                                 created_at=t, updated_at=t)
        self._event(actor, "equipment.private.set", "audit", "private_equipment", pid, {"equipment": eid})
        return {"id": pid, "equipment_id": eid, "item": item}

    def list_private_equipment(self, actor):
        uid = _uid(actor)
        return [{"id": r["id"], "equipment_id": r["equipment_id"], "item": r["item"], "note": r["note"]}
                for r in self.db.all(D.private_equipment, order=D.private_equipment.c.id, owner_id=uid)]

    def delete_private_equipment(self, actor, pid):
        uid = _uid(actor)
        if not self.db.delete(D.private_equipment, id=pid, owner_id=uid):
            raise NotFound("no such private item")
        self._event(actor, "equipment.private.delete", "audit", "private_equipment", pid)
        return {"ok": True}

    # ------------------------------------------------------------------------------------------- generate
    def _inline(self, actor, inline):
        out = []
        for i, o in enumerate(inline or []):
            if not isinstance(o, dict):
                raise BadRequest("overrides[] must be objects {scope, target, path, value, note}")
            target, parts = self._check_override(actor["id"], o.get("scope"), o.get("target"), o.get("path"), None)
            out.append({"id": None, "scope": o["scope"], "target": target, "path": parts, "value": o.get("value"),
                        "note": o.get("note"), "evidence": o.get("evidence"), "by": actor.get("email"),
                        "when": D.now(), "conf": "user"})
        return out

    def _generate(self, uid, actor, request, layout_id=None, inline=None):
        if not isinstance(request, dict) or not request.get("arch") and not request.get("project"):
            raise BadRequest("request needs arch (see list_architectures)")
        ovs = self._overrides_for(uid, layout_id) + self._inline(actor, inline)
        try:
            req, cat, applied = O.apply(request, self.cat.data, ovs, self._my_private(uid))
            layout = core.generate(req, cat)
        except (O.OverrideError, core.RefArchError) as e:
            raise BadRequest(str(e))
        layout["service_overrides"] = applied     # core's own echo stays in layout["overrides"]
        layout["catalogue_version"] = self.cat.version
        return layout

    def generate(self, actor, request, layout_id=None, overrides=None, save=None):
        """-> {layout, summary} or, with save={title}, {layout_id, summary, links}."""
        uid = _uid(actor)
        if layout_id is not None:
            self._layout_row(uid, layout_id)
        layout = self._generate(uid, actor, request, layout_id, overrides)
        self._event(actor, "generate", detail=dict(request_summary(request), overrides=len(layout["service_overrides"])))
        summary = layout_summary(layout)
        if save is None or save is False:
            return {"layout": layout, "summary": summary}
        title = (save or {}).get("title") if isinstance(save, dict) else None
        if layout_id is not None:
            rec = self._store(actor, layout_id, request, layout, title)
        else:
            rec = self._store(actor, None, request, layout, title)
        return {"layout_id": rec["id"], "summary": summary, "links": self._links(rec)}

    def _store(self, actor, layout_id, request, layout, title=None):
        uid = actor["id"]
        h = self.db.put_layout(layout)
        t = D.now()
        if layout_id is None:
            title = title or f"{request.get('arch')} x {request.get('nodes') or request.get('sus') or ''}".strip()
            lid = self.db.insert(D.layouts, owner_id=uid, title=title, request=request, overrides=layout["service_overrides"],
                                 layout_hash=h, catalogue_version=self.cat.version, visibility="private",
                                 created_at=t, updated_at=t)
            self._event(actor, "layout.create", "audit", "layout", lid, request_summary(request))
        else:
            lid = layout_id
            vals = dict(request=request, overrides=layout["service_overrides"], layout_hash=h,
                        catalogue_version=self.cat.version, updated_at=t)
            if title:
                vals["title"] = title
            self.db.update(D.layouts, {"id": lid}, **vals)
            self._event(actor, "layout.update", "audit", "layout", lid, request_summary(request))
        return self.db.one(D.layouts, id=lid)

    def _links(self, rec):
        base = self.settings.public_url
        out = {"api": f"{base}/api/layouts/{rec['id']}", "viewer": f"{base}/viewer/?layout={rec['id']}"}
        if rec.get("share_token"):
            out["share"] = f"{base}/viewer/?share={rec['share_token']}"
        return out

    # -------------------------------------------------------------------------------------------- layouts
    def _layout_row(self, uid, lid):
        r = self.db.one(D.layouts, id=lid)
        if not r or r["owner_id"] != uid:  # someone else's private layout is indistinguishable from none
            raise NotFound("no such layout")
        return r

    def _layout_meta(self, r):
        return {"id": r["id"], "title": r["title"], "request": r["request"], "visibility": r["visibility"],
                "catalogue_version": r["catalogue_version"], "stale": r["catalogue_version"] != self.cat.version,
                "overrides": len(r["overrides"] or []), "layout_hash": r["layout_hash"],
                "created_at": r["created_at"], "updated_at": r["updated_at"], "links": self._links(r)}

    def create_layout(self, actor, request, title=None, overrides=None):
        return self.generate(actor, request, overrides=overrides, save={"title": title})

    def list_layouts(self, actor):
        uid = _uid(actor)
        return [self._layout_meta(r) for r in self.db.all(D.layouts, order=desc(D.layouts.c.updated_at), owner_id=uid)]

    def get_layout(self, actor, lid, part="summary"):
        uid = _uid(actor)
        r = self._layout_row(uid, lid)
        self._event(actor, "layout.read", object_kind="layout", object_id=lid, detail={"part": part})
        return dict(self._layout_meta(r), part=part, data=self._part(r, part))

    def _part(self, r, part):
        layout = self.db.get_layout(r["layout_hash"]) or {}
        part = part or "summary"
        if part == "summary":
            return layout_summary(layout)
        if part == "full":
            return layout
        if part == "request":
            return r["request"]
        if part == "overrides":
            return r["overrides"]
        if part == "estimates":
            return estimates(layout)
        if part.startswith("rack:"):
            rid = part.split(":", 1)[1]
            rk = [x for x in layout.get("racks") or [] if x.get("id") == rid]
            if not rk:
                raise NotFound(f"no rack {rid}")
            return {"rack": rk[0], "devices": [d for d in layout.get("devices") or [] if d.get("rack") == rid]}
        if part in LAYOUT_PARTS:
            return layout.get(part)
        raise BadRequest(f"part must be one of {LAYOUT_PARTS} or rack:<id>")

    def update_layout(self, actor, lid, title=None, request=None, regenerate=None):
        uid = _uid(actor)
        r = self._layout_row(uid, lid)
        if request is not None or regenerate:
            req = request if request is not None else r["request"]
            layout = self._generate(uid, actor, req, lid)
            self._event(actor, "generate", detail=dict(request_summary(req), overrides=len(layout["service_overrides"])))
            r = self._store(actor, lid, req, layout, title)
        elif title:
            self.db.update(D.layouts, {"id": lid}, title=title, updated_at=D.now())
            r = self.db.one(D.layouts, id=lid)
        return self._layout_meta(r)

    def delete_layout(self, actor, lid):
        uid = _uid(actor)
        self._layout_row(uid, lid)
        self.db.delete(D.overrides, layout_id=lid, owner_id=uid)
        self.db.delete(D.layouts, id=lid)
        self._event(actor, "layout.delete", "audit", "layout", lid)
        return {"ok": True}

    def share_layout(self, actor, lid, enabled=True):
        uid = _uid(actor)
        self._layout_row(uid, lid)
        tok = secrets.token_urlsafe(24) if enabled else None
        self.db.update(D.layouts, {"id": lid}, visibility="link" if enabled else "private", share_token=tok)
        self._event(actor, "layout.share" if enabled else "layout.unshare", "audit", "layout", lid)
        return self._layout_meta(self.db.one(D.layouts, id=lid))

    def get_shared(self, token, part="full"):
        r = self.db.one(D.layouts, share_token=token) if token else None
        if not r or r["visibility"] != "link":
            raise NotFound("no such shared layout")
        self.db.event("layout.read_shared", object_kind="layout", object_id=r["id"])
        return {"id": r["id"], "title": r["title"], "request": r["request"], "part": part,
                "data": self._part(r, part), "read_only": True}

    # ------------------------------------------------------------------------------------------ checks/export
    def explain_check(self, actor, lid, check):
        uid = _uid(actor)
        r = self._layout_row(uid, lid)
        layout = self.db.get_layout(r["layout_hash"]) or {}
        checks = layout.get("checks") or []
        hits = []
        if isinstance(check, int) or (isinstance(check, str) and check.isdigit()):
            i = int(check)
            if 0 <= i < len(checks):
                hits = [(i, checks[i])]
        else:
            q = str(check or "").lower()
            hits = [(i, c) for i, c in enumerate(checks) if q in str(c.get("check", "")).lower()]
        if not hits:
            raise NotFound(f"no check matching {check!r}; {len(checks)} checks in this layout")
        i, c = hits[0]
        text = " ".join(str(v) for v in c.values())
        racks = [x["id"] for x in layout.get("racks") or [] if x.get("id") and x["id"] in text.split()]
        est = estimates(layout)
        return {"index": i, "check": c, "other_matches": [j for j, _ in hits[1:]],
                "status_meaning": {"OK": "meets the rule", "WARN": "needs a decision or a value we do not have",
                                   "FAIL": "breaks the rule", "INFO": "for information"}.get(c.get("status")),
                "racks_mentioned": racks,
                "figures_not_published": len(est),
                "overrides_in_play": layout.get("service_overrides") or [],
                "core_override_log": layout.get("overrides") or [],
                "hint": "figures marked estimate/derived/not_published/user carry less weight; see part=estimates"}

    def export(self, actor, lid, fmt="json", share_token=None):
        if share_token:
            r = self.db.one(D.layouts, share_token=share_token)
            if not r or r["visibility"] != "link":
                raise NotFound("no such shared layout")
        else:
            r = self._layout_row(_uid(actor), lid)
        fn = self.exporters.get(fmt)
        if not fn:
            raise NotImplementedYet(f"export format {fmt!r} not available yet (have: {', '.join(sorted(self.exporters))});"
                                    " PDF and presentation exporters register here (TOOLKIT Backlog 2, 3)")
        self.db.event("layout.export", user_id=(actor or {}).get("id"), object_kind="layout", object_id=r["id"],
                      detail={"format": fmt})
        return fn(r)

    def register_exporter(self, fmt, fn):
        """fn(layout_row, layout_dict) -> {content_type, filename, body (str|bytes)}"""
        self.exporters[fmt] = lambda r: fn(r, self.db.get_layout(r["layout_hash"]))

    def _export_json(self, r):
        return {"content_type": "application/json", "filename": f"layout-{r['id']}.json",
                "body": D.canonical(self.db.get_layout(r["layout_hash"]))}

    def _export_request(self, r):
        return {"content_type": "application/json", "filename": f"request-{r['id']}.json",
                "body": D.canonical({"request": r["request"], "overrides": r["overrides"]})}

    # --------------------------------------------------------------------------------------- corrections
    def _published_value(self, scope, target, parts):
        if scope == "equipment":
            item = self.cat.data["equipment"].get(target)
            if item is None:
                raise BadRequest("corrections apply to catalogue items; private items are not in the catalogue")
            return O.get_at(item, parts)
        if scope == "architecture":
            return O.get_at(self.cat.data["architectures"][target], parts)
        return O.get_at(core.DEFAULTS, parts)

    def submit_correction(self, actor, override_id=None, scope=None, target=None, path=None, value=None,
                          basis=None, evidence=None):
        uid = _uid(actor)
        if scope is not None and scope not in O.CATALOGUE_SCOPES:
            raise BadRequest("device and rack overrides belong to one layout; only equipment, architecture and rule "
                             "values can be corrected in the catalogue")
        if override_id is not None:
            o = self._override_row(uid, override_id)
            if o["scope"] not in O.CATALOGUE_SCOPES:
                raise BadRequest("device and rack overrides belong to one layout and cannot become catalogue corrections")
            scope, target, parts, value = o["scope"], o["target"], o["path"], o["value"]
            evidence = evidence or o["evidence"]
        else:
            target, parts = self._check_override(uid, scope, target, path, None)
        if basis not in gitapply.CONF:
            raise BadRequest(f"basis must be one of {gitapply.CONF} (how good the evidence is)")
        ev = {k: (evidence or {}).get(k) for k in ("url", "document", "page", "note", "public")}
        if not ev.get("url") and not ev.get("document"):
            raise BadRequest("evidence needs a url or a document (plus page and note)")
        old = self._published_value(scope, target, parts)
        if old == value:
            raise BadRequest("the value equals the catalogue's; nothing to correct")
        cid = self.db.insert(D.corrections, submitter_id=uid, override_id=override_id, scope=scope, target=target,
                             path=parts, old_value=old, new_value=value, basis=basis, evidence=ev,
                             status="submitted", created_at=D.now())
        self._event(actor, "correction.submit", "audit", "correction", cid,
                    {"scope": scope, "target": target, "path": ".".join(parts)})
        return self.get_correction(actor, cid)

    def _corr_view(self, r, trail=False):
        sub = self.db.one(D.users, id=r["submitter_id"]) or {}
        rev = self.db.one(D.users, id=r["reviewer_id"]) if r["reviewer_id"] else None
        out = dict(r, submitter_email=sub.get("email"), reviewer_email=(rev or {}).get("email"),
                   provenance={"conf": "approved-correction" if r["status"] in ("approved", "applied") else "user",
                               "by": sub.get("email"), "when": r["created_at"], "evidence": r["evidence"],
                               "approved_by": (rev or {}).get("email"), "approved_at": r["reviewed_at"]})
        if trail:
            ev = self.db.all(D.events, order=D.events.c.id, object_kind="correction", object_id=str(r["id"]))
            users = {}
            for e in ev:
                if e["user_id"] and e["user_id"] not in users:
                    users[e["user_id"]] = (self.db.one(D.users, id=e["user_id"]) or {}).get("email")
            out["trail"] = [{"at": e["at"], "action": e["action"], "by": users.get(e["user_id"]),
                             "detail": e["detail"]} for e in ev]
        return out

    def get_correction(self, actor, cid):
        uid = _uid(actor)
        r = self.db.one(D.corrections, id=cid)
        if not r or (r["submitter_id"] != uid and RANK.get(actor.get("role"), 0) < RANK["reviewer"]):
            raise NotFound("no such correction")
        return self._corr_view(r, trail=True)

    def list_corrections(self, actor, mine=False, status=None):
        uid = _uid(actor)
        q = select(D.corrections).order_by(D.corrections.c.id)
        if mine or RANK.get(actor.get("role"), 0) < RANK["reviewer"]:
            q = q.where(D.corrections.c.submitter_id == uid)
        if status:
            q = q.where(D.corrections.c.status == status)
        return [self._corr_view(r) for r in self.db.query(q)]

    def review_queue(self, actor):
        _need(actor, "reviewer")
        return self.list_corrections(actor, status="submitted")

    def withdraw_correction(self, actor, cid):
        uid = _uid(actor)
        r = self.db.one(D.corrections, id=cid)
        if not r or r["submitter_id"] != uid:
            raise NotFound("no such correction")
        if r["status"] != "submitted":
            raise Conflict(f"correction is {r['status']}")
        self.db.update(D.corrections, {"id": cid}, status="withdrawn")
        self._event(actor, "correction.withdraw", "audit", "correction", cid)
        return self.get_correction(actor, cid)

    def review_correction(self, actor, cid, decision, comment=None, basis=None):
        _need(actor, "reviewer")
        r = self.db.one(D.corrections, id=cid)
        if not r:
            raise NotFound("no such correction")
        if r["status"] != "submitted":
            raise Conflict(f"correction is {r['status']}")
        if r["submitter_id"] == actor["id"] and not self.settings.allow_self_review:
            raise Forbidden("you cannot review your own correction")
        if decision not in ("approve", "reject"):
            raise BadRequest("decision must be approve or reject")
        if decision == "reject" and not comment:
            raise BadRequest("a rejection needs a comment for the submitter")
        vals = dict(status="approved" if decision == "approve" else "rejected", reviewer_id=actor["id"],
                    review_comment=comment, reviewed_at=D.now())
        if basis:
            if basis not in gitapply.CONF:
                raise BadRequest(f"basis must be one of {gitapply.CONF}")
            vals["basis"] = basis
        self.db.update(D.corrections, {"id": cid}, **vals)
        self._event(actor, f"correction.{decision}", "audit", "correction", cid, {"comment": comment, "basis": basis})
        return self.get_correction(actor, cid)

    def _file_for(self, r):
        if r["scope"] == "equipment":
            return self.cat.data["equipment"][r["target"]].get("_file")
        if r["scope"] == "architecture":
            return self.cat.data["architectures"][r["target"]].get("_file")
        return None

    def apply_correction(self, actor, cid):
        _need(actor, "reviewer")
        r = self.db.one(D.corrections, id=cid)
        if not r:
            raise NotFound("no such correction")
        if r["status"] not in ("approved", "apply_failed"):
            raise Conflict(f"correction is {r['status']}; only approved corrections are applied")
        if r["scope"] == "rule":
            raise Conflict("rule corrections change code defaults (refarch core DEFAULTS): change them by hand, then "
                           "record the commit with mark-applied")
        rel = self._file_for(r)
        if not rel:
            raise Conflict("the catalogue does not say which YAML file holds this item")
        if str(rel).startswith("project:") or str(rel).startswith("/"):
            raise Conflict("this item comes from a private project overlay, not the public data repo: "
                           "change it in the overlay by hand, then record it with mark-applied")
        c = self._corr_view(r)
        try:
            res = gitapply.apply_correction(self.settings, c, rel)
        except gitapply.ApplyError as e:
            self.db.update(D.corrections, {"id": cid}, status="apply_failed", apply_error=str(e)[:2000])
            self._event(actor, "correction.apply_failed", "audit", "correction", cid, {"error": str(e)[:300]})
            return self.get_correction(actor, cid)
        self.db.update(D.corrections, {"id": cid}, status="applied", applied_ref=res["ref"], applied_at=D.now(),
                       apply_error=None)
        self._event(actor, "correction.apply", "audit", "correction", cid, res)
        return self.get_correction(actor, cid)

    def mark_applied(self, actor, cid, ref):
        _need(actor, "reviewer")
        r = self.db.one(D.corrections, id=cid)
        if not r:
            raise NotFound("no such correction")
        if r["status"] not in ("approved", "apply_failed"):
            raise Conflict(f"correction is {r['status']}")
        if not ref:
            raise BadRequest("ref (commit sha or PR url) is required")
        self.db.update(D.corrections, {"id": cid}, status="applied", applied_ref=str(ref)[:500], applied_at=D.now())
        self._event(actor, "correction.mark_applied", "audit", "correction", cid, {"ref": ref})
        return self.get_correction(actor, cid)

    # --------------------------------------------------------------------------------------------- admin
    def list_users(self, actor):
        _need(actor, "admin")
        return [{k: u[k] for k in ("id", "email", "name", "role", "disabled", "created_at", "last_login_at")}
                for u in self.db.all(D.users, order=D.users.c.id)]

    def set_user(self, actor, user_id, role=None, disabled=None):
        _need(actor, "admin")
        u = self.db.one(D.users, id=user_id)
        if not u:
            raise NotFound("no such user")
        vals = {}
        if role is not None:
            if role not in ROLES:
                raise BadRequest(f"role must be one of {ROLES}")
            if u["id"] == actor["id"] and role != "admin":
                raise BadRequest("an admin cannot demote themself (ask another admin)")
            vals["role"] = role
        if disabled is not None:
            vals["disabled"] = bool(disabled)
            if disabled:
                self.db.delete(D.sessions, user_id=user_id)
        if vals:
            self.db.update(D.users, {"id": user_id}, **vals)
            self._event(actor, "user.update", "audit", "user", user_id, {"from": u["role"], **vals})
        return {k: v for k, v in self.db.one(D.users, id=user_id).items() if k != "sub"}

    def usage(self, actor, days=30):
        _need(actor, "admin")
        since = D.ago(int(days))
        q = (select(D.events.c.user_id, D.events.c.action, func.count().label("n"), func.max(D.events.c.at).label("last"))
             .where(D.events.c.at >= since).group_by(D.events.c.user_id, D.events.c.action))
        per = {}
        for row in self.db.query(q):
            u = per.setdefault(row["user_id"], {"actions": {}, "last_seen": ""})
            u["actions"][row["action"]] = row["n"]
            u["last_seen"] = max(u["last_seen"], row["last"])
        emails = {u["id"]: u["email"] for u in self.db.all(D.users)}
        return {"since": since, "users": [{"user_id": k, "email": emails.get(k), **v}
                                          for k, v in sorted(per.items(), key=lambda kv: kv[1]["last_seen"], reverse=True)]}

    def purge(self, actor=None):
        if actor is not None:
            _need(actor, "admin")
        n = self.db.purge(self.settings.usage_retention_days, self.settings.audit_retention_days)
        if actor is not None:
            self._event(actor, "admin.purge", "audit", detail={"deleted": n})
        return {"deleted": n}

    def reload_catalogue(self, actor, rebuild=False):
        _need(actor, "admin")
        if rebuild:
            repo = self.settings.git_repo
            if not repo or str(self.settings.catalogue_path).startswith("https://"):
                raise Conflict("rebuild needs DCFORGE_GIT_REPO (a dcforge-data clone) and a local DCFORGE_CATALOGUE path")
            data = f"{repo}/{self.settings.git_subdir}" if self.settings.git_subdir else repo
            cmd = [sys.executable, str(REFARCH_ROOT / "tools" / "build_db.py"), "--data", data,
                   "--json", self.settings.catalogue_path]
            if self.settings.project_dir:
                cmd += ["--project", self.settings.project_dir]
            r = subprocess.run(cmd, cwd=str(REFARCH_ROOT), capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                raise Conflict("build_db failed: " + (r.stderr or r.stdout)[-500:])
        before = self.cat.version
        self.cat.load()
        self._event(actor, "admin.catalogue_reload", "audit", detail={"from": before, "to": self.cat.version})
        return self.cat.meta()
