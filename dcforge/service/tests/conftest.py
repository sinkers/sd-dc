import base64
import hashlib
import json
import os
import pathlib
import sys
import time
import urllib.parse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

SERVICE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVICE))

from refarch_service.catalogue import Catalogue  # noqa: E402
from refarch_service.config import CODE_ROOT, Settings  # noqa: E402
from refarch_service.service import Service  # noqa: E402


def _public_catalogue():
    """$DCFORGE_CATALOGUE if set, else built once from the public data repo ($DCFORGE_DATA) with no project overlay."""
    given = os.environ.get("DCFORGE_CATALOGUE")
    if given:
        return pathlib.Path(given)
    import subprocess
    out = pathlib.Path(os.environ.get("DCFORGE_TEST_CACHE", "/tmp")) / f"dcforge-test-catalogue-{os.getpid()}.json"
    env = {k: v for k, v in os.environ.items() if k not in ("DCFORGE_PROJECT", "REFARCH_PROJECT")}
    subprocess.run([sys.executable, str(CODE_ROOT / "tools" / "build_db.py"), "--json", str(out),
                    "--db", str(out.with_suffix(".sqlite"))], check=True, env=env, capture_output=True)
    return out


CATALOGUE_PATH = _public_catalogue()


@pytest.fixture(scope="session")
def catalogue():
    c = Catalogue(CATALOGUE_PATH)
    assert c.data.get("public", True), "service tests run on the public catalogue only"
    return c


PG = os.environ.get("REFARCH_TEST_DATABASE_URL")   # e.g. postgresql+psycopg://u:p@127.0.0.1:55432/refarch
# DynamoDB Local, e.g. docker run -d -p 8000:8000 amazon/dynamodb-local -jar DynamoDBLocal.jar -inMemory
DDB = os.environ.get("DCFORGE_TEST_DYNAMODB") or os.environ.get("REFARCH_TEST_DYNAMODB")   # http://127.0.0.1:8000


def _db_url(tmp_path, name):
    if DDB:
        import uuid
        os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
        os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")
        return f"dynamodb://t{uuid.uuid4().hex[:12]}-{name}?endpoint={DDB}&region=local&create=1"
    if not PG:
        return f"sqlite:///{tmp_path}/{name}.sqlite"
    from sqlalchemy import create_engine
    from refarch_service.db import md
    eng = create_engine(PG)
    md.drop_all(eng)
    eng.dispose()
    return PG


def dev_settings(tmp_path, **kw):
    s = Settings(mode="dev", public_url="http://testserver", database_url=_db_url(tmp_path, "t"),
                 session_key="k" * 40, catalogue_path=str(CATALOGUE_PATH), viewer_dir=str(tmp_path / "noviewer"))
    for k, v in kw.items():
        setattr(s, k, v)
    s.validate()
    return s


@pytest.fixture
def svc(tmp_path, catalogue):
    return Service(dev_settings(tmp_path), catalogue=catalogue)


@pytest.fixture
def users(svc):
    """alice and bob (users), rita (reviewer), ada (admin)."""
    from refarch_service import db as D
    out = {}
    for name, role in (("alice", "user"), ("bob", "user"), ("rita", "reviewer"), ("ada", "admin")):
        u = svc.sign_in(f"{name}@example.com", name, sub=f"dev:{name}")
        svc.db.update(D.users, {"id": u["id"]}, role=role)
        out[name] = svc.db.one(D.users, id=u["id"])
    return out


# ------------------------------------------------------------------------------------------- mocked Google IdP

def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class FakeGoogle:
    """Plays Google's discovery, JWKS and token endpoints, and checks PKCE like Google does."""
    ISS = "https://accounts.google.com"

    def __init__(self, client_id, client_secret):
        self.client_id, self.client_secret = client_id, client_secret
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        jwk.update(kid="k1", use="sig", alg="RS256")
        self.jwks = {"keys": [jwk]}
        self.codes = {}
        self.claims_override = {}
        self.token_requests = []

    def approve(self, auth_url, email="alice@example.com", hd=None, **claims):
        """The user signs in at Google: returns the (code, state) Google would redirect back with."""
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(auth_url).query))
        assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
        code = "code-" + str(len(self.codes))
        self.codes[code] = {"challenge": q["code_challenge"], "nonce": q["nonce"], "email": email, "hd": hd,
                            "redirect_uri": q["redirect_uri"], "claims": claims}
        return code, q["state"]

    def id_token(self, c):
        now = int(time.time())
        claims = {"iss": self.ISS, "aud": self.client_id, "sub": "g-" + c["email"], "email": c["email"],
                  "email_verified": True, "name": c["email"].split("@")[0], "iat": now, "exp": now + 3600,
                  "nonce": c["nonce"]}
        if c["hd"]:
            claims["hd"] = c["hd"]
        claims.update(c["claims"])
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})

    def handler(self, request: httpx.Request):
        url = str(request.url)
        if url.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": self.ISS,
                                             "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
                                             "token_endpoint": "https://oauth2.googleapis.com/token",
                                             "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs"})
        if url.endswith("/oauth2/v3/certs"):
            return httpx.Response(200, json=self.jwks)
        if url.endswith("/token"):
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            self.token_requests.append(form)
            c = self.codes.pop(form.get("code"), None)
            if not c or form.get("client_secret") != self.client_secret or form.get("redirect_uri") != c["redirect_uri"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            if _b64(hashlib.sha256(form.get("code_verifier", "").encode()).digest()) != c["challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "PKCE"})
            return httpx.Response(200, json={"id_token": self.id_token(c), "access_token": "at", "expires_in": 3600})
        return httpx.Response(404)


@pytest.fixture
def google():
    return FakeGoogle("cid.apps.googleusercontent.com", "csecret")


@pytest.fixture
def prod_app(tmp_path, catalogue, google):
    from fastapi.testclient import TestClient
    from refarch_service.app import create_app
    s = Settings(mode="prod", public_url="https://refarch.test", database_url=_db_url(tmp_path, "p"),
                 google_client_id=google.client_id, google_client_secret=google.client_secret,
                 session_key="s" * 48, allowed_domains=["example.com"], bootstrap_admins=["ada@example.com"],
                 catalogue_path=str(CATALOGUE_PATH), viewer_dir=str(tmp_path / "noviewer"))
    s.validate()
    svc = Service(s, catalogue=catalogue)
    app = create_app(s, svc, http=httpx.Client(transport=httpx.MockTransport(google.handler)))
    client = TestClient(app, base_url="https://refarch.test", follow_redirects=False)
    return client, svc


@pytest.fixture
def dev_client(tmp_path, catalogue):
    from fastapi.testclient import TestClient
    from refarch_service.app import create_app
    s = dev_settings(tmp_path)
    svc = Service(s, catalogue=catalogue)
    return (lambda: TestClient(create_app(s, svc), base_url="http://testserver", follow_redirects=False)), svc


def dev_login(make_client, email, role="user"):
    c = make_client()
    r = c.get("/auth/dev-login", params={"email": email, "role": role, "next": "/api/whoami"})
    assert r.status_code == 302, r.text
    return c
