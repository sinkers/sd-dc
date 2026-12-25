"""One component's electrical model, live: what it is, how it is modelled, its
parameters, its state now, its characteristic curve with the operating point on
it, and a short trace of its recent steps.

This is the drill-down below every live view: the site, a block, a rack's power
shelves, a UPS, a transformer, a busway. The numbers come from the same objects
and the same equations the 50 ms step uses (components/power_shelf.py,
components/ups.py, electrical.py), so what the page shows is what the simulation
computes, not a separate illustration.

Component ids: a graph asset id (``TX-HV-A``, ``B1-UPS-1``, a busway, a board), or
``<rack id>/shelves`` for one rack's power shelves.
"""

from __future__ import annotations

import inspect
import math
import time
from collections import deque

from ..components import power_shelf as shelf_mod
from ..components import ups as ups_mod
from . import electrical as el_mod
from . import rack as rackmod

TRACE_HZ = 10
TRACE_S = 120
WATCH_IDLE_S = 60          # stop tracing a component nobody has asked about for this long
MAX_WATCH = 24

SQRT3 = math.sqrt(3)

KIND_LABEL = {
    "transformer": "Transformer", "busbar_section": "Busway", "ups": "UPS", "switchboard": "Switchboard",
    "generator": "Generator", "utility_supply": "Grid supply", "acb_breaker": "Air circuit breaker",
    "mccb_breaker": "Moulded-case breaker", "breaker": "Breaker", "load": "Load", "cdu": "Coolant distribution unit",
    "chiller": "Chiller", "crah": "Computer-room air handler", "pump": "Pump", "power_shelf": "Rack power shelves",
}


def _doc(obj) -> list[str]:
    """A module or class docstring as paragraphs."""
    d = inspect.getdoc(obj) or ""
    return [" ".join(p.split()) for p in d.split("\n\n") if p.strip()]


def _schema_rows(schema, values: dict) -> list[dict]:
    out = []
    for f in schema:
        k = f["key"]
        if k not in values:
            continue
        out.append({"key": k, "label": f.get("label", k), "value": values[k], "unit": f.get("unit", ""),
                    "help": f.get("help", ""), "advanced": bool(f.get("advanced"))})
    return out


def _p(key, label, value, unit="", basis=""):
    return {"key": key, "label": label, "value": value, "unit": unit, "help": basis}


class Watch:
    """Rolling traces for the few components someone has open."""

    def __init__(self):
        self.series: dict[str, deque] = {}
        self.asked: dict[str, float] = {}
        self._next = 0.0

    def ask(self, cid: str) -> None:
        self.asked[cid] = time.monotonic()
        if cid not in self.series:
            if len(self.series) >= MAX_WATCH:
                oldest = min(self.asked, key=self.asked.get)
                self.series.pop(oldest, None)
                self.asked.pop(oldest, None)
            self.series[cid] = deque(maxlen=TRACE_S * TRACE_HZ)

    def sample(self, site) -> None:
        if not self.series or site.t < self._next:
            return
        self._next = site.t + 1 / TRACE_HZ
        now = time.monotonic()
        for cid in [c for c, t0 in self.asked.items() if now - t0 > WATCH_IDLE_S]:
            self.series.pop(cid, None)
            self.asked.pop(cid, None)
        for cid, q in self.series.items():
            try:
                q.append([round(site.t, 2), *trace_point(site, cid)])
            except KeyError:
                pass


# ── trace: [in kW, out kW, loss kW, V, A, extra] per component kind ──────────

