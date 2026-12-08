"""Settings from the environment (TOOLKIT.md section 13.2, 13.6).

Secrets (Google client id and secret, session key, GH_TOKEN, the database URL) are read here once and kept in memory.
Nothing in this module prints or logs a value; `Settings.describe()` reports only whether each secret is set.
"""
from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass, field
from urllib.parse import urlparse

SERVICE_DIR = pathlib.Path(__file__).resolve().parent.parent
CODE_ROOT = SERVICE_DIR.parent             # dcforge/ (code only; data comes from DCFORGE_CATALOGUE / dcforge-data)
REFARCH_ROOT = CODE_ROOT                   # older name
TOOLS_DIR = CODE_ROOT / "tools"
DATA_REPO = "sinkers/dcforge-data"

GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
GOOGLE_DISCOVERY = "https://accounts.google.com/.well-known/openid-configuration"


class ConfigError(RuntimeError):
    pass


def _list(v):
    return [x.strip().lower() for x in (v or "").split(",") if x.strip()]


def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


class _Env:
    """Reads DCFORGE_<X> first, then the older REFARCH_<X> (callers ask for the REFARCH_ name)."""

    def __init__(self, raw):
        self.raw = raw

    def get(self, name, default=None):
        if name.startswith("REFARCH_"):
            v = self.raw.get("DCFORGE_" + name[len("REFARCH_"):])
            if v is not None:
                return v
        return self.raw.get(name, default)


