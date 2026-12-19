"""Copy IndustroML's SVG drawing set into the viewer for the live SLD tab.

    # in industroml: python -m drawings examples/models/rd110_40mw.yaml --sld --svg --out OUT
    python power-sim/tools/build_live_drawings.py OUT/rd110_40mw_svg_map.json

Writes viewer/drawings/<model>/: the sheets' SVGs plus index.json, which lists the sheets
(with the sheet name the live site's assets carry) and the sheets each asset appears on.
"""

import argparse
import json
import shutil
from pathlib import Path

PREFIX = "ELECTRICAL SINGLE LINE DIAGRAM - "
VIEWER = Path(__file__).resolve().parents[1] / "viewer" / "drawings"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("map", type=Path, help="<model>_svg_map.json from IndustroML --svg")
    ap.add_argument("--name", help="folder under viewer/drawings (default: the model's stem)")
    a = ap.parse_args()
    m = json.loads(a.map.read_text())
    out = VIEWER / (a.name or Path(m["model"]).stem)
    out.mkdir(parents=True, exist_ok=True)
    sheets = []
    for s in m["sheets"]:
        shutil.copyfile(a.map.parent / s["svg"], out / s["svg"])
        sheets.append({"file": s["svg"], "number": s["sheet"], "kind": s["kind"], "title": s["title"].removeprefix(PREFIX).capitalize().replace(" kv ", " kV ").replace(" it room", " IT room"),
                       "sheet": s["title"].removeprefix(PREFIX)})
    index = {"model": m["model"], "sha256": m["sha256"], "sheets": sheets, "asset_sheets": m["assets"]}
    (out / "index.json").write_text(json.dumps(index, separators=(",", ":")))
    print(f"{len(sheets)} sheets, {len(m['assets'])} assets -> {out}")


if __name__ == "__main__":
    main()