def trace_point(site, cid: str) -> list:
    if cid.endswith("/shelves"):
        i = site.g.rack_index[cid.rsplit("/", 1)[0]]
        sh = site.shelves[i]
        return [round(sh.input_kw, 3), round(sh.output_kw, 3), round(sh.loss_kw, 4),
                round(min(site.el.rack_feed_v[i]), 2), round(sh.input_kw * 1000 / (SQRT3 * max(1.0, min(site.el.rack_feed_v[i])) * rackmod.PSU_PF), 1),
                round(sh.store_kw, 3)]
    el, n = site.el, site.g.nodes[cid]
    if n["kind"] == "ups":
        u = site.ups[cid]
        return [round(u.input_kw, 2), round(u.output_kw, 2), round(u.loss_kw, 3), round(el.V[cid], 1),
                round(el.I[cid], 1), round(u.battery.soc * 100, 2)]
    if n["kind"] == "transformer":
        return [round(el.P[cid], 2), round(el.out_P[cid], 2), round(el.loss[cid], 3), round(el.secondary_v(cid), 1),
                round(el.I[cid], 1), round(el.tap.get(cid, 0.0), 2)]
    return [round(el.P[cid], 2), round(el.P[cid] - el.loss[cid], 2), round(el.loss[cid], 4), round(el.V[cid], 1),
            round(el.I[cid], 1), None]


TRACE_COLS = {
    "power_shelf": ["t", "AC in kW", "DC out kW", "loss kW", "feed V", "feed A", "store kW (+ giving)"],
    "ups": ["t", "input kW", "output kW", "loss kW", "V", "A", "battery %"],
    "transformer": ["t", "primary kW", "secondary kW", "loss kW", "secondary V", "primary A", "tap %"],
    "default": ["t", "kW in", "kW on", "loss kW", "V", "A", ""],
}


# ── per kind ─────────────────────────────────────────────────────────────────

def _shelves(site, rid: str) -> dict:
    i = site.g.rack_index[rid]
    r = site.g.racks[i]
    sh = site.shelves[i]
    snap = sh.snapshot()
    k0, k1, k2 = sh.k
    rated = sh.rated_kw
    n_sh = r["shelves"]
    curve = []
    for pct in range(2, 121, 2):
        dc = rated * pct / 100
        loss = sh.loss_at(dc)
        curve.append([pct, round(dc / (dc + loss) * 100, 3), round(loss / n_sh, 4)])
    x = (sh.dc_in_kw or 0) / rated if rated else 0
    op_eff = snap["eff_pct"]
    fv = site.el.rack_feed_v[i]
    feeds = [{"id": f.get("id") or f"{rid}-F{j + 1}", "busway": f["busway"], "node": f["node"], "v": round(v, 2)}
             for j, (f, v) in enumerate(zip(r["feeds"], fv))]
    return {
        "kind": "power_shelf",
        "model": "PowerShelf (components/power_shelf.py)",
        "name": f"Power shelves of rack {rid}",
        "summary": f"{n_sh} shelves × {r['psus_per_shelf']} × {r['psu_kw']:g} kW PSUs, AC {fv and round(min(fv))} V in, "
                   f"{rackmod.DC_V:g} V DC busbar out"
                   + (f"; this entry stands for {site.g.count[i]} racks in lock-step" if site.g.count[i] > 1 else ""),
        "doc": _doc(shelf_mod),
        "equations": [
            {"label": "PSU loss (fitted through the three efficiency points)",
             "text": f"loss = P_rated × (k0 + k1·x + k2·x²), x = P_dc / P_rated; "
                     f"k0 = {k0:.5f}, k1 = {k1:.5f}, k2 = {k2:.5f}, P_rated = {rated:g} kW"},
             {"label": "AC input", "text": "P_ac = P_psu + loss, P_psu = P_dc − P_store (store gives +, takes −)"},
            {"label": "Store controller",
             "text": f"P_psu follows the rack load low-pass filtered over τ = {sh.p['filter_s']:g} s, moves at least "
                     f"{sh.p['ramp_pct_s']:g} % of rack max per s, and recentres the store over {sh.p['recentre_s']:g} s"
                     if sh.capacity_kj > 0 else "Shelf storage is off on this site: P_psu = P_dc"},
            {"label": "Busbar", "text": f"I_bus = P_dc / {rackmod.DC_V:g} V; drop along the bar = I × {rackmod.BUSBAR_OHM} Ω (estimate)"},
        ],
        "params": _schema_rows(sh.schema, sh.p),
        "state": [
            _p("dc", "DC out (rack load)", round(snap["output_kw"], 2), "kW"),
            _p("psu", "PSU output", round(sh.dc_in_kw or 0, 2), "kW"),
            _p("ac", "AC in", round(snap["input_kw"], 2), "kW"),
            _p("loss", "Conversion loss", round(snap["loss_kw"], 3), "kW"),
            _p("eff", "PSU efficiency", round(op_eff, 3), "%"),
            _p("x", "Shelf loading", round(x * 100, 1), "% of rating"),
            _p("store", "Store power (+ giving)", round(snap["store_kw"], 3), "kW"),
            _p("store_pct", "Store charge", None if snap["store_pct"] is None else round(snap["store_pct"], 1), "%"),
            _p("store_kj", "Store energy", round(snap["store_kj"], 2), f"of {snap['capacity_kj']:g} kJ"),
            _p("busbar_a", "Busbar current", round(snap["output_kw"] * 1000 / rackmod.DC_V), "A"),
        ],
        "curve": {"title": "PSU efficiency against shelf loading", "x": "% of shelf rating", "y": "efficiency %",
                  "y2": "loss per shelf, kW", "points": curve, "op": [round(x * 100, 2), round(op_eff, 3)]},
        "links": [{"id": f["node"], "label": f"Feed {f['busway']}: {f['node']}"} for f in feeds],
        "rack": rid,
        "basis": "PSU efficiency points are vendor figures (96.5 % at full, 97.5 % peak); the 10 % point and the store "
                 "controller are estimates. verified: false.",
    }


