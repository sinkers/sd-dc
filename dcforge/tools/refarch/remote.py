"""Load a built catalogue.json from a path or an https URL (DEPLOY-CONTRACT.md section 2). Stdlib only."""
import hashlib
import json
import os
import pathlib
import urllib.request


class CatalogueError(RuntimeError):
    pass


def default_catalogue():
    """$DCFORGE_CATALOGUE (or $REFARCH_CATALOGUE), else None."""
    return os.environ.get("DCFORGE_CATALOGUE") or os.environ.get("REFARCH_CATALOGUE") or None


def fetch_bytes(src, cache_dir=None, timeout=60):
    src = str(src)
    if src.startswith("http://"):
        raise CatalogueError("refusing a plain-http catalogue URL; use https")
    if not src.startswith("https://"):
        return pathlib.Path(src).expanduser().read_bytes()
    cache = pathlib.Path(cache_dir or os.environ.get("DCFORGE_CACHE_DIR") or "~/.cache/dcforge").expanduser()
    key = hashlib.sha256(src.encode()).hexdigest()[:16]
    cached = cache / f"catalogue-{key}.json"
    try:
        req = urllib.request.Request(src, headers={"User-Agent": "dcforge-catalogue-fetch"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        cache.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(raw)
        return raw
    except Exception as ex:
        if cached.exists():
            return cached.read_bytes()
        raise CatalogueError(f"could not fetch {src}: {ex}") from ex


def load_catalogue_json(src, sha256=None, cache_dir=None):
    """-> (catalogue dict, raw bytes). sha256 (or $DCFORGE_CATALOGUE_SHA256) pins the content."""
    raw = fetch_bytes(src, cache_dir)
    pin = sha256 or os.environ.get("DCFORGE_CATALOGUE_SHA256")
    if pin and hashlib.sha256(raw).hexdigest() != pin.lower():
        raise CatalogueError(f"catalogue {src} does not match DCFORGE_CATALOGUE_SHA256")
    return json.loads(raw), raw
