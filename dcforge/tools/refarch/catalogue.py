"""Build the generator's catalogue dict from the YAML sources (needs PyYAML).

Paths are relative to the data root (a dcforge-data checkout; see paths.py and DEPLOY-CONTRACT.md):
    equipment     catalogue/equipment/*.yaml (lean 0.1 seed) overlaid by catalogue/models/**/*.yaml (equipment@0.2),
                  facts unwrapped; item["_prov"] = {dotted.path: {conf, src, note}} for every wrapped fact outside
                  lists, plus {section + ".": {conf, src}} for section defaults
    seed          catalogue/equipment/*.yaml alone
    architectures catalogue/architectures/*.yaml
A private project overlay (--project / $DCFORGE_PROJECT) is merged by apply_project(); the result is marked
public: false and must not be published.
"""
import datetime
import pathlib
import subprocess

import yaml

from . import paths

FACT_KEYS = {"v", "src", "conf", "note", "tol"}


def is_fact(x):
    return isinstance(x, dict) and "v" in x and set(x) <= FACT_KEYS


def unwrap(x, prov=None, path=""):
    if is_fact(x):
        if prov is not None:
            prov[path] = {k: x[k] for k in ("conf", "src", "note") if x.get(k) is not None}
        return unwrap(x["v"])
    if isinstance(x, dict):
        if prov is not None and path and "." not in path and ("src" in x or "conf" in x):
            src = x.get("src")
            prov[path + "."] = {"conf": x.get("conf"), "src": src if isinstance(src, list) else ([src] if src else [])}
        return {k: unwrap(v, prov, f"{path}.{k}" if path else str(k)) for k, v in x.items()}
    if isinstance(x, list):
        return [unwrap(v) for v in x]
    return x


def _jsonable(x):
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_jsonable(v) for v in x]
    if isinstance(x, (datetime.date, datetime.datetime)):
        return x.isoformat()
    return x


def _seed_file(p):
    d = yaml.safe_load(p.read_text())
    d["_file"] = paths.rel(p)
    return _jsonable(d)


def _model_file(p):
    raw = yaml.safe_load(p.read_text()) or {}
    prov = {}
    d = unwrap(raw, prov)
    if not d.get("id"):
        return None
    d["_prov"] = prov
    d["_file"] = paths.rel(p)
    return _jsonable(d)


def load_seed():
    seed = {}
    for p in sorted(paths.cat("equipment").glob("*.yaml")):
        d = _seed_file(p)
        seed[d["id"]] = d
    return seed


def load_models():
    out = {}
    for p in sorted(paths.cat("models").rglob("*.yaml")):
        if p.name.startswith("_"):
            continue
        d = _model_file(p)
        if d:  # items with an unpublished RU are kept (the generator draws them 1U where it must)
            out[d["id"]] = d
    return out


def load_equipment():
    """Equipment by id: seed items, then equipment@0.2 models (which win on the same id)."""
    return {**load_seed(), **load_models()}


def load_architectures():
    out = {}
    for p in sorted(paths.cat("architectures").glob("*.yaml")):
        d = yaml.safe_load(p.read_text())
        d["_file"] = paths.rel(p)
        out[d["id"]] = _jsonable(d)
    return out


def load_software():
    sw = paths.cat("software")
    if not (sw / "layers.yaml").exists():
        return {}
    tools = {}
    for p in sorted((sw / "tools").glob("*.yaml")):
        d = yaml.safe_load(p.read_text())
        tools[d["id"]] = _jsonable(d)
    out = {"layers": _jsonable(yaml.safe_load((sw / "layers.yaml").read_text())["layers"]), "tools": tools}
    for key, fn in (("sizing", "sizing.yaml"), ("virtualisation", "virtualisation.yaml"), ("mgmt_servers", "mgmt-servers.yaml")):
        if (sw / fn).exists():
            out[key] = _jsonable(yaml.safe_load((sw / fn).read_text()))
    return out


def _strip_private(x):
    """Drop entries marked public: false (the public catalogue stays clean; overlays add private entries back)."""
    if isinstance(x, dict):
        if x.get("public") is False:
            return None
        out = {}
        for k, v in x.items():
            v2 = _strip_private(v)
            if v2 is not None or v is None:
                out[k] = v2
        return out
    if isinstance(x, list):
        return [y for y in (_strip_private(v) for v in x) if y is not None]
    return x


def load_storage_sizing():
    p = paths.cat("rules", "storage-sizing.yaml")
    return _jsonable(_strip_private(yaml.safe_load(p.read_text()))) if p.exists() else {}


def load_cabling_rules():
    """catalogue/rules/cabling.yaml (stream E) as the rules dict cabling.optimise() takes; {} when absent (it falls back to
    cabling.DEFAULT_RULES)."""
    p = paths.cat("rules", "cabling.yaml")
    if not p.exists():
        return {}
    from .cabling import rules_section
    return _jsonable(rules_section(yaml.safe_load(p.read_text())))


