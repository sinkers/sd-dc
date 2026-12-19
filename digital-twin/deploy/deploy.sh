#!/usr/bin/env bash
# Push the current working tree to the running instance and restart the service.
#
# Deploys are an rsync and a systemctl restart: the app is pure Python, so there
# is nothing to build. Connections drop on restart; the viewer reconnects by
# itself and gets a freshly settled hall.
#
# Site data is not in this repo. A hall directory (hall.json + export + optional
# params and viewer geometry; see rom/dthall/topology.py) is shipped from the
# site config checkout:
#
#   DTHALL_HALLS_SRC   directory whose sub-directories are hall directories;
#                      each is synced to $APP_DIR/halls/<name>/ on the host
#   DTHALL_HALL        which hall the service runs (name under halls/)
#
# Both are written into a systemd drop-in, so the unit provision.sh wrote does
# not have to change. With neither set the service runs the packaged synthetic
# example hall.
#
#   DEPLOY_ENV=/path/to/site/deploy.env ./deploy/deploy.sh
set -euo pipefail

# Site settings come from the environment, or from a private env file named by
# DEPLOY_ENV (kept out of this repo, e.g. in a site config repo). Nothing here
# defaults to a real host or domain.
if [ -n "${DEPLOY_ENV:-}" ]; then
  [ -f "$DEPLOY_ENV" ] || { echo "DEPLOY_ENV=$DEPLOY_ENV not found" >&2; exit 1; }
  set -a; . "$DEPLOY_ENV"; set +a
fi
REGION="${REGION:?set REGION, or DEPLOY_ENV=<site env file>}"
NAME="${NAME:?set NAME (the instance Name tag), or DEPLOY_ENV=<site env file>}"
APP_DIR="${APP_DIR:-/opt/dthall}"
if [ -z "${KEYFILE:-}" ]; then
  KEYNAME="${KEYNAME:?set KEYFILE or KEYNAME, or DEPLOY_ENV=<site env file>}"
  KEYFILE="$HOME/.ssh/$KEYNAME.pem"
fi
HERE="$(cd "$(dirname "$0")/.." && pwd)"

log() { printf '[deploy] %s\n' "$*"; }

IP="${IP:-$(aws --region "$REGION" ec2 describe-instances \
  --filters Name=tag:Name,Values="$NAME" Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)}"
[ -n "$IP" ] && [ "$IP" != "None" ] || { echo "[deploy] no running instance named $NAME" >&2; exit 1; }
DOMAIN="${DOMAIN:?set DOMAIN, or DEPLOY_ENV=<site env file>}"
log "target $IP ($DOMAIN)"

SSH=(ssh -i "$KEYFILE" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
     -o LogLevel=ERROR ubuntu@"$IP")

# Shipping site halls without naming one would leave the service on whatever the
# unit already says (or the synthetic example). Make that an explicit choice, and
# show what the live service is running now so the choice is informed.
if [ -n "${DTHALL_HALLS_SRC:-}" ] && [ -z "${DTHALL_HALL:-}" ]; then
  live=$(curl -fsS --max-time 10 "https://$DOMAIN/healthz" 2>/dev/null || echo "unreachable")
  echo "[deploy] DTHALL_HALLS_SRC is set but DTHALL_HALL is not. Live /healthz: $live" >&2
  echo "[deploy] set DTHALL_HALL to the hall to run (a directory name under DTHALL_HALLS_SRC)" >&2
  exit 1
fi

