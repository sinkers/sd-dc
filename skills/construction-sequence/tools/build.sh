#!/usr/bin/env bash
# Model and plan to a 4D construction view, in one folder you can serve or
# publish.
#
#   build.sh PLAN.yaml [--fcstd MODEL.FCStd] [--show GROUP]... [--explode REGEX]...
#            [--footprint REGEX]...
#            [--skip-export] [--check] [--strict]
#
# --explode exports the parts inside linked components whose label matches
# REGEX one by one (explode_links.py -> <out>/exploded.glb), so a sequence can
# deliver racks and service-run parts individually. List both part tables in
# the plan's model.parts and both GLBs in model.glb.
#
# The checks are a gate: step 3 compiles and checks every mode, and the view
# is only written when no check fails. --check stops after the checks;
# --strict fails on warnings too.
#
# 1. model-review exports the solids    -> <out>/model.glb, model.packed.glb, model.parts.json
# 2. extract_overlays.py the 2D linework -> <out>/overlays.json
# 3. sequence.py compiles the plan, once per mode the plan has tasks for
#                                        -> <out>/plan-refit.json, plan-ground_up.json (+ .md)
# 4. the viewer is copied in             -> <out>/index.html, app.js
#
# <out> is the directory of model.parts in the plan (the first, if a list). Serve it with
#   python3 -m http.server -d <out> 8790
# --footprint writes the top outline of solids whose label matches REGEX into
# overlays.json (hardstands, for logistics.hardstand).
# --show forces a group the saved view hides into both exports (repeatable):
# hidden works layers, or existing items the sequence removes.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FREECADCMD="${FREECADCMD:-/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd}"
MODEL_REVIEW="${MODEL_REVIEW:-$HERE/../../../model-review}"

PLAN="${1:?usage: build.sh PLAN.yaml [--fcstd MODEL] [--show GROUP]... [--skip-export]}"
shift
FCSTD="" SKIP=0 SHOW=() EXPLODE=() FOOT=() CHECK_ONLY=0 STRICT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --fcstd) FCSTD="$2"; shift 2 ;;
    --show) SHOW+=("$2"); shift 2 ;;
    --explode) EXPLODE+=("$2"); shift 2 ;;
    --footprint) FOOT+=("$2"); shift 2 ;;
    --skip-export) SKIP=1; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    --strict) STRICT=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done

BASE="$(cd "$(dirname "$PLAN")" && pwd)"
PARTS_REL="$(python3 -c 'import sys,yaml; p = yaml.safe_load(open(sys.argv[1]))["model"]["parts"]; print(p[0] if isinstance(p, list) else p)' "$PLAN")"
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
  FOOTJSON="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${FOOT[@]+"${FOOT[@]}"}")"
  OVERLAY_ARGS="$(python3 -c 'import json,sys; print(json.dumps({"fcstd": sys.argv[1], "out": sys.argv[2], "model_review": sys.argv[3], "show": json.loads(sys.argv[4]), "footprints": json.loads(sys.argv[5])}))' \
    "$FCSTD" "$OUT/overlays.json" "$MODEL_REVIEW" "$SHOWJSON" "$FOOTJSON")" \
    "$FREECADCMD" "$HERE/extract_overlays.py" 2>&1 | grep -E "wrote|skip" || true
  if [ "${#EXPLODE[@]}" -gt 0 ]; then
    echo "== 2b. linked components, part by part"
    EXPLODE_ARGS="$(python3 -c 'import json,sys; print(json.dumps({"fcstd": sys.argv[1], "out": sys.argv[2], "model_review": sys.argv[3], "links": sys.argv[4:]}))' \
      "$FCSTD" "$OUT/exploded.glb" "$MODEL_REVIEW" "${EXPLODE[@]}")" \
      "$FREECADCMD" "$HERE/explode_links.py" 2>&1 | grep -E "parts|wrote" || true
    if npx --yes gltfpack -v >/dev/null 2>&1; then
      npx --yes gltfpack -i "$OUT/exploded.glb" -o "$OUT/exploded.packed.glb" -cc -kn -ke -vpf
    fi
  fi
fi

echo "== 3. sequence and checks"
status=0
for mode in refit ground_up; do
  rm -f "$OUT/plan-$mode.json" "$OUT/plan-$mode.md"      # never check a stale plan
  rc=0
  python3 "$HERE/sequence.py" "$PLAN" --mode "$mode" --out "$OUT" || rc=$?
  case "$rc" in
    0|1) ;;                                   # compiled; 1 means a check failed
    3) echo "  ($mode: no tasks in this mode)"; continue ;;
    *) status=1; continue ;;                  # the plan itself is wrong
  esac
  if [ -f "$OUT/plan-$mode.json" ]; then
    python3 - "$OUT/plan-$mode.json" "$STRICT" <<'PY' || status=1
import json, sys
plan = json.load(open(sys.argv[1]))
strict = sys.argv[2] == "1"
bad = [c for c in plan["checks"] if c["level"] == "error" or (strict and c["level"] == "warn")]
for c in plan["checks"]:
    print(f"  {c['level']:5s} {c['check']:13s} {c['text']}")
sys.exit(1 if bad else 0)
PY
  fi
done
if [ "$status" -ne 0 ]; then
  echo "checks failed: fix the plan (or the model) and run again; no view written" >&2
  exit 1
fi
[ "$CHECK_ONLY" -eq 1 ] && { echo "checks passed"; exit 0; }

echo "== 4. viewer"
cp "$HERE/viewer/app.js" "$OUT/"
# app.js by its content hash, so a browser or CDN never runs a stale copy
V="$(shasum "$HERE/viewer/app.js" | cut -c1-10)"
sed "s#src=\"app.js\"#src=\"app.js?v=$V\"#" "$HERE/viewer/index.html" > "$OUT/index.html"
echo "serve with: python3 -m http.server -d \"$OUT\" 8790   then open http://127.0.0.1:8790/"