def load_catalogue(with_compat=True, project=None):
    seed, models = load_seed(), load_models()
    cat = {
        "schema": "sd-dc/refarch-catalogue@0.1",
        "built": datetime.date.today().isoformat(),
        "equipment": {**seed, **models},
        "seed": seed,
        "architectures": load_architectures(),
        "software": load_software(),
        "cabling_rules": load_cabling_rules(),
        "storage_sizing": load_storage_sizing(),
        "thermal_config": _jsonable(yaml.safe_load(paths.cat("rules", "thermal.yaml").read_text()))
        if paths.cat("rules", "thermal.yaml").exists() else {},
        "public": True,
        "data_ref": _git_ref(paths.data_root()),
        "code_ref": _git_ref(paths.CODE_ROOT),
    }
    if project is None:
        project = paths.project_root()
    if project:
        apply_project(cat, project)
    for x in ((cat.get("software") or {}).get("mgmt_servers") or {}).get("servers") or []:
        if x["id"] in cat["equipment"]:
            continue
        psu = (x.get("psu") or [{}])[0]
        red = str(psu.get("redundancy") or "")
        cat["equipment"][x["id"]] = {
            "id": x["id"], "category": "it.server.management", "vendor": x.get("vendor"), "model": x.get("model"),
            "ru": x.get("ru") or 1, "mount": "rack", "weight_kg": x.get("weight_kg"), "depth_mm": x.get("depth_mm"),
            "power": {"psu": {"count": 2, "rating_w": psu.get("w"), "redundancy": "1+1" if "1+1" in red else red or None},
                      "basis": "catalogue/software/mgmt-servers.yaml PSU entry"},
            "cooling": {"method": "air"}, "ports": [{"group": "bmc", "count": 1, "speed_gbps": 1, "connector": "RJ45",
                                                      "fabric_role": "oob"}],
            "compute": {"cores_max_total": x.get("cores_max_total"), "ram_gb_64gb_dimms": x.get("ram_gb_64gb_dimms")},
            "confidence": x.get("conf") or "published", "sources": x.get("sources") or [],
            "_prov": {"weight_kg": {"conf": x.get("conf") or "published", "src": ["mgmt-servers.yaml"]},
                      "power.psu.rating_w": {"conf": x.get("conf") or "published", "src": ["mgmt-servers.yaml"]}},
            "_file": "catalogue/software/mgmt-servers.yaml", "_synthesised": True}
    from .core import su_definition
    cat["su_definitions"] = {aid: su_definition(a) for aid, a in cat["architectures"].items()}
    if with_compat:
        from .core import compatibility
        cat["compatibility"] = compatibility(cat)
    return cat


def _git_ref(path):
    try:
        r = subprocess.run(["git", "-C", str(path), "describe", "--tags", "--always", "--dirty"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None
    except Exception:
        return None


def deep_merge(base, over):
    if not isinstance(base, dict) or not isinstance(over, dict):
        return over
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(base.get(k), v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _yaml_or_empty(p):
    return _jsonable(yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


def apply_project(cat, project):
    """Merge a private project overlay into a catalogue dict, in place (DEPLOY-CONTRACT.md section 3).

    equipment/**/*.yaml (lean seed or equipment@0.2; same id = overlay wins), architectures/*.yaml,
    thermal.yaml and storage-sizing.yaml (deep-merged), defaults.yaml (cat["project_defaults"])."""
    root = pathlib.Path(project)
    for p in sorted((root / "equipment").rglob("*.yaml")) if (root / "equipment").is_dir() else []:
        raw = yaml.safe_load(p.read_text()) or {}
        d = _model_file(p) if raw.get("schema", "").startswith("sd-dc/equipment@") else _seed_file(p)
        if d:
            d["_project"] = True
            d["_file"] = "project:" + str(p.relative_to(root))
            if raw.get("schema"):
                cat["equipment"][d["id"]] = d
            else:   # lean item: joins the seed library; replaces an equipment entry only if that is a seed item too
                cat["seed"][d["id"]] = d
                cur = cat["equipment"].get(d["id"])
                if cur is None or "_prov" not in cur:
                    cat["equipment"][d["id"]] = d
    for p in sorted((root / "architectures").glob("*.yaml")) if (root / "architectures").is_dir() else []:
        d = _jsonable(yaml.safe_load(p.read_text()))
        d["_file"] = "project:" + str(p.relative_to(root))
        d["_project"] = True
        cat["architectures"][d["id"]] = d
    cat["thermal_config"] = deep_merge(cat.get("thermal_config") or {}, _yaml_or_empty(root / "thermal.yaml"))
    cat["storage_sizing"] = deep_merge(cat.get("storage_sizing") or {}, _yaml_or_empty(root / "storage-sizing.yaml"))
    cat["project_defaults"] = _yaml_or_empty(root / "defaults.yaml")
    cat["project"] = root.name
    cat["public"] = False
    return cat


def load_project(path):
    """A project's rack templates: <dir>/templates.yaml (or the file itself)."""
    p = pathlib.Path(path)
    if p.is_dir():
        p = p / "templates.yaml"
    return _jsonable(yaml.safe_load(p.read_text()))