def _ups(site, cid: str) -> dict:
    u = site.ups[cid]
    snap = u.snapshot()
    k0, k1, k2 = ups_mod.LOSS[u.p["topology"]]
    rated = u.p["rated_kw"]
    curve = []
    for pct in range(2, 121, 2):
        out = rated * pct / 100
        loss = u.loss_kw_at(out)
        curve.append([pct, round(out / (out + loss) * 100, 3), round(loss, 3)])
    return {
        "kind": "ups", "model": "UPS (components/ups.py) with Battery (components/battery.py)",
        "doc": _doc(ups_mod),
        "equations": [
            {"label": f"Conversion loss, {u.p['topology']}",
             "text": f"loss = P_rated × (k0 + k1·x + k2·x²), x = P_out / P_rated; k0 = {k0}, k1 = {k1}, k2 = {k2}, "
                     f"P_rated = {rated:g} kW"},
            {"label": "Input", "text": "P_in = P_out + loss + recharge − smoothing − frequency response (battery)"},
            {"label": "Output voltage", "text": "regulated to nominal in double conversion; follows the input on bypass"},
        ],
        "params": _schema_rows(u.schema, u.p),
        "state": [
            _p("mode", "Mode", snap["mode"]), _p("status", "Status", snap["status"]),
            _p("in", "Input", round(snap["input_kw"], 2), "kW"), _p("out", "Output", round(snap["output_kw"], 2), "kW"),
            _p("loss", "Loss", round(snap["loss_kw"], 3), "kW"), _p("eff", "Efficiency", round(snap["eff_pct"], 3), "%"),
            _p("load", "Loading", round(snap["load_pct"], 1), "% of rating"),
            _p("soc", "Battery charge", round(snap["battery_soc_pct"], 2), "%"),
            _p("rech", "Recharge", round(snap["recharge_kw"], 2), "kW"),
            _p("smooth", "Smoothing (battery)", round(snap["smoothing_kw"], 2), "kW"),
            _p("aut", "Autonomy at this load", round(snap["autonomy_min"], 1), "min"),
            _p("transfers", "Transfers to battery", snap["transfers"]),
        ],
        "curve": {"title": "UPS efficiency against loading", "x": "% of rating", "y": "efficiency %", "y2": "loss, kW",
                  "points": curve, "op": [round(snap["load_pct"], 2), round(snap["eff_pct"], 3)]},
        "basis": "Loss curve is the usual published shape (about 96 % at full load in double conversion), not one "
                 "vendor's. verified: false.",
    }


