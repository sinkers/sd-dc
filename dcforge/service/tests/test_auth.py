"""Google OIDC (code + PKCE) against a mocked IdP; session cookie flags; dev/prod guards; log redaction."""
import logging

import pytest

from refarch_service import db as D
from refarch_service.app import _RedactCallback
from refarch_service.config import ConfigError, Settings


def sign_in(client, google, email="alice@example.com", hd="example.com", **claims):
    r = client.get("/auth/login", params={"next": "/api/whoami"})
    assert r.status_code == 302
    url = r.headers["location"]
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    code, state = google.approve(url, email=email, hd=hd, **claims)
    return client.get("/auth/callback", params={"code": code, "state": state})


def test_full_flow_sets_secure_session(prod_app, google):
    client, svc = prod_app
    r = sign_in(client, google)
    assert r.status_code == 302 and r.headers["location"] == "/api/whoami"
    cookie = [h for h in r.headers.get_list("set-cookie") if h.startswith("refarch_session=")][0].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    me = client.get("/api/whoami").json()
    assert me["signed_in"] and me["user"]["email"] == "alice@example.com" and me["user"]["role"] == "user"
    # PKCE: the token request carried the verifier and the mock checked it against the challenge
    assert google.token_requests[-1]["code_verifier"]
    acts = [e["action"] for e in svc.db.all(D.events)]
    assert "auth.login" in acts


def test_bootstrap_admin(prod_app, google):
    client, _ = prod_app
    sign_in(client, google, email="ada@example.com")
    assert client.get("/api/whoami").json()["user"]["role"] == "admin"


def test_domain_not_allowed(prod_app, google):
    client, _ = prod_app
    r = sign_in(client, google, email="eve@evil.test", hd=None)
    assert r.status_code == 403
    assert not client.get("/api/whoami").json()["signed_in"]


def test_unverified_email_rejected(prod_app, google):
    client, _ = prod_app
    r = sign_in(client, google, email_verified=False)
    assert r.status_code == 400 and "not verified" in r.text


def test_wrong_audience_and_expired_rejected(prod_app, google):
    client, _ = prod_app
    assert sign_in(client, google, aud="someone-else").status_code == 400
    assert sign_in(client, google, exp=1000, iat=900).status_code == 400


def test_nonce_mismatch_rejected(prod_app, google):
    client, _ = prod_app
    assert sign_in(client, google, nonce="replayed").status_code == 400


def test_state_mismatch_and_missing_cookie(prod_app, google):
    client, _ = prod_app
    r = client.get("/auth/login")
    code, _state = google.approve(r.headers["location"])
    assert client.get("/auth/callback", params={"code": code, "state": "forged"}).status_code == 400
    client.cookies.clear()
    r = client.get("/auth/login")
    code, state = google.approve(r.headers["location"])
    client.cookies.clear()     # state cookie lost (another browser)
    assert client.get("/auth/callback", params={"code": code, "state": state}).status_code == 400


def test_tampered_state_cookie(prod_app, google):
    client, _ = prod_app
    r = client.get("/auth/login")
    code, state = google.approve(r.headers["location"])
    client.cookies.set("refarch_oidc", "x" + client.cookies.get("refarch_oidc"), domain="refarch.test", path="/auth")
    assert client.get("/auth/callback", params={"code": code, "state": state}).status_code == 400


def test_logout_kills_session(prod_app, google):
    client, _ = prod_app
    sign_in(client, google)
    assert client.get("/api/whoami").json()["signed_in"]
    sid = client.cookies.get("refarch_session")
    client.post("/auth/logout")
    client.cookies.set("refarch_session", sid, domain="refarch.test")   # replaying the old cookie does not work
    assert not client.get("/api/whoami").json()["signed_in"]


def test_no_dev_login_in_prod(prod_app):
    client, _ = prod_app
    assert client.get("/auth/dev-login", params={"email": "x@example.com"}).status_code == 404


def test_api_requires_sign_in(prod_app):
    client, _ = prod_app
    assert client.get("/api/catalogue/architectures").status_code == 401
    assert client.get("/api/health").status_code == 200


def test_meta_has_no_secrets(prod_app):
    client, _ = prod_app
    txt = client.get("/api/meta").text
    for secret in ("csecret", "s" * 48):
        assert secret not in txt


def test_config_guards():
    with pytest.raises(ConfigError):
        Settings.from_env({"REFARCH_MODE": "dev", "REFARCH_PUBLIC_URL": "https://refarch.example.com"})
    with pytest.raises(ConfigError):
        Settings.from_env({"REFARCH_MODE": "prod", "REFARCH_PUBLIC_URL": "https://r.example.com",
                           "REFARCH_DATABASE_URL": "sqlite://"})          # no Google client, no session key
    with pytest.raises(ConfigError):
        Settings.from_env({"REFARCH_MODE": "prod", "REFARCH_PUBLIC_URL": "http://r.example.com",
                           "REFARCH_DATABASE_URL": "sqlite://", "REFARCH_GOOGLE_CLIENT_ID": "a",
                           "REFARCH_GOOGLE_CLIENT_SECRET": "b", "REFARCH_SESSION_KEY": "k" * 40})
    with pytest.raises(ConfigError):
        Settings.from_env({"REFARCH_MODE": "prod"})                       # no database URL
    assert "csecret" not in repr(Settings(google_client_secret="csecret"))


def test_callback_query_redacted_in_access_log():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4", "GET", "/auth/callback?code=4/abc&state=xyz", "1.1", 302), None)
    _RedactCallback().filter(rec)
    assert "4/abc" not in rec.getMessage() and "<redacted>" in rec.getMessage()
