"""Read an IndustroML ontology document into site-placement's own ontology structures.

IndustroML (https://github.com/sinkers/industroml) defines the ontology format: a JSON or YAML document with
meta.format "IndustroML-Ontology", a list of classes and a list of relations. This module reads that documented file
format only; it imports nothing from IndustroML. The result is the structure the legacy ontology.json has, so the
engine pairs, checks and costs exactly as before.

  IndustroML                              site-placement
  class id, name                          class key = name (or id)
  class kinds, labels                     items whose catalogue type has that "kind" and carries every label as a tag
  class points                            site points (@name) or fixed objects (#name), whichever the site has
  class min, where, note                  the same
  relation domain                         view
  relation from, to                       class names
  relation routed: false                  no link kind: recorded and checked, not drawn or costed
  relation kind                           link kind in the connections file
  relation from_port, to_port             the same
  relation assign ordinal                 order
  relation type, medium, connector, roles carried, not used by the engine

Not supported here, and rejected rather than ignored: class `containers` and `assets` (a layout has no containers
and names items per layout), and `assign: explicit`.
"""

FORMAT = "IndustroML-Ontology"
_ASSIGN = {"nearest": "nearest", "balanced": "balanced", "ordinal": "order"}
_CARRY = ("service", "size", "note", "confirm", "optional", "from_port", "to_port")


def is_industroml(doc):
    return isinstance(doc, dict) and (doc.get("meta") or {}).get("format") == FORMAT


def _version(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def to_legacy(doc, site=None):
    """IndustroML ontology document -> {"classes": {name: {...}}, "relations": [...]} as in a legacy ontology.json.
    With a site, each point is resolved to a site point or a fixed object; without one, all are kept as points."""
    if not is_industroml(doc):
        raise ValueError(f"not an IndustroML ontology: meta.format is not '{FORMAT}'")
    if _version(doc["meta"].get("version")) < (0, 2):
        raise ValueError(f"IndustroML ontology version {doc['meta'].get('version')}: 0.2 or later is needed")
    site = site or {}
    site_points = set(site.get("points", {}))
    fixed_names = {f["name"] for f in site.get("fixed", [])}
    names, classes = {}, {}
    for c in doc.get("classes") or []:
        name = c.get("name") or c["id"]
        if c["id"] in names or name in classes:
            raise ValueError(f"ontology class '{c['id']}' is defined twice")
        for k in ("containers", "assets"):
            if c.get(k):
                raise ValueError(f"ontology class '{c['id']}': '{k}' selection is not supported by site-placement")
        names[c["id"]] = name
        out = {k: c[k] for k in ("where", "note", "min") if k in c}
        if c.get("kinds") or c.get("labels"):
            out["match"] = [{"kinds": list(c.get("kinds") or []), "labels": list(c.get("labels") or [])}]
        pts, fixed = [], []
        for p in c.get("points") or []:
            (fixed if site and p not in site_points and p in fixed_names else pts).append(p)
        if pts:
            out["points"] = pts
        if fixed:
            out["fixed"] = fixed
        classes[name] = out
    relations = []
    for r in doc.get("relations") or []:
        for end in ("from", "to"):
            if r[end] not in names:
                raise ValueError(f"ontology relation '{r.get('id')}': class '{r[end]}' is not defined")
        how = r.get("assign", "nearest")
        if how not in _ASSIGN:
            raise ValueError(f"ontology relation '{r.get('id')}': assign '{how}' is not supported by site-placement")
        out = {"view": r["domain"], "from": names[r["from"]], "to": names[r["to"]], "multiplicity": r["multiplicity"]}
        out.update({k: r[k] for k in _CARRY if k in r})
        if how != "nearest":
            out["assign"] = _ASSIGN[how]
        if r.get("kind") and r.get("routed", True):
            out["kind"] = r["kind"]
        out["industroml"] = {k: r[k] for k in ("id", "type", "medium", "connector", "from_role", "to_role") if k in r}
        relations.append(out)
    return {"classes": classes, "relations": relations}