# The viewer's geometry belongs to the hall. Refuse to deploy a hall that has
# none, so a fresh clone cannot publish a viewer that fails to load.
if [ -n "${DTHALL_HALL:-}" ]; then
  [ -n "${DTHALL_HALLS_SRC:-}" ] && [ -f "$DTHALL_HALLS_SRC/$DTHALL_HALL/hall.json" ] \
    || [ -f "$HERE/rom/dthall/halls/$DTHALL_HALL/hall.json" ] \
    || { echo "[deploy] hall '$DTHALL_HALL' not found in DTHALL_HALLS_SRC or the packaged halls" >&2; exit 1; }
  for d in "${DTHALL_HALLS_SRC:-/nonexistent}/$DTHALL_HALL" "$HERE/rom/dthall/halls/$DTHALL_HALL"; do
    [ -f "$d/hall.json" ] || continue
    [ -f "$d/geometry/geometry.bin" ] || { echo "[deploy] $d has no geometry/ bundle; the viewer would not load" >&2; exit 1; }
    break
  done
fi

log "syncing source"
"${SSH[@]}" "sudo mkdir -p $APP_DIR && sudo chown -R ubuntu:ubuntu $APP_DIR"
rsync -az --delete \
  -e "ssh -i $KEYFILE -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR" \
  --exclude '__pycache__' --exclude '.pytest_cache' --exclude 'runs/' \
  --exclude 'ue/' --exclude 'fields/baked/_verify_*' --exclude '*.egg-info' \
  "$HERE/rom" "$HERE/viewer" "$HERE/pyproject.toml" "$HERE/README.md" \
  ubuntu@"$IP":"$APP_DIR/"

if [ -n "${DTHALL_HALLS_SRC:-}" ]; then
  [ -d "$DTHALL_HALLS_SRC" ] || { echo "[deploy] DTHALL_HALLS_SRC=$DTHALL_HALLS_SRC is not a directory" >&2; exit 1; }
  log "syncing site halls from $DTHALL_HALLS_SRC"
  "${SSH[@]}" "mkdir -p $APP_DIR/halls"
  for d in "$DTHALL_HALLS_SRC"/*/; do
    [ -f "$d/hall.json" ] || continue
    # Only what the service reads: hall.json, JSON data, geometry/. Notes,
    # docs and env files beside them stay on the deploying machine.
    rsync -az --delete --delete-excluded \
      --exclude 'docs/' --exclude '*.md' --exclude '*.env' --exclude '*.png' \
      -e "ssh -i $KEYFILE -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR" \
      "$d" ubuntu@"$IP":"$APP_DIR/halls/$(basename "$d")/"
  done
fi

log "installing (runtime deps only: numpy + websockets)"
"${SSH[@]}" bash -s <<REMOTE
set -euo pipefail
cd "$APP_DIR"
[ -d venv ] || python3 -m venv venv
./venv/bin/pip install -q --upgrade pip
./venv/bin/pip install -q .
sudo chown -R dthall:dthall "$APP_DIR"
# Which hall to run, as a drop-in so the unit itself is left alone.
sudo mkdir -p /etc/systemd/system/dthall.service.d
{
  echo "[Service]"
  echo "Environment=DTHALL_HALLS_DIR=$APP_DIR/halls"
  [ -n "${DTHALL_HALL:-}" ] && echo "Environment=DTHALL_HALL=${DTHALL_HALL:-}"
  true
} | sudo tee /etc/systemd/system/dthall.service.d/10-hall.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl restart dthall
REMOTE

log "waiting for health"
for _ in $(seq 1 30); do
  if out=$("${SSH[@]}" "curl -fsS http://127.0.0.1:8765/healthz" 2>/dev/null); then
    echo "[deploy] local health: $out"; break
  fi
  sleep 2
done

log "checking public URL"
for _ in $(seq 1 20); do
  if out=$(curl -fsS --max-time 10 "https://$DOMAIN/healthz" 2>/dev/null); then
    echo "[deploy] public health: $out"
    echo "[deploy] live at https://$DOMAIN/"
    exit 0
  fi
  sleep 5
done
echo "[deploy] public URL not answering yet — TLS may still be issuing." >&2
echo "[deploy]   check: ssh -i $KEYFILE ubuntu@$IP 'journalctl -u caddy -n 40'" >&2
