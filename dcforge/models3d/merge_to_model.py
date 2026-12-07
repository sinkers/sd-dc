#!/usr/bin/env python3
"""Write the positioned faces of built 3D models back into their equipment model files (TOOLKIT.md section 1:
stream C may add `faces` features with method and tolerance; no other fact is touched).

    ~/.venvs/xl/bin/python equipment/models3d/merge_to_model.py [ids...] [--dry-run]

For each model with a resolved.json and a model file under equipment/models/: faces.<face>.method / tol_mm /
figure / zones / features are replaced from the resolved spec (feature ids = GLB node `feat:<face>:<id>`), and
`inventory` and every other key of the face are kept. Only the top-level `faces:` block of the file is rewritten
(text splice), so the rest of the file keeps its formatting; the file is re-read immediately before writing.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
import spec as _S  # noqa: E402
REFARCH = Path(_S.REFARCH)   # data root
DATA = Path(_S.M3D)
KEEP = ("id", "kind", "label", "x_mm", "y_mm", "w_mm", "h_mm", "shape", "z_mm", "orientation", "orient", "connector",
        "colour", "port", "callout", "tol_mm", "conf", "note", "psu_slot", "on_ear", "size_note")


def splice(text, new_block):
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if re.match(r"^faces:", l)), None)
    if start is None:
        return text.rstrip("\n") + "\n" + new_block
    end = next((j for j in range(start + 1, len(lines)) if re.match(r"^[A-Za-z_]", lines[j])), len(lines))
    return "".join(lines[:start]) + new_block + "".join(lines[end:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    dirs = [DATA / i for i in a.ids] if a.ids else sorted(p.parent for p in DATA.glob("*/resolved.json"))
    for d in dirs:
        R = json.load(open(d / "resolved.json"))
        mf = R.get("model_file")
        if not mf or not mf.startswith("catalogue/models/") or R.get("assembly"):
            continue
        path = REFARCH / mf
        text = path.read_text()
        doc = yaml.safe_load(text)
        faces = doc.get("faces") or {}
        mkeys = {x.get("key") for x in doc.get("sources") or []}
        n = 0
        for fname, fc in R["faces"].items():
            if not fc["features"] and not fc["zones"]:
                continue
            tgt = faces.setdefault(fname, {})
            for k in ("method", "tol_mm", "figure"):
                if fc.get(k) is not None:
                    tgt[k] = fc[k]
            fig = tgt.get("figure")
            if isinstance(fig, dict) and fig.get("src") and fig["src"] not in mkeys:
                # source known to the 3D spec only: carry it inline (top-level sources are stream A's facts)
                s = next((x for x in R.get("sources") or [] if x.get("key") == fig["src"]), {"key": fig["src"]})
                fig = dict(fig)
                fig.pop("src")
                fig["source"] = {k: s.get(k) for k in ("key", "title", "url", "date", "accessed", "kind") if s.get(k)}
                tgt["figure"] = fig
            tgt["src_3d"] = R["spec"]
            tgt["zones"] = fc["zones"]
            tgt["features"] = [{k: f[k] for k in KEEP if f.get(k) is not None} for f in fc["features"]]
            n += len(fc["features"])
        block = yaml.safe_dump({"faces": faces}, sort_keys=False, width=140, allow_unicode=True)
        if a.dry_run:
            print(f"{path.relative_to(REFARCH)}: would write {n} features")
            continue
        text = path.read_text()          # re-read just before writing
        path.write_text(splice(text, block))
        yaml.safe_load(path.read_text())  # still valid YAML
        print(f"{path.relative_to(REFARCH)}: {n} features")


if __name__ == "__main__":
    sys.exit(main())
