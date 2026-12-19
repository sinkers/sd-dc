"""HTTP routes for the live site, mounted on the power-sim server under /api/live.

    GET  /api/live/topology            the graph: assets, sources, racks, block layout plan (static; fetch once)
    GET  /api/live/summary             site totals, job, grid, losses, blocks, recent events
    GET  /api/live/assets?sheet=&ids=  per asset [kW, kvar, V, A, % rating, loss kW, status(, SoC %)]
    GET  /api/live/racks               per AI rack [id, DC kW, AC kW, % of max, lowest feed V, state]
    GET  /api/live/rack/<id>           inside one rack: feeds, shelves, busbar, trays, 72 GPUs
    GET  /api/live/rollup/<level>      totals by site | block | hall | row | group
    GET  /api/live/history             the last 10 minutes at 10 Hz
    GET  /api/live/stream?...          server-sent events: the views above, pushed at ?hz= (default 4),
                                       chosen by ?assets=1&sheet=..., ?racks=1, ?rack=<id>, ?rollup=<level>
    POST /api/live/command             {"cmd": start|stop|checkpoint|fail|sag|freq_event|trip_tx|restore_tx, ...}
    POST /api/live/configure           {"gpu_smoothing": true, "speed": 2, ...}
    POST /api/live/reset               a fresh site, job not started

One site per server, shared by every viewer: it is a demo of one site, and
everyone looking at it should see the same thing happen. The site starts
stepping on the first request.

Server-sent events and not a WebSocket: one direction is all a viewer needs
(commands are plain POSTs), and it keeps the service to the standard library.
"""

from __future__ import annotations

import json
import threading
import time
from urllib.parse import parse_qs

from . import rack as rackmod
from .runtime import DEFAULTS, LiveSite, Runner

_lock = threading.Lock()
_state: dict = {}


def runner() -> Runner:
    with _lock:
        if "runner" not in _state:
            _state["runner"] = Runner(LiveSite()).start()
        return _state["runner"]


def site() -> LiveSite:
    return runner().site


def reset() -> None:
    with _lock:
        r = _state.pop("runner", None)
        if r:
            r.stop_flag.set()
    runner()


def topology() -> dict:
    g = site().g
    return {
        "source": g.source, "estimates": g.estimates,
        "nodes": [{k: n.get(k) for k in ("id", "name", "kind", "v_nom", "block", "sheet", "rating", "plant_kw")}
                  | {"sources": [{"id": s["id"], "conn": s["conn"], "standby": s["standby"]} for s in n["sources"]]}
                  for n in (g.nodes[k] for k in g.order)],
        "racks": [{k: r[k] for k in ("id", "hall", "block", "row", "position", "x_mm", "y_mm", "front", "su", "group",
                                     "max_kw", "idle_kw", "shelves")}
                  | {"feeds": [{"busway": f["busway"], "node": f["node"]} for f in r["feeds"]]} for r in g.racks],
        "support": [{k: s[k] for k in ("id", "hall", "block", "row", "position", "type", "title", "group", "busways")}
                    for s in g.support],
        "rack_inside": {"gpus": rackmod.GPUS, "trays": rackmod.TRAYS, "switch_trays": rackmod.SWITCH_TRAYS,
                        "dc_v": rackmod.DC_V, "basis": rackmod.BASIS},
        "settings": DEFAULTS,
        "commands": ["start", "stop", "checkpoint", "fail", "sag", "freq_event", "trip_tx", "restore_tx"],
        "freq_events": _freq_event_names(),
        "plan": _plan(),
    }


def _plan() -> dict | None:
    """The schematic block layout built by tools/build_site_plan.py, if there is one."""
    from .graph import DATA
    p = DATA.with_name(DATA.stem + ".plan.json")
    return json.loads(p.read_text()) if p.exists() else None


def _freq_event_names() -> list:
    from ..sims.site_year import freq_events
    return [{"name": e["name"], "start": e["start"], "min_hz": min(e["hz"])} for e in freq_events()]


def frame(q: dict) -> dict:
    s = site()
    out = {"summary": s.summary(), "step_ms": round(runner().step_ms, 2)}
    if q.get("assets"):
        ids = q.get("ids", "").split(",") if q.get("ids") else None
        out["assets"] = s.assets(ids, q.get("sheet") or None)
    if q.get("racks"):
        out["racks"] = s.racks()
    if q.get("rack"):
        out["rack"] = s.rack(q["rack"])
    if q.get("rollup"):
        out["rollup"] = s.rollup(q["rollup"])
    return out


def _q(query: str) -> dict:
    return {k: v[-1] for k, v in parse_qs(query).items()}


def get(h, path: str, query: str) -> None:
    q = _q(query)
    sub = path.removeprefix("/api/live").strip("/")
    s = site()
    try:
        if sub == "topology":
            return h._json(topology())
        if sub == "summary":
            return h._json(s.summary())
        if sub == "assets":
            return h._json(s.assets(q["ids"].split(",") if q.get("ids") else None, q.get("sheet") or None))
        if sub == "racks":
            return h._json(s.racks())
        if sub.startswith("rack/"):
            return h._json(s.rack(sub.split("/", 1)[1]))
        if sub.startswith("rollup/"):
            return h._json(s.rollup(sub.split("/", 1)[1]))
        if sub == "history":
            return h._json({"columns": ["t", "grid_kw", "gpu_dc_kw", "rack_ac_kw", "mech_kw", "freq_hz", "ffr_kw",
                                        "v_11kv_a", "job"], "rows": list(s.history)})
        if sub == "stream":
            return stream(h, q)
    except KeyError as e:
        return h._error(404, f"not found: {e}")
    return h._error(404, "not found")


def stream(h, q: dict) -> None:
    hz = max(0.5, min(20.0, float(q.get("hz", 4))))
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.send_header("Cache-Control", "no-store")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()
    from ..server import tidy
    try:
        while True:
            data = json.dumps(tidy(frame(q), 3), separators=(",", ":"))
            h.wfile.write(f"data: {data}\n\n".encode())
            h.wfile.flush()
            time.sleep(1 / hz)
    except (BrokenPipeError, ConnectionResetError, OSError):
        return


def post(h, path: str, body: dict) -> None:
    sub = path.removeprefix("/api/live").strip("/")
    s = site()
    if sub == "command":
        cmd = body.pop("cmd", None)
        if not cmd:
            return h._error(400, "cmd is required")
        r = s.command(cmd, **body)
        return h._json(r, 200 if r.get("ok") else 400)
    if sub == "configure":
        unknown = [k for k in body if k not in DEFAULTS]
        if unknown:
            return h._error(400, f"unknown settings: {', '.join(unknown)}")
        s.configure(**body)
        return h._json({"ok": True, "settings": s.p})
    if sub == "reset":
        reset()
        return h._json({"ok": True})
    return h._error(404, "not found")
