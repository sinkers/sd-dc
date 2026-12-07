"""The published catalogue (catalogue.json from a dcforge-data release, or built by tools/build_db.py; a path or an
https URL) and read-only queries on it. DEPLOY-CONTRACT.md sections 2-4."""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys

from .config import TOOLS_DIR

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from refarch import core  # noqa: E402  (pure generator, stdlib only)
from refarch.remote import load_catalogue_json  # noqa: E402

SUMMARY_KEYS = ("id", "category", "vendor", "model", "platform", "cooling_variant", "form", "status", "ru",
                "weight_kg", "confidence", "public", "lod")


class Catalogue:
    def __init__(self, path, sha256=None, project=None, allow_private=True):
        self.path = str(path)
        self.sha256 = sha256 or None
        self.project = project or None
        self.allow_private = allow_private
        self.load()

    def load(self):
        data, raw = load_catalogue_json(self.path, self.sha256)
        if self.project:
            from refarch.catalogue import apply_project   # needs PyYAML; private deployments only
            apply_project(data, self.project)
        if data.get("public") is False and not self.allow_private:
            raise RuntimeError("catalogue is marked public: false (built with a project overlay); "
                               "set DCFORGE_ALLOW_PRIVATE_CATALOGUE=1 only for a private deployment")
        self.data = data
        self.version = hashlib.sha256(raw).hexdigest()[:12]
        self.built = self.data.get("built")
        self.git_sha = self.data.get("data_ref")
        if not self.git_sha and not self.path.startswith("https://"):
            try:
                self.git_sha = subprocess.run(["git", "-C", str(pathlib.Path(self.path).parent), "rev-parse", "--short",
                                               "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip() or None
            except Exception:
                pass

    def meta(self):
        return {"version": self.version, "built": self.built, "git_sha": self.git_sha,
                "data_ref": self.data.get("data_ref"), "code_ref": self.data.get("code_ref"),
                "public": self.data.get("public", True), "project": self.data.get("project"),
                "schema": self.data.get("schema"), "equipment": len(self.data.get("equipment") or {}),
                "architectures": len(self.data.get("architectures") or {})}

    # queries ----------------------------------------------------------------------------------------------
    def architectures(self):
        out = []
        for aid, a in sorted(self.data["architectures"].items()):
            node = a.get("node") or {}
            out.append({"id": aid, "title": a.get("title"), "publisher": a.get("publisher"),
                        "version": a.get("version"), "date": a.get("date"), "status": a.get("status"),
                        "url": a.get("url"), "default_node": node.get("default_equipment"),
                        "node_options": node.get("options") or [],
                        "su": (self.data.get("su_definitions") or {}).get(aid)})
        return out

    def summary(self, e):
        s = {k: e.get(k) for k in SUMMARY_KEYS}
        g = e.get("gpus") or {}
        s["gpu"] = g.get("model") if isinstance(g, dict) else None
        s["gpus"] = g.get("count") if isinstance(g, dict) else None
        s["cooling"] = (e.get("cooling") or {}).get("method") if isinstance(e.get("cooling"), dict) else None
        return s

    def servers(self, gpu=None, cooling=None, vendor=None, arch=None, equipment=None):
        eq = equipment or self.data["equipment"]
        ok_for_arch = None
        if arch:
            ok_for_arch = {r["equipment"]: r for r in self.compatibility(arch)}
        out = []
        for e in eq.values():
            if not str(e.get("category") or "").startswith("it.gpu_server") and e.get("category") != "it.rack_system":
                continue
            s = self.summary(e)
            if gpu and gpu.lower() not in f"{s.get('platform') or ''} {s.get('gpu') or ''}".lower():
                continue
            if cooling and cooling.lower() not in f"{s.get('cooling_variant') or ''} {s.get('cooling') or ''}".lower():
                continue
            if vendor and vendor.lower() != str(e.get("vendor") or "").lower():
                continue
            if ok_for_arch is not None:
                r = ok_for_arch.get(e["id"])
                if not r:
                    continue
                s["compatibility"] = {"status": r["status"], "reasons": r.get("reasons")}
            out.append(s)
        return sorted(out, key=lambda s: (str(s.get("vendor")), str(s.get("model"))))

    def compatibility(self, arch):
        if arch not in self.data["architectures"]:
            raise KeyError(f"unknown architecture {arch}")
        return [r for r in self.data.get("compatibility") or [] if r["arch"] == arch]

    def search(self, q=None, category=None, vendor=None, equipment=None, limit=100):
        eq = equipment or self.data["equipment"]
        words = [w for w in (q or "").lower().split() if w]
        out = []
        for e in eq.values():
            if category and not str(e.get("category") or "").startswith(category):
                continue
            if vendor and vendor.lower() != str(e.get("vendor") or "").lower():
                continue
            hay = " ".join(str(e.get(k) or "") for k in ("id", "vendor", "model", "category", "platform", "description",
                                                       "form")).lower() + " " + " ".join(e.get("part_numbers") or [])
            if all(w in hay.lower() for w in words):
                out.append(self.summary(e))
            if len(out) >= limit:
                break
        return out
