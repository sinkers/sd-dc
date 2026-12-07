"""Google sign-in: OpenID Connect authorization code flow with PKCE (S256), state and nonce (TOOLKIT.md 13.2).

The transient state (state, nonce, PKCE verifier, return path) rides in a signed, 10-minute, HttpOnly cookie, so the
server keeps nothing between the redirect and the callback. The ID token is verified against the IdP's JWKS
(RS256 signature, iss, aud, exp, iat, nonce) and must carry email_verified. `http` is an httpx.Client; tests pass one
with a MockTransport that plays Google.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .config import GOOGLE_ISSUERS

STATE_COOKIE = "refarch_oidc"
STATE_MAX_AGE = 600


class OIDCError(Exception):
    pass


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class GoogleOIDC:
    def __init__(self, settings, http: httpx.Client | None = None):
        self.s = settings
        self.http = http or httpx.Client(timeout=10)
        self.signer = URLSafeTimedSerializer(settings.session_key, salt="refarch-oidc-state")
        self._disc = None
        self._disc_at = 0
        self._jwks = None
        self._jwks_at = 0

    @property
    def redirect_uri(self):
        return f"{self.s.public_url}/auth/callback"

    def discovery(self):
        if not self._disc or time.time() - self._disc_at > 3600:
            r = self.http.get(self.s.google_discovery_url)
            r.raise_for_status()
            self._disc, self._disc_at = r.json(), time.time()
        return self._disc

    def jwks(self, force=False):
        if force or not self._jwks or time.time() - self._jwks_at > 3600:
            r = self.http.get(self.discovery()["jwks_uri"])
            r.raise_for_status()
            self._jwks, self._jwks_at = r.json(), time.time()
        return self._jwks

    def start(self, next_path="/"):
        """-> (authorization URL, signed state cookie value)."""
        if not next_path.startswith("/") or next_path.startswith("//"):
            next_path = "/"
        verifier = _b64(secrets.token_bytes(48))
        state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        params = {
            "response_type": "code", "client_id": self.s.google_client_id, "redirect_uri": self.redirect_uri,
            "scope": "openid email profile", "state": state, "nonce": nonce,
            "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        if self.s.allowed_domains:
            params["hd"] = self.s.allowed_domains[0] if len(self.s.allowed_domains) == 1 else "*"
        url = self.discovery()["authorization_endpoint"] + "?" + urlencode(params)
        cookie = self.signer.dumps({"state": state, "nonce": nonce, "verifier": verifier, "next": next_path})
        return url, cookie

    def finish(self, code, state, cookie):
        """Callback: -> (claims, next_path). Raises OIDCError on anything off."""
        if not cookie:
            raise OIDCError("sign-in session expired; start again")
        try:
            st = self.signer.loads(cookie, max_age=STATE_MAX_AGE)
        except BadSignature:
            raise OIDCError("sign-in state is invalid or expired; start again")
        if not state or not secrets.compare_digest(str(state), st["state"]):
            raise OIDCError("state mismatch")
        if not code:
            raise OIDCError("no authorization code")
        d = self.discovery()
        r = self.http.post(d["token_endpoint"], data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
            "client_id": self.s.google_client_id, "client_secret": self.s.google_client_secret,
            "code_verifier": st["verifier"]})
        if r.status_code != 200:
            raise OIDCError(f"token endpoint refused the code ({r.status_code})")
        idt = r.json().get("id_token")
        if not idt:
            raise OIDCError("no id_token in the token response")
        claims = self.verify(idt, st["nonce"])
        return claims, st["next"]

    def verify(self, idt, nonce):
        try:
            kid = jwt.get_unverified_header(idt).get("kid")
        except jwt.PyJWTError as e:
            raise OIDCError(f"bad id_token: {e}")
        keys = self.jwks().get("keys", [])
        jwk = next((k for k in keys if k.get("kid") == kid), None)
        if jwk is None:  # key rotation: refetch once
            jwk = next((k for k in self.jwks(force=True).get("keys", []) if k.get("kid") == kid), None)
        if jwk is None:
            raise OIDCError("id_token signed with an unknown key")
        try:
            claims = jwt.decode(idt, jwt.PyJWK(jwk).key, algorithms=["RS256"], audience=self.s.google_client_id,
                                options={"require": ["iss", "aud", "exp", "iat", "sub"]}, leeway=60)
        except jwt.PyJWTError as e:
            raise OIDCError(f"id_token rejected: {e}")
        if claims.get("iss") not in GOOGLE_ISSUERS + (self.discovery().get("issuer"),):
            raise OIDCError("id_token issuer is not Google")
        if not secrets.compare_digest(str(claims.get("nonce") or ""), nonce):
            raise OIDCError("nonce mismatch")
        if not claims.get("email") or claims.get("email_verified") is not True:
            raise OIDCError("Google account email is not verified")
        return claims
