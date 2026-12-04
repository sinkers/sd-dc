#!/usr/bin/env bash
# Serve the review viewer. The GLB is fetched with XHR, so file:// will not work
# - it needs an origin.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-8771}"
if ! ls "$HERE"/model/*.packed.glb >/dev/null 2>&1; then
  echo "no model yet: run ../export.sh, or copy an export into model/" >&2
  exit 1
fi
[ -f "$HERE/model/model.packed.glb" ] || \
  echo "note: no model/model.packed.glb; open with ?model=<name> for <name>.packed.glb" >&2
echo "model review -> http://127.0.0.1:$PORT/"
exec python3 -m http.server "$PORT" --directory "$HERE" --bind 127.0.0.1