@dataclass
class Settings:
    mode: str = "dev"                                  # dev | prod
    public_url: str = "http://localhost:8790"
    database_url: str = ""
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    google_discovery_url: str = GOOGLE_DISCOVERY
    session_key: str = field(default="", repr=False)
    session_days: int = 14
    allowed_domains: list = field(default_factory=list)
    bootstrap_admins: list = field(default_factory=list)
    allow_self_review: bool = False
    catalogue_path: str = str(CODE_ROOT / "db" / "catalogue.json")   # path or https URL (DEPLOY-CONTRACT.md)
    catalogue_sha256: str = ""
    project_dir: str = ""                              # optional private overlay merged at load
    allow_private_catalogue: bool = False
    viewer_dir: str = ""
    data_repo: str = DATA_REPO                         # GitHub repo approved corrections are proposed to
    github_api: str = "https://api.github.com"         # REST apply path (used when git_repo is not set)
    git_repo: str = ""                                 # a local clone of data_repo the service may write branches in
    git_subdir: str = ""
    git_base: str = "main"
    git_remote: str = "origin"
    apply_mode: str = "pr"                             # pr | commit | off
    gh_bin: str = "gh"
    gh_token: str = field(default="", repr=False)
    usage_retention_days: int = 400
    audit_retention_days: int = 0                      # 0 = keep forever

    @property
    def dev(self):
        return self.mode == "dev"

    @property
    def cookie_secure(self):
        return not self.dev or self.public_url.startswith("https://")

    @classmethod
    def from_env(cls, env=None):
        raw = os.environ if env is None else env
        e = _Env(raw)
        s = cls(
            mode=(e.get("REFARCH_MODE") or "dev").lower(),
            public_url=(e.get("REFARCH_PUBLIC_URL") or "http://localhost:8790").rstrip("/"),
            database_url=e.get("REFARCH_DATABASE_URL") or "",
            google_client_id=e.get("REFARCH_GOOGLE_CLIENT_ID") or "",
            google_client_secret=e.get("REFARCH_GOOGLE_CLIENT_SECRET") or "",
            google_discovery_url=e.get("REFARCH_GOOGLE_DISCOVERY_URL") or GOOGLE_DISCOVERY,
            session_key=e.get("REFARCH_SESSION_KEY") or "",
            session_days=_int(e.get("REFARCH_SESSION_DAYS"), 14),
            allowed_domains=_list(e.get("REFARCH_ALLOWED_DOMAINS")),
            bootstrap_admins=_list(e.get("REFARCH_BOOTSTRAP_ADMINS")),
            allow_self_review=(e.get("REFARCH_ALLOW_SELF_REVIEW") or "") in ("1", "true", "yes"),
            catalogue_path=e.get("REFARCH_CATALOGUE") or str(CODE_ROOT / "db" / "catalogue.json"),
            catalogue_sha256=e.get("REFARCH_CATALOGUE_SHA256") or "",
            project_dir=e.get("REFARCH_PROJECT") or "",
            allow_private_catalogue=(e.get("REFARCH_ALLOW_PRIVATE_CATALOGUE") or "") in ("1", "true", "yes"),
            viewer_dir=e.get("REFARCH_VIEWER_DIR") or "",
            data_repo=e.get("REFARCH_DATA_REPO") or DATA_REPO,
            github_api=e.get("REFARCH_GITHUB_API") or "https://api.github.com",
            git_repo=e.get("REFARCH_GIT_REPO") or "",
            git_subdir=e.get("REFARCH_GIT_SUBDIR", ""),
            git_base=e.get("REFARCH_GIT_BASE") or "main",
            git_remote=e.get("REFARCH_GIT_REMOTE") or "origin",
            apply_mode=(e.get("REFARCH_APPLY_MODE") or "pr").lower(),
            gh_bin=e.get("REFARCH_GH_BIN") or "gh",
            gh_token=e.get("GH_TOKEN") or "",
            usage_retention_days=_int(e.get("REFARCH_USAGE_RETENTION_DAYS"), 400),
            audit_retention_days=_int(e.get("REFARCH_AUDIT_RETENTION_DAYS"), 0),
        )
        if not s.database_url:
            if s.mode == "prod":
                raise ConfigError("DCFORGE_DATABASE_URL is required in prod mode (Postgres)")
            s.database_url = "sqlite:///" + str(SERVICE_DIR / "dev.sqlite")
        if s.dev and not s.session_key:
            # dev only: a per-process key, so dev sessions die with the process
            s.session_key = os.urandom(32).hex()
        s.validate()
        return s

    def validate(self):
        if self.mode not in ("dev", "prod"):
            raise ConfigError("DCFORGE_MODE must be dev or prod")
        if self.apply_mode not in ("pr", "commit", "off"):
            raise ConfigError("DCFORGE_APPLY_MODE must be pr, commit or off")
        host = (urlparse(self.public_url).hostname or "").lower()
        if self.dev:
            if host not in ("localhost", "127.0.0.1", "testserver") or self.public_url.startswith("https://"):
                raise ConfigError("dev mode (fake login) refuses to run on a public URL; set DCFORGE_MODE=prod")
            return
        missing = [n for n, v in (("DCFORGE_GOOGLE_CLIENT_ID", self.google_client_id),
                                  ("DCFORGE_GOOGLE_CLIENT_SECRET", self.google_client_secret),
                                  ("DCFORGE_SESSION_KEY", self.session_key)) if not v]
        if missing:
            raise ConfigError("prod mode needs " + ", ".join(missing))
        if len(self.session_key) < 32:
            raise ConfigError("DCFORGE_SESSION_KEY must be at least 32 characters")
        if not self.public_url.startswith("https://"):
            raise ConfigError("prod mode needs an https:// DCFORGE_PUBLIC_URL")

    def describe(self):
        """Non-secret summary for /api/meta and start-up logs."""
        return {
            "mode": self.mode, "public_url": self.public_url,
            "database": self.database_url.split(":", 1)[0].split("+")[0],
            "google_client_id_set": bool(self.google_client_id), "session_key_set": bool(self.session_key),
            "allowed_domains": self.allowed_domains, "apply_mode": self.apply_mode,
            "data_repo": self.data_repo, "git_repo_set": bool(self.git_repo), "project_overlay": bool(self.project_dir), "gh_token_set": bool(self.gh_token),
            "usage_retention_days": self.usage_retention_days,
        }
