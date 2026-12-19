"""Turn a user's stored overrides into the generator's own request `overrides[]` (TOOLKIT.md section 13.3).

Stream A's core.generate applies `request.overrides[] {target: equipment:<id>.<path> | device:<id>.<path> |
rack:<id>.<path> | rule:<request.path>, value, note, by}` itself and tags every figure it touches `conf: user`, so the
service does not patch the catalogue for those: one implementation of an override, in core. Only architecture
overrides (which core does not take) are applied here, on a copy of the one architecture touched.
"""
from __future__ import annotations

import copy

SCOPES = ("equipment", "device", "rack", "rule", "architecture")
CATALOGUE_SCOPES = ("equipment", "architecture", "rule")    # the scopes a correction can carry


class OverrideError(ValueError):
    pass


def norm_path(path):
    """'electrical.max_system_w' or ['power', 'distribution_factor'] -> list of keys (no key may contain a dot:
    core addresses fields with dotted paths)."""
    if isinstance(path, str):
        parts = [p for p in path.split(".") if p]
    elif isinstance(path, (list, tuple)):
        parts = [str(p) for p in path]
    else:
        parts = []
    if not parts or any(p.startswith("_") or "." in p for p in parts):
        raise OverrideError("path must be a non-empty dotted string or list of keys, not starting with '_'")
    return parts


def get_at(d, parts):
    for k in parts:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def set_at(d, parts, value):
    for k in parts[:-1]:
        if not isinstance(d.get(k), dict):
            d[k] = {}
        d = d[k]
    d[parts[-1]] = value


def provenance(o):
    """The provenance block every overridden value carries in the service."""
    return {"conf": "user", "by": o.get("by"), "when": o.get("when"), "override_id": o.get("id"),
            "note": o.get("note"), "evidence": o.get("evidence")}


def core_override(o):
    """service override -> core request override."""
    path = ".".join(o["path"])
    target = f"rule:{path}" if o["scope"] == "rule" else f"{o['scope']}:{o['target']}.{path}"
    tag = f"override #{o['id']}" if o.get("id") is not None else "inline override"
    note = "; ".join(x for x in (f"{tag} {str(o.get('when') or '')[:10]}".strip(), o.get("note")) if x)
    return {"target": target, "value": o.get("value"), "note": note, "by": o.get("by")}


def apply(request, catalogue, overrides, private_equipment=None):
    """-> (request', catalogue', provenance[]). overrides in precedence order (later wins), each {id, scope, target,
    path (list), value, note, evidence, by, when}. Overrides already in the request keep the lowest precedence."""
    req = copy.deepcopy(request or {})
    cat = catalogue
    if private_equipment:
        cat = dict(catalogue)
        cat["equipment"] = dict(catalogue["equipment"])
        for eid, item in private_equipment.items():
            if eid in catalogue["equipment"]:
                raise OverrideError(f"private equipment id {eid} collides with a catalogue id")
            cat["equipment"][eid] = item
    core_ovs = list(req.get("overrides") or [])
    applied, touched_arch = [], {}
    for o in overrides or []:
        if o["scope"] not in SCOPES:
            raise OverrideError(f"scope must be one of {SCOPES}")
        if o["scope"] == "architecture":
            aid = o["target"]
            if aid not in catalogue["architectures"]:
                raise OverrideError(f"unknown architecture {aid}")
            if aid not in touched_arch:
                if cat is catalogue:
                    cat = dict(catalogue)
                if cat.get("architectures") is catalogue["architectures"]:
                    cat["architectures"] = dict(catalogue["architectures"])
                touched_arch[aid] = cat["architectures"][aid] = copy.deepcopy(catalogue["architectures"][aid])
            set_at(touched_arch[aid], o["path"], o.get("value"))
        else:
            core_ovs.append(core_override(o))
        applied.append({"id": o.get("id"), "scope": o["scope"], "target": o["target"], "path": o["path"],
                        "value": o.get("value"), "provenance": provenance(o)})
    if core_ovs:
        req["overrides"] = core_ovs
    return req, cat, applied
