#!/usr/bin/env python3
"""Apply data/ra-workload.yaml (each RA's own workload wording) to catalogue/architectures/*.yaml (`workload:`) and to
data/comparison.yaml (attribute `workload`). Re-runnable.

Classes are assigned only from words in the RA's quotes: training <- train/training; inference <- inference/
inferencing/serve; inference-agentic <- agentic/agents. Other RA terms (hpc, fine-tuning, reasoning, physical AI,
AI factory) are kept as `ra_terms`. An RA with no statement gets `not stated`. Nothing is inferred.
"""
import pathlib
import re

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

CATMAP = {"nvidia-dgx-superpod-b300-xdr": "sp-b300-xdr", "nvidia-dgx-superpod-b300-spectrum-x": "sp-b300-sx",
          "nvidia-dgx-superpod-b200": "sp-b200", "nvidia-dgx-superpod-gb300": "sp-gb300", "nvidia-dgx-basepod": "basepod",
          "nvidia-enterprise-ra-hgx-b300": "era-hgx-b300", "nvidia-enterprise-ra-gb300-nvl72": "era-nvl72",
          "supermicro-supercluster-b300-72n-lc": "smc-72lc"}
RULES = [("training", r"\btrain(ing|ed)?\b"), ("inference", r"\binferenc(e|ing)\b|\bserve\b"),
         ("inference-agentic", r"\bagentic\b|\bagents\b")]


def classify(r):
    text = " ".join(r.get("quotes") or [])
    if not r.get("stated"):
        return []
    return [c for c, rx in RULES if re.search(rx, text, re.I)]


def entry(r):
    cls = classify(r)
    src = {"url": r.get("url"), "section": r.get("section"), "accessed": str(r.get("accessed"))}
    if not cls:
        return {"classes": [], "basis": "not stated" if not r.get("stated") else
                "stated, but not as training, inference or agentic", "ra_terms": r.get("terms") or [],
                "quotes": r.get("quotes") or [], "src": src, "note": r.get("note") or r.get("checked")}
    return {"classes": cls, "basis": "stated (RA wording)", "ra_terms": r.get("terms") or [],
            "quotes": r.get("quotes") or [], "src": src, **({"note": r["note"]} if r.get("note") else {})}


def main():
    research = {r["id"]: r for r in yaml.safe_load(paths.cat("research", "ra-workload.yaml").read_text())}
    for aid, rid in CATMAP.items():
        p = paths.cat("architectures") / f"{aid}.yaml"
        if not p.exists():
            continue
        s = p.read_text()
        s = re.sub(r"\nworkload:\n(  .*\n|  \n)*", "\n", s)
        w = entry(research[rid])
        s = s.rstrip("\n") + "\n" + yaml.safe_dump({"workload": w}, sort_keys=False, width=120, allow_unicode=True)
        p.write_text(s)
        print(f"{aid:42} {w['classes'] or w['basis']}")
    comp_p = paths.cat("research", "comparison.yaml")
    comp = yaml.safe_load(comp_p.read_text())
    srcs = yaml.safe_load(paths.sources("sources.yaml").read_text())["sources"]
    base = lambda u: (u or "").rsplit("/", 1)[0]
    num = {}
    for x in srcs:
        num[x.get("url")] = x["n"]
        num.setdefault(base(x.get("url")), x["n"])
    cells = {}
    for a in comp["architectures"]:
        r = research.get(a["id"]) or (research.get("ncp") if a["id"] == "ncp" else None)
        if not r or (not r.get("stated") and r.get("checked") == "not checked"):
            cells[a["id"]] = {"v": "not stated in the sources read (not checked for workload)", "s": []}
            continue
        n = num.get(r.get("url")) or num.get(base(r.get("url")))
        cls = classify(r)
        q = (r.get("quotes") or [""])[0]
        if not r.get("stated"):
            v = "not stated" + (f"; tested use cases: \"{q}\"" if q else f" ({r.get('checked')})")
        else:
            v = (", ".join(cls) if cls else "no training/inference/agentic wording") + f": \"{q}\""
        cells[a["id"]] = {"v": v, "s": [n] if n else []}
    comp["attributes"] = [x for x in comp["attributes"] if x["id"] != "workload"]
    i = next(k for k, x in enumerate(comp["attributes"]) if x["id"] == "status") + 1
    comp["attributes"].insert(i, {"group": "Document", "id": "workload",
                                  "label": "Workload (RA's own wording; class only where its words say so)",
                                  "cells": cells})
    head = "".join(l for l in comp_p.read_text().splitlines(True) if l.startswith("#"))
    comp_p.write_text(head + yaml.safe_dump(comp, sort_keys=False, width=140, allow_unicode=True))
    print(f"comparison: workload row for {len(cells)} architectures")


if __name__ == "__main__":
    main()
