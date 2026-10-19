#!/usr/bin/env bash
# Model and plan to a 4D construction view, in one folder you can serve or
# publish.
#
#   build.sh PLAN.yaml [--fcstd MODEL.FCStd] [--show GROUP]... [--skip-export]
#
# 1. model-review exports the solids    -> <out>/model.glb, model.packed.glb, model.parts.json
# 2. extract_overlays.py the 2D linework -> <out>/overlays.json
# 3. sequence.py compiles the plan, once per mode the plan has tasks for
#                                        -> <out>/plan-refit.json, plan-ground_up.json (+ .md)
# 4. the viewer is copied in             -> <out>/index.html, app.js
#
# <out> is the directory of model.parts in the plan. Serve it with
#   python3 -m http.server -d <out> 8790
# --show forces a group the saved view hides into both exports (repeatable):
# hidden works layers, or existing items the sequence removes.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FREECADCMD="${FREECADCMD:-/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd}"
MODEL_REVIEW="${MODEL_REVIEW:-$HERE/../../../model-review}"

PLAN="${1:?usage: build.sh PLAN.yaml [--fcstd MODEL] [--show GROUP]... [--skip-export]}"
shift
FCSTD="" SKIP=0 SHOW=()
while [ $# -gt 0 ]; do
  case "$1" in
    --fcstd) FCSTD="$2"; shift 2 ;;
    --show) SHOW+=("$2"); shift 2 ;;
    --skip-export) SKIP=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done

BASE="$(cd "$(dirname "$PLAN")" && pwd)"
PARTS_REL="$(python3 -c 'import sys,yaml; print(yaml.safe_load(open(sys.argv[1]))["model"]["parts"])' "$PLAN")"
OUT="$(cd "$BASE" && mkdir -p "$(dirname "$PARTS_REL")" && cd "$(dirname "$PARTS_REL")" && pwd)"

if [ "$SKIP" -eq 0 ]; then
  [ -n "$FCSTD" ] || { echo "--fcstd is required unless --skip-export" >&2; exit 2; }
  [ -x "$MODEL_REVIEW/export.sh" ] || { echo "model-review not found at $MODEL_REVIEW (set MODEL_REVIEW)" >&2; exit 2; }
  SHOWARGS=()
  for g in "${SHOW[@]+"${SHOW[@]}"}"; do SHOWARGS+=(--show "$g"); done
  echo "== 1. solids (model-review)"
  "$MODEL_REVIEW/export.sh" --fcstd "$FCSTD" --out "$OUT/model.glb" "${SHOWARGS[@]+"${SHOWARGS[@]}"}"
  echo "== 2. linework"
  SHOWJSON="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${SHOW[@]+"${SHOW[@]}"}")"
  OVERLAY_ARGS="$(python3 -c 'import json,sys; print(json.dumps({"fcstd": sys.argv[1], "out": sys.argv[2], "model_review": sys.argv[3], "show": json.loads(sys.argv[4])}))' \
    "$FCSTD" "$OUT/overlays.json" "$MODEL_REVIEW" "$SHOWJSON")" \
    "$FREECADCMD" "$HERE/extract_overlays.py" 2>&1 | grep -E "wrote|skip" || true
fi

echo "== 3. sequence"
status=0
for mode in refit ground_up; do
  python3 "$HERE/sequence.py" "$PLAN" --mode "$mode" --out "$OUT" || status=$?
done
echo "== 4. viewer"
cp "$HERE/viewer/index.html" "$HERE/viewer/app.js" "$OUT/"
echo "serve with: python3 -m http.server -d \"$OUT\" 8790   then open http://127.0.0.1:8790/"
exit "$status"
