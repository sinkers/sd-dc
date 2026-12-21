"""Volts and amps for every asset, each step: a backward/forward sweep on the radial site.

Backward (leaves to grid): real and reactive power at every asset's input, with
cable, busway and transformer losses added on the way up. A UPS is the break in
the chain: its output carries the critical board below it, its input is whatever
the UPS component draws (load, losses, recharge, smoothing, frequency response).

Forward (grid to leaves): voltage at every asset. Cable drop is (R P + X Q) / V;
a transformer drops by its impedance at its loading; a double-conversion UPS
regulates its output to nominal whatever its input does, which is why a grid sag
reaches the switchboards but not the racks.

Currents are I = S / (sqrt3 V), line current, balanced three-phase. Losses use
the previous step's voltages, so one sweep per step is enough for a slowly
changing site (the sweep converges over a handful of steps after a jump).
"""

from __future__ import annotations

import math

SQRT3 = math.sqrt(3)
PF_IT = 0.99           # PSUs and UPS rectifiers with power-factor correction
PF_PLANT = 0.90        # pumps, fans and compressors on VFDs (estimate)
UPS_IN_PF = 0.99


def tanphi(pf: float) -> float:
    return math.tan(math.acos(pf))


class Electrical:
    def __init__(self, graph):
        self.g = graph
        ids = graph.order
        self.P = dict.fromkeys(ids, 0.0)     # kW at the asset's input
        self.Q = dict.fromkeys(ids, 0.0)     # kvar
        self.V = {k: graph.nodes[k]["v_nom"] for k in ids}       # V, line-line, at the asset
        self.I = dict.fromkeys(ids, 0.0)     # A
        self.loss = dict.fromkeys(ids, 0.0)  # kW lost in the asset and its feeding cable(s)
        self.out_P = dict.fromkeys(ids, 0.0) # kW leaving a UPS or transformer, to the board below
        self.out_Q = dict.fromkeys(ids, 0.0)
        self.rack_feed_v = [[graph.nodes[f["node"]].get("v_nom", 400.0) if f.get("node") in graph.nodes else 400.0 for f in r["feeds"]] for r in graph.racks]
        self.generators_on: set[str] = set()
        # transformer taps, % boost on the secondary: grid transformers have an on-load tap
        # changer (stepped by the runtime); block transformers a fixed +2.5 % off-load tap (estimate)
        self.tap = {k: (0.0 if graph.nodes[k]["rating"].get("power_kva", 0) > 10000 else 2.5)
                    for k in ids if graph.nodes[k]["kind"] == "transformer"}
        self.out_of_service: set[str] = set()
        self.tie_closed = False

    # ── backward sweep ───────────────────────────────────────────────────────

    def backward(self, rack_ac: list[float], support_kw: list[float], plant_kw: dict, ups_step) -> None:
        g, P, Q, V = self.g, self.P, self.Q, self.V
        tq_it, tq_plant = tanphi(PF_IT), tanphi(PF_PLANT)
        for nid in reversed(g.order):
            n = g.nodes[nid]
            kind = n["kind"]
            p = q = loss = 0.0
            if kind == "busbar_section":
                for i, share in g.busway_racks.get(nid, ()):
                    p += rack_ac[i] * share
                for j, share in g.busway_support.get(nid, ()):
                    p += support_kw[j] * share
                q = p * tq_it
                # busway loss, distributed load: a third of I^2 R of the full run
                v = V[nid] or n["v_nom"]
                i = math.hypot(p, q) * 1000 / (SQRT3 * v)
                r, x = n["z_ohm"]
                loss = 3 * i * i * r / 3 / 1000
                p += loss
                q += 3 * i * i * x / 3 / 1000
            elif "plant_kw" in n:
                p = plant_kw.get(nid, 0.0)
                q = p * tq_plant
            else:
                for c, share, src in g.children.get(nid, ()):
                    if c in self.out_of_service:
                        continue
                    cp, cq = P[c] * share, Q[c] * share
                    r, x = src["z_ohm"]
                    if r or x:
                        vc = V[c] or g.nodes[c]["v_nom"]
                        if g.nodes[c]["kind"] == "transformer":
                            vc = V[nid] or n["v_nom"]
                        i = math.hypot(cp, cq) * 1000 / (SQRT3 * vc)
                        cl = 3 * i * i * r / 1000
                        loss += cl
                        cp += cl
                        cq += 3 * i * i * x / 1000
                    p += cp
                    q += cq
                if kind == "ups":
                    self.out_P[nid] = p
                    p_in, loss = ups_step(nid, p)      # the UPS's own conversion loss
                    p, q = p_in, p_in * tanphi(UPS_IN_PF)
                elif kind == "transformer":
                    self.out_P[nid], self.out_Q[nid] = p, q
                    kva = n["rating"].get("power_kva", 1000.0)
                    s = math.hypot(p, q)
                    u = s / kva
                    lo = n["loss"]
                    tl = kva * (lo["no_load_pct"] + lo["load_pct"] * u * u) / 100
                    loss += tl
                    p += tl
                    q += kva * (n["z_pct"][1] / 100) * u * u + kva * 0.005     # leakage and magnetising
            if nid in self.out_of_service:
                p = q = 0.0
            P[nid], Q[nid] = p, q
            self.loss[nid] = loss

    # ── forward sweep ────────────────────────────────────────────────────────

    def forward(self, v_grid_pu: float, ups_status: dict) -> None:
        g, P, Q, V = self.g, self.P, self.Q, self.V
        for nid in g.order:
            n = g.nodes[nid]
            kind = n["kind"]
            if nid in self.out_of_service:
                V[nid], self.I[nid] = 0.0, 0.0
                continue
            if not n["sources"]:
                if kind == "utility_supply":
                    V[nid] = n["v_nom"] * v_grid_pu
                else:                       # a generator: at nominal while running, else dead
                    V[nid] = n["v_nom"] if nid in self.generators_on else 0.0
            else:
                normal = [s for s in g.active(nid) if s["id"] not in self.out_of_service]
                vs = []
                for s in normal:
                    up = g.nodes[s["id"]]
                    vu = V[s["id"]]
                    share = 1.0 / len(normal)
                    r, x = s["z_ohm"]
                    vu_line = vu
                    if up["kind"] == "ups":
                        st = ups_status.get(s["id"], "online")
                        vu_line = up["v_nom"] if st not in ("load dropped",) else 0.0
                        if st == "bypass":
                            vu_line = V[g.nodes[s["id"]]["sources"][0]["id"]]
                    elif up["kind"] == "transformer":
                        kva = up["rating"].get("power_kva", 1000.0)
                        p_out, q_out = self.out_P[s["id"]], self.out_Q[s["id"]]
                        ratio = up["v_nom"] / up["v_primary"] if up.get("v_primary") else 1.0
                        r_pu, x_pu = (z / 100 for z in up["z_pct"])
                        drop = (r_pu * p_out + x_pu * q_out) / kva
                        src_v = V[up["sources"][0]["id"]] if up["sources"] else up["v_primary"]
                        vu_line = src_v * ratio * (1 + self.tap.get(s["id"], 0.0) / 100) * (1 - drop)
                    cp, cq = P[nid] * share, Q[nid] * share
                    if (r or x) and vu_line > 0:
                        vu_line -= (r * cp + x * cq) * 1000 / vu_line
                    vs.append(vu_line)
                # a transformer's V is its primary terminal; its secondary shows on the breaker below it
                V[nid] = sum(vs) / len(vs) if vs else 0.0
            v = V[nid]
            self.I[nid] = math.hypot(P[nid], Q[nid]) * 1000 / (SQRT3 * v) if v > 1 else 0.0
        # rack feeds: busway voltage less the drop along the busway (to the far end, distributed: half) and tap-off
        for i, r in enumerate(g.racks):
            fv = []
            for f in r["feeds"]:
                bw = g.nodes[f["node"]]
                vb = V[f["node"]]
                ib = self.I[f["node"]]
                rr, xx = bw["z_ohm"]
                drop = SQRT3 * ib * (rr * PF_IT + xx * math.sin(math.acos(PF_IT))) / 2
                fv.append(max(0.0, vb - drop))
            self.rack_feed_v[i] = fv

    def secondary_v(self, nid: str) -> float:
        """A transformer's secondary voltage: the board it feeds."""
        kids = self.g.children.get(nid, ())
        return self.V[kids[0][0]] if kids else 0.0

    def loading_pct(self, nid: str) -> float | None:
        n = self.g.nodes[nid]
        r = n["rating"]
        vals = []
        amps = r.get("rating_a") or r.get("current_a") or r.get("trip_a")
        if amps:
            vals.append(100 * self.I[nid] / amps)
        if r.get("power_kva"):
            vals.append(100 * math.hypot(self.P[nid], self.Q[nid]) / r["power_kva"])
        elif r.get("power_kw") and n["kind"] == "ups":
            vals.append(100 * self.out_P[nid] / r["power_kw"])
        if "plant_kw" in n and n["plant_kw"]:
            vals.append(100 * self.P[nid] / n["plant_kw"])
        return max(vals) if vals else None
