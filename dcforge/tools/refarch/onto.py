"""Ontology helpers shared by tools/check_ontology.py and tools/to_industroml.py (standard library only).

labels(layout)            {device id: set of class labels} (the labels the ontology classes select on)
check(layout, onto, ov)   rows per class and relation: members, connections, problems
"""
from collections import Counter, defaultdict

KIND_OF = {"data": "data_link", "nvlink": "data_link", "power": "cable", "pipe": "pipe"}

from .core import ontology_labels as labels, ROLE_LABEL  # noqa: E402,F401  (one rule set, in the core)


def members(layout, lab, cls):
    want = set(cls.get("labels") or [])
    return [d["id"] for d in layout["devices"] if want and want <= lab[d["id"]]]


def _port_ok(spec, port):
    if not spec:
        return True
    import re
    rx = "^" + re.escape(spec).replace(r"\{n\}", r"\d+").replace(r"\{other\}", ".+") + "$"
    return re.match(rx, port or "") is not None


def check(layout, onto, overlay=None):
    """Every cable is matched to the relations whose classes and type fit; returns (rows, unmatched cables)."""
    ov = overlay or {}
    lab = labels(layout)
    dev = {d["id"]: d for d in layout["devices"]}
    pos = {r["id"]: (r.get("position") or {}).get("row") for r in layout["racks"]}
    row_of = lambda d: d.get("row") or pos.get(d.get("rack"))
    ext = ((onto.get("meta") or {}).get("sddc") or {}).get("relations") or {}
    cls = {c["id"]: c for c in onto["classes"]}
    mem = {cid: members(layout, lab, c) for cid, c in cls.items()}
    rows = []
    for cid in ov.get("classes_required") or []:
        rows.append({"item": f"class {cid}", "kind": "class", "members": len(mem[cid]),
                     "problems": [] if mem[cid] else [f"no {cls[cid].get('name', cid)} in the layout"]})
    matched = set()
    ovr = ov.get("relations") or {}
    for r in onto["relations"]:
        A, B = set(mem[r["from"]]), set(mem[r["to"]])
        rid = r["id"]
        x = ext.get(rid) or {}
        o = ovr.get(rid) or {}
        conns = []
        for c in layout["cables"]:
            if r.get("type") and KIND_OF.get(c["kind"]) != r["type"]:
                continue
            for a, ap, b, bp in ((c["a"], c["a_port"], c["b"], c["b_port"]), (c["b"], c["b_port"], c["a"], c["a_port"])):
                if a in A and b in B and _port_ok(r.get("from_port"), ap) and _port_ok(r.get("to_port"), bp):
                    conns.append((a, b, c))
                    break
        probs = []
        na = Counter(a for a, _, _ in conns)
        nb = Counter(b for _, b, _ in conns)
        pa = defaultdict(set)
        pb = defaultdict(set)
        for a, b, c in conns:
            matched.add(c["id"])
            pa[a].add(b)
            pb[b].add(a)
            same = x.get("same")
            if same == "rack" and dev[a].get("rack") != dev[b].get("rack"):
                probs.append(f"{c['id']} {a} -> {b}: not in the same rack")
            if same == "row" and row_of(dev[a]) != row_of(dev[b]):
                probs.append(f"{c['id']} {a} -> {b}: not in the same row")
        mult = r["multiplicity"]
        if mult[2] == "1":
            probs += [f"{a} has {len(s)} {cls[r['to']].get('name')} (multiplicity {mult})" for a, s in pa.items() if len(s) > 1]
        if mult[0] == "1":
            probs += [f"{b} has {len(s)} {cls[r['from']].get('name')} (multiplicity {mult})" for b, s in pb.items() if len(s) > 1]
        required = not r.get("optional") or o.get("required")
        if required and A and not B:
            probs.append(f"no {cls[r['to']].get('name')} for {len(A)} {cls[r['from']].get('name')}")
        elif required:
            probs += [f"{a} has no {cls[r['to']].get('name')}" for a in sorted(A) if not na[a]]
        if o.get("per_from") is not None:
            probs += [f"{a}: {na[a]} {rid} connections, overlay expects {o['per_from']}" for a in sorted(A)
                      if na[a] != o["per_from"] and (na[a] or required)]
        if o.get("per_to") is not None:
            probs += [f"{b}: {nb[b]} {rid} connections, overlay expects {o['per_to']}" for b in sorted(B)
                      if nb[b] != o["per_to"] and (nb[b] or required)]
        rows.append({"item": rid, "kind": "relation", "domain": r["domain"], "multiplicity": mult,
                     "from": r["from"], "to": r["to"], "from_members": len(A), "to_members": len(B),
                     "connections": len(conns), "required": bool(required), "problems": probs})
    unmatched = [c for c in layout["cables"] if c["id"] not in matched]
    return rows, unmatched
