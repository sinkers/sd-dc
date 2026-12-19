"""REST API, auth routes, MCP over HTTP and the static viewer (TOOLKIT.md section 13).

    REFARCH_MODE=dev service/.venv/bin/uvicorn refarch_service.app:app --app-dir service --port 8790

Every /api route is a thin call into Service; nothing here decides permissions.
"""
from __future__ import annotations

import html
import logging
import pathlib
import re
from typing import Any, Optional

from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db as D
from . import mcp
from .config import Settings
from .oidc import STATE_COOKIE, STATE_MAX_AGE, GoogleOIDC, OIDCError
from .service import ROLES, Service, ServiceError, Unauthorized

SESSION_COOKIE = "refarch_session"
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
log = logging.getLogger("refarch.service")


class _RedactCallback(logging.Filter):
    """Keep the one-time authorization code and state out of the access log."""
    pat = re.compile(r"(/auth/callback)\?[^ \"]*")

    def filter(self, record):
        try:
            if record.args and isinstance(record.args, tuple):
                record.args = tuple(self.pat.sub(r"\1?<redacted>", a) if isinstance(a, str) else a
                                    for a in record.args)
            record.msg = self.pat.sub(r"\1?<redacted>", str(record.msg))
        except Exception:
            pass
        return True


def create_app(settings: Settings | None = None, service: Service | None = None, http=None) -> FastAPI:
    settings = settings or Settings.from_env()
    svc = service or Service(settings)
    oidc = None if settings.dev and not settings.google_client_id else GoogleOIDC(settings, http)
    logging.getLogger("uvicorn.access").addFilter(_RedactCallback())
    svc.purge()

    app = FastAPI(title="dcforge service", version=svc.meta()["version"],
                  description="Rack layouts from reference architectures; user overrides and reviewed corrections.")
    app.state.svc, app.state.settings, app.state.oidc = svc, settings, oidc

    # ------------------------------------------------------------------------------------------ helpers
    def actor_of(request: Request):
        auth = request.headers.get("authorization", "")
        u = None
        if auth.lower().startswith("bearer "):
            u = svc.user_for_token(auth.split(None, 1)[1].strip())
            if u:
                request.state.via = "token"
        if u is None:
            u = svc.user_for_session(request.cookies.get(SESSION_COOKIE))
            if u:
                request.state.via = "cookie"
        if u:
            u = dict(u, _ip=request.client.host if request.client else None)
        return u

    def need(request: Request):
        u = actor_of(request)
        if not u:
            raise Unauthorized("sign in first")
        return u

    def set_session(resp, sid):
        resp.set_cookie(SESSION_COOKIE, sid, max_age=settings.session_days * 86400, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path="/")

    @app.exception_handler(ServiceError)
    async def _svc_err(request, exc: ServiceError):
        return JSONResponse({"error": str(exc), "kind": type(exc).__name__}, status_code=exc.status)

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):
        p = request.url.path
        if request.method in MUTATING and (p.startswith("/api/") or p == "/mcp") \
                and not request.headers.get("authorization", "").lower().startswith("bearer "):
            ct = request.headers.get("content-type", "")
            origin = request.headers.get("origin")
            # a cross-site POST can be a "simple" form post; JSON, PUT and DELETE are preflighted and we send no CORS
            if request.method == "POST" and not ct.startswith("application/json"):
                return JSONResponse({"error": "state-changing calls must send application/json"}, status_code=415)
            if origin and origin.rstrip("/") != settings.public_url:
                return JSONResponse({"error": "cross-origin request refused"}, status_code=403)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if settings.dev:
            resp.headers["X-Refarch-Dev"] = "DEV LOGIN - NOT FOR PRODUCTION"
        return resp

    # ------------------------------------------------------------------------------------------- meta
    @app.get("/api/health")
    def health():
        return svc.health()

    @app.get("/api/meta")
    def meta():
        return svc.meta()

    @app.get("/api/whoami")
    def whoami(request: Request):
        return svc.whoami(actor_of(request))

    # ------------------------------------------------------------------------------------------- auth
    @app.get("/auth/login")
    def login(next: str = "/viewer/"):
        if oidc is None:
            return RedirectResponse(f"/auth/dev-login?next={next}", status_code=302)
        url, cookie = oidc.start(next)
        resp = RedirectResponse(url, status_code=302)
        resp.set_cookie(STATE_COOKIE, cookie, max_age=STATE_MAX_AGE, httponly=True, secure=settings.cookie_secure,
                        samesite="lax", path="/auth")
        return resp

    @app.get("/auth/callback")
    def callback(request: Request, code: str = "", state: str = "", error: str = ""):
        if oidc is None:
            return JSONResponse({"error": "Google sign-in is not configured"}, status_code=404)
        if error:
            return HTMLResponse(f"<p>Sign-in cancelled ({html.escape(error)}). <a href='/auth/login'>Try again</a></p>",
                                status_code=400)
        try:
            claims, nxt = oidc.finish(code, state, request.cookies.get(STATE_COOKIE))
            user = svc.sign_in(claims["email"], claims.get("name"), claims["sub"], claims.get("hd"),
                               ip=request.client.host if request.client else None)
        except OIDCError as e:
            svc.db.event("auth.failed", kind="audit", detail={"reason": str(e)[:200]})
            return HTMLResponse(f"<p>Sign-in failed: {html.escape(str(e))}. <a href='/auth/login'>Try again</a></p>",
                                status_code=400)
        except ServiceError as e:
            return HTMLResponse(f"<p>{html.escape(str(e))}</p>", status_code=e.status)
        resp = RedirectResponse(nxt, status_code=302)
        set_session(resp, svc.create_session(user))
        resp.delete_cookie(STATE_COOKIE, path="/auth")
        return resp

    @app.post("/auth/logout")
    def logout(request: Request):
        svc.end_session(request.cookies.get(SESSION_COOKIE), actor_of(request))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    if settings.dev:
        @app.get("/auth/dev-login")
        def dev_login(request: Request, email: str = "", role: str = "user", next: str = "/viewer/"):
            banner = ("<p style='background:#b00;color:#fff;padding:8px;font:bold 16px sans-serif'>"
                      "DEV LOGIN - NOT FOR PRODUCTION. Anyone can sign in as anyone.</p>")
            if not email:
                opts = "".join(f"<option>{r}</option>" for r in ROLES)
                return HTMLResponse(f"{banner}<form><input name=email placeholder=email> <select name=role>{opts}"
                                    f"</select><input type=hidden name=next value='{html.escape(next)}'>"
                                    f"<button>Sign in</button></form>")
            if role not in ROLES:
                return JSONResponse({"error": "bad role"}, status_code=400)
            user = svc.sign_in(email, email.split("@")[0], sub=f"dev:{email.lower()}", ip=None, dev=True)
            if user["role"] != role:
                svc.db.update(D.users, {"id": user["id"]}, role=role)
            if not next.startswith("/") or next.startswith("//"):
                next = "/viewer/"
            resp = RedirectResponse(next, status_code=302)
            set_session(resp, svc.create_session(user, dev=True))
            return resp

    # ------------------------------------------------------------------------------------------- catalogue
    @app.get("/api/catalogue/architectures")
    def architectures(request: Request):
        return svc.list_architectures(need(request))

    @app.get("/api/catalogue/servers")
    def servers(request: Request, gpu: str = None, cooling: str = None, vendor: str = None, arch: str = None):
        return svc.list_servers(need(request), gpu, cooling, vendor, arch)

    @app.get("/api/catalogue/compatibility")
    def compatibility(request: Request, arch: str):
        return svc.compatibility(need(request), arch)

    @app.get("/api/catalogue/search")
    def search(request: Request, q: str = None, category: str = None, vendor: str = None, limit: int = 100):
        return svc.search_equipment(need(request), q, category, vendor, limit)

    @app.get("/api/catalogue/equipment/{eid}")
    def equipment(request: Request, eid: str):
        return svc.get_equipment(need(request), eid)

    # ------------------------------------------------------------------------------------------- generate
    @app.post("/api/generate")
    def generate(request: Request, body: dict = Body(...)):
        return svc.generate(need(request), body.get("request"), body.get("layout_id"), body.get("overrides"),
                            body.get("save"))

    # ------------------------------------------------------------------------------------------- layouts
    @app.get("/api/layouts")
    def layouts(request: Request):
        return svc.list_layouts(need(request))

    @app.post("/api/layouts")
    def layout_create(request: Request, body: dict = Body(...)):
        return svc.create_layout(need(request), body.get("request"), body.get("title"), body.get("overrides"))

    @app.get("/api/layouts/{lid}")
    def layout_get(request: Request, lid: int, part: str = "summary"):
        return svc.get_layout(need(request), lid, part)

    @app.get("/api/layouts/{lid}/layout")
    def layout_full(request: Request, lid: int):
        return svc.get_layout(need(request), lid, "full")["data"]

    @app.put("/api/layouts/{lid}")
    def layout_update(request: Request, lid: int, body: dict = Body(...)):
        return svc.update_layout(need(request), lid, body.get("title"), body.get("request"), body.get("regenerate"))

    @app.delete("/api/layouts/{lid}")
    def layout_delete(request: Request, lid: int):
        return svc.delete_layout(need(request), lid)

    @app.post("/api/layouts/{lid}/share")
    def layout_share(request: Request, lid: int, body: dict = Body(default={})):
        return svc.share_layout(need(request), lid, body.get("enabled", True))

    @app.get("/api/layouts/{lid}/explain")
    def layout_explain(request: Request, lid: int, check: str):
        return svc.explain_check(need(request), lid, check)

    @app.get("/api/layouts/{lid}/export")
    def layout_export(request: Request, lid: int, format: str = "json"):
        out = svc.export(need(request), lid, format)
        return Response(out["body"], media_type=out["content_type"],
                        headers={"Content-Disposition": f'attachment; filename="{out["filename"]}"'})

    @app.get("/api/shared/{token}")
    def shared(token: str, part: str = "full"):
        return svc.get_shared(token, part)

    # ------------------------------------------------------------------------------------------- overrides
    @app.get("/api/overrides")
    def overrides(request: Request, layout_id: Optional[int] = None):
        return svc.list_overrides(need(request), layout_id)

    @app.post("/api/overrides")
    def override_set(request: Request, body: dict = Body(...)):
        return svc.set_override(need(request), body.get("scope"), body.get("target"), body.get("path"),
                                body.get("value"), body.get("note"), body.get("evidence"), body.get("layout_id"))

    @app.put("/api/overrides/{oid}")
    def override_put(request: Request, oid: int, body: dict = Body(...)):
        a = need(request)
        cur = svc.get_override(a, oid)
        return svc.set_override(a, cur["scope"], cur["target"], cur["path"], body.get("value", cur["value"]),
                                body.get("note", cur["note"]), body.get("evidence", cur["evidence"]), cur["layout_id"])

    @app.delete("/api/overrides/{oid}")
    def override_delete(request: Request, oid: int):
        return svc.delete_override(need(request), oid)

    @app.get("/api/equipment/private")
    def private_list(request: Request):
        return svc.list_private_equipment(need(request))

    @app.post("/api/equipment/private")
    def private_add(request: Request, body: dict = Body(...)):
        return svc.add_private_equipment(need(request), body.get("item"), body.get("note"))

    @app.delete("/api/equipment/private/{pid}")
    def private_delete(request: Request, pid: int):
        return svc.delete_private_equipment(need(request), pid)

    # ------------------------------------------------------------------------------------------- corrections
    @app.post("/api/corrections")
    def correction_submit(request: Request, body: dict = Body(...)):
        return svc.submit_correction(need(request), body.get("override_id"), body.get("scope"), body.get("target"),
                                     body.get("path"), body.get("value"), body.get("basis"), body.get("evidence"))

    @app.get("/api/corrections")
    def corrections(request: Request, mine: bool = False, status: str = None):
        return svc.list_corrections(need(request), mine, status)

    @app.get("/api/corrections/queue")
    def review_queue(request: Request):
        return svc.review_queue(need(request))

    @app.get("/api/corrections/{cid}")
    def correction_get(request: Request, cid: int):
        return svc.get_correction(need(request), cid)

    @app.post("/api/corrections/{cid}/withdraw")
    def correction_withdraw(request: Request, cid: int):
        return svc.withdraw_correction(need(request), cid)

    @app.post("/api/corrections/{cid}/review")
    def correction_review(request: Request, cid: int, body: dict = Body(...)):
        return svc.review_correction(need(request), cid, body.get("decision"), body.get("comment"), body.get("basis"))

    @app.post("/api/corrections/{cid}/apply")
    def correction_apply(request: Request, cid: int):
        return svc.apply_correction(need(request), cid)

    @app.post("/api/corrections/{cid}/mark-applied")
    def correction_mark(request: Request, cid: int, body: dict = Body(...)):
        return svc.mark_applied(need(request), cid, body.get("ref"))

    # ------------------------------------------------------------------------------------------- tokens, admin
    @app.get("/api/tokens")
    def tokens(request: Request):
        return svc.list_tokens(need(request))

    @app.post("/api/tokens")
    def token_create(request: Request, body: dict = Body(default={})):
        return svc.create_token(need(request), body.get("name"))

    @app.delete("/api/tokens/{tid}")
    def token_revoke(request: Request, tid: int):
        return svc.revoke_token(need(request), tid)

    @app.get("/api/admin/users")
    def users(request: Request):
        return svc.list_users(need(request))

    @app.put("/api/admin/users/{uid}")
    def user_set(request: Request, uid: int, body: dict = Body(...)):
        return svc.set_user(need(request), uid, body.get("role"), body.get("disabled"))

    @app.get("/api/admin/usage")
    def usage(request: Request, days: int = 30):
        return svc.usage(need(request), days)

    @app.post("/api/admin/purge")
    def purge(request: Request):
        return svc.purge(need(request))

    @app.post("/api/admin/catalogue/reload")
    def reload(request: Request, body: dict = Body(default={})):
        return svc.reload_catalogue(need(request), bool(body.get("rebuild")))

    # ------------------------------------------------------------------------------------------- MCP over HTTP
    @app.post("/mcp")
    async def mcp_http(request: Request):
        actor = actor_of(request)
        if not actor:
            return JSONResponse({"error": "bearer API token or session required"}, status_code=401,
                                headers={"WWW-Authenticate": "Bearer"})
        try:
            msg: Any = await request.json()
        except Exception:
            return JSONResponse(mcp._error(None, -32700, "parse error"), status_code=400)
        if isinstance(msg, list):
            out = [r for r in (mcp.handle(svc, actor, m) for m in msg) if r is not None]
            return JSONResponse(out) if out else Response(status_code=202)
        out = mcp.handle(svc, actor, msg)
        return JSONResponse(out) if out is not None else Response(status_code=202)

    @app.get("/mcp")
    def mcp_get():
        return Response(status_code=405)

    # ------------------------------------------------------------------------------------------- viewer
    vdir = pathlib.Path(settings.viewer_dir) if settings.viewer_dir else None
    if vdir and vdir.is_dir():
        app.mount("/viewer", StaticFiles(directory=str(vdir), html=True), name="viewer")

    @app.get("/")
    def root():
        return RedirectResponse("/viewer/" if vdir and vdir.is_dir() else "/docs")

    return app


class _Lazy:
    """`uvicorn refarch_service.app:app` builds the app on first use, so importing this module reads no env."""
    _app = None

    async def __call__(self, scope, receive, send):
        if _Lazy._app is None:
            _Lazy._app = create_app()
        await _Lazy._app(scope, receive, send)


app = _Lazy()