def _transformer(site, cid: str, n: dict) -> dict:
    el = site.el
    kva = n["rating"].get("power_kva", 1000.0)
    lo = n["loss"]
    r_pu, x_pu = (z / 100 for z in n["z_pct"])
    s_out = math.hypot(el.out_P[cid], el.out_Q[cid])
    u_now = s_out / kva
    pf = el.out_P[cid] / s_out if s_out else el_mod.PF_IT
    sin = math.sqrt(max(0.0, 1 - pf * pf))
    curve = []
    for pct in range(2, 141, 2):
        u = pct / 100
        loss = kva * (lo["no_load_pct"] + lo["load_pct"] * u * u) / 100
        p = kva * u * pf
        drop = (r_pu * u * pf + x_pu * u * sin) * 100
        curve.append([pct, round(p / (p + loss) * 100, 4) if p else 0, round(loss, 2), round(drop, 3)])
    eff = el.out_P[cid] / el.P[cid] * 100 if el.P[cid] > 0 else 0
    return {
        "kind": "transformer", "model": "Transformer in the load flow (live/electrical.py)",
        "doc": _doc(el_mod),
        "equations": [
            {"label": "Losses", "text": f"loss = S_rated × (P0 + Pk·u²) / 100, u = S_out / S_rated; S_rated = {kva:g} kVA, "
                                        f"P0 = {lo['no_load_pct']} %, Pk = {lo['load_pct']} % ({lo.get('basis', '')})"},
            {"label": "Voltage", "text": f"V2 = V1 × ratio × (1 + tap) × (1 − (r·P + x·Q) / S_rated); r = {r_pu * 100:.3f} %, "
                                         f"x = {x_pu * 100:.3f} % ({n.get('z_basis', '')})"},
            {"label": "Reactive", "text": "Q_in = Q_out + S_rated·x·u² (leakage) + 0.5 % S_rated (magnetising)"},
            {"label": "Tap changer", "text": "on-load, 1.25 % steps after 5 s outside ±1 %, within ±10 %"
             if cid in site.oltc else "fixed off-load tap (+2.5 %, estimate)"},
        ],
        "params": [_p("kva", "Rating", kva, "kVA"), _p("v1", "Primary", n.get("v_primary"), "V"),
                   _p("v2", "Secondary", n["v_nom"], "V"), _p("z", "Impedance (r, x)", f"{n['z_pct'][0]:.3f}, {n['z_pct'][1]:.3f}", "%"),
                   _p("p0", "No-load loss", lo["no_load_pct"], "% of rating"), _p("pk", "Load loss at rating", lo["load_pct"], "% of rating")],
        "state": [
            _p("in", "Primary power", round(el.P[cid], 1), "kW"), _p("out", "Secondary power", round(el.out_P[cid], 1), "kW"),
            _p("q", "Secondary reactive", round(el.out_Q[cid], 1), "kvar"),
            _p("loss", "Loss", round(el.loss[cid], 2), "kW"), _p("eff", "Efficiency", round(eff, 3), "%"),
            _p("u", "Loading", round(u_now * 100, 1), "% of kVA"), _p("v1", "Primary V", round(el.V[cid], 0), "V"),
            _p("v2", "Secondary V", round(el.secondary_v(cid), 0), "V"), _p("tap", "Tap", el.tap.get(cid, 0.0), "%"),
            _p("i", "Primary current", round(el.I[cid], 1), "A"),
            _p("st", "Status", "tripped" if cid in el.out_of_service else "in service"),
        ],
        "curve": {"title": "Efficiency and voltage drop against loading", "x": "% of kVA rating", "y": "efficiency %",
                  "y2": "loss, kW", "points": curve, "op": [round(u_now * 100, 2), round(eff, 4)]},
        "basis": "Impedance from the site model; X/R and loss percentages are estimates where the model gives none.",
    }


