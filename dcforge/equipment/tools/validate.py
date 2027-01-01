#!/usr/bin/env python3
"""Validate every model file: python3 equipment/tools/validate.py [<data>/catalogue/models]  -> one line per file,
exit 1 on errors. Default: the models of the dcforge-data checkout ($DCFORGE_DATA)."""
import sys
from pathlib import Path

from schema import load, load_categories, validate, lod_reached

if len(sys.argv) > 1:
    root = Path(sys.argv[1])
else:
    import _data
    root = _data.models()
categories = load_categories(root)
if categories is None:
    print("note: no schema/<version>/categories.yaml in this data checkout; category list not checked")
bad = 0
for p in sorted(root.rglob("*.yaml")):
    if p.name.startswith("_"):
        continue
    try:
        d = load(p)
        e, w = validate(d, str(p), categories)
    except Exception as ex:  # YAML error
        e, w, d = [f"parse: {ex}"], [], {}
    bad += bool(e)
    print(f"{'ERR ' if e else 'ok  '} LOD {lod_reached(d) if not e else '-':>3}  {p.relative_to(root)}"
          + (f"  {e}" if e else "") + (f"  warn={len(w)}" if w else ""))
sys.exit(1 if bad else 0)