def _line(site, cid: str, n: dict) -> dict:
    """Busways, boards, breakers, cables: I²R on the feeding conductor (and the busway run)."""
    el = site.el
    src = (site.g.active(cid) or n["sources"] or [{}])[0]
    r, x = src.get("z_ohm", [0.0, 0.0])
    eq = [{"label": "Feeding conductor", "text": f"R = {r:.6f} Ω, X = {x:.6f} Ω per phase ({src.get('z_basis', 'not modelled')})"},
          {"label": "Loss", "text": "loss = 3 I² R; drop = (R·P + X·Q) / V"}]
    if n["kind"] == "busbar_section":
        br, bx = n["z_ohm"]
        eq.append({"label": "Busway run", "text": f"R = {br:.6f} Ω, X = {bx:.6f} Ω ({n.get('z_basis', '')}); load spread along it: "
                                                  "a third of I²R lost, half the end-to-end drop to the average tap-off"})
    amps = n["rating"].get("rating_a") or n["rating"].get("current_a") or n["rating"].get("trip_a")
    curve = None
    if amps:
        v = n["v_nom"]
        rr = r + (n["z_ohm"][0] / 3 if n["kind"] == "busbar_section" else 0)
        pts = []
        for pct in range(2, 121, 2):
            i = amps * pct / 100
            loss = 3 * i * i * rr / 1000
            pts.append([pct, round(SQRT3 * v * i * el_mod.PF_IT / 1000, 1), round(loss, 3)])
        curve = {"title": "Loss against current", "x": "% of rated current", "y": "power carried, kW", "y2": "loss, kW",
                 "points": pts, "op": [round(100 * el.I[cid] / amps, 2), round(el.P[cid], 1)]}
    state = [_p("p", "Power", round(el.P[cid], 2), "kW"), _p("q", "Reactive", round(el.Q[cid], 2), "kvar"),
             _p("v", "Voltage", round(el.V[cid], 1), "V"), _p("i", "Current", round(el.I[cid], 1), "A"),
             _p("load", "Loading", None if el.loading_pct(cid) is None else round(el.loading_pct(cid), 1), "% of rating"),
             _p("loss", "Loss (incl. feeding conductor)", round(el.loss[cid], 3), "kW")]
    if n["kind"] == "busbar_section":
        rk = [(site.g.racks[i]["id"], s) for i, s in site.g.busway_racks.get(cid, ())]
        state.append(_p("racks", "Racks fed", len(rk)))
    return {"kind": n["kind"], "model": "Radial load flow (live/electrical.py)", "doc": _doc(el_mod), "equations": eq,
            "params": [_p(k, k.replace("_", " "), v) for k, v in n["rating"].items()] + [_p("vnom", "Nominal voltage", n["v_nom"], "V")],
            "state": state, "curve": curve,
            "basis": "Conductor sizes and lengths are estimates unless the site model gives them."}


def describe(site, cid: str) -> dict:
    """Everything about one component, for the drill-down panel."""
    with site.lock:
        if cid.endswith("/shelves"):
            out = _shelves(site, cid.rsplit("/", 1)[0])
            kind = "power_shelf"
        else:
            n = site.g.nodes[cid]
            kind = n["kind"]
            if kind == "ups":
                out = _ups(site, cid)
            elif kind == "transformer":
                out = _transformer(site, cid, n)
            else:
                out = _line(site, cid, n)
            out["name"] = n.get("name", cid)
            out.setdefault("summary", f"{KIND_LABEL.get(kind, kind)} · {n['v_nom']:g} V"
                           + (f" · block {n['block']}" if n.get("block") else ""))
            up = site.g.active(cid)
            out["upstream"] = [s["id"] for s in up]
            out["downstream"] = [c for c, _, _ in site.g.children.get(cid, ())][:40]
            racks = sorted({site.g.racks[i]["id"] for i in site.g.racks_below(cid)}) if kind != "utility_supply" else []
            out["racks"] = racks[:12]
            out["racks_total"] = len(racks)
        out["id"] = cid
        out["kind_label"] = KIND_LABEL.get(kind, kind)
        site.watch.ask(cid)
        q = site.watch.series.get(cid)
        out["trace"] = {"columns": TRACE_COLS.get(kind, TRACE_COLS["default"]), "rows": list(q) if q else []}
        out["t"] = round(site.t, 2)
        return out
