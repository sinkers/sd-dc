"""The 40 MW site, live: a training job on 192 racks, every asset's volts and amps, each step.

    job (8 phase groups) ── per rack: power shelves (PowerShelf) ── busways ── critical boards
        ── 56 UPS (UPS component) ── main boards ── block transformers ── 11 kV ── 110/11 kV ── grid

Each step (50 ms by default):

1. the live job advances and sets every rack's DC power;
2. each rack's shelves turn that into AC input (losses, and their store if on);
3. the cooling plant follows the heat with a lag, spread over the plant by rating;
4. the backward sweep adds load up the tree; each UPS component steps with the
   load on its output and returns what it draws, including any frequency response;
5. the forward sweep sets voltages down the tree.

Events: grid sag, a recorded Tasmanian frequency event replayed in real time,
loss of a 110/11 kV transformer (the 11 kV bus coupler closes), and the job
commands (start, checkpoint, fail a GPU, stop).
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque

from ..components.power_shelf import PowerShelf
from ..components.supply import Supply
from ..components.ups import UPS
from . import rack as rackmod
from .electrical import SQRT3, Electrical
from .graph import SiteGraph
from .job import LiveJob

DEFAULTS = {
    "dt_s": 0.05,
    "speed": 1.0,
    # the training job
    "iteration_s": 2.0, "desync_ms": 0, "init_s": 20, "ckpt_every_s": 240, "ckpt_s": 20, "restart_s": 45,
    # smoothing layers
    "gpu_smoothing": True, "shelf_storage": True, "ups_smoothing": False,
    # plant and support
    "mech_pct": 10.0, "mech_tau_s": 30.0, "support_factor": 1.0,
    # UPS batteries
    "battery_min": 5.0,
    # frequency response from the UPS batteries
    "ffr_enabled": True, "ffr_trigger_hz": 49.85, "ffr_full_hz": 49.5, "ffr_mw": 20.0, "ffr_ramp_s": 0.5,
}
GPU_SMOOTH = {"floor_enabled": True, "floor_pct": 65, "ramp_up_enabled": True, "ramp_up_pct_s": 50,
              "ramp_down_enabled": True, "ramp_down_pct_s": 20}
GPU_RAW = {"floor_enabled": False, "ramp_up_enabled": False, "ramp_down_enabled": False}
UPS_SMOOTH = {"smoothing_ramp_up_pct_s": 2, "smoothing_ramp_down_pct_s": 2, "smoothing_soc_pct": 85}
HISTORY_S = 600
HISTORY_HZ = 10


class LiveSite:
    def __init__(self, params: dict | None = None, graph: SiteGraph | None = None):
        self.p = {**DEFAULTS, **(params or {})}
        self.g = graph or SiteGraph()
        self.el = Electrical(self.g)
        self.t = 0.0
        self.lock = threading.RLock()
        n = len(self.g.racks)
        self.job = LiveJob(n, params={k: self.p[k] for k in ("iteration_s", "desync_ms", "init_s", "ckpt_every_s",
                                                            "ckpt_s", "restart_s")} | self._gpu())
        self.shelves = [PowerShelf({"racks": 1, "shelves_per_rack": r["shelves"],
                                    "shelf_kw": r["psus_per_shelf"] * r["psu_kw"],
                                    "storage_enabled": self.p["shelf_storage"]}) for r in self.g.racks]
        for sh, r in zip(self.shelves, self.g.racks):
            sh.rack_max_kw = r["max_kw"]
        self.ups = {}
        for uid in self.g.ups:
            rated = self.g.nodes[uid]["rating"].get("power_kw", 1000.0)
            self.ups[uid] = UPS(self._ups_params(rated))
        self.it_ups = [u for u in self.g.ups if self.g.nodes[u]["rating"].get("power_kw", 0) >= 1000]
        self.rack_dc = [r["idle_kw"] for r in self.g.racks]
        self.rack_ac = [r["idle_kw"] * 1.05 for r in self.g.racks]
        self.support_kw = [s["typical_kw"] for s in self.g.support]
        self.plant_kw = {k: 0.0 for k in self.g.plant}
        self.mech_kw = 0.0
        self.grid_v_pu = 1.0
        self.sags: list[tuple[float, float, float]] = []        # (t0, t1, residual_pct)
        self.freq = 50.0
        self.freq_replay: dict | None = None
        self.ffr_kw = 0.0
        self.ffr_delivered_kw = 0.0
        self.events: deque = deque(maxlen=100)
        self.history: deque = deque(maxlen=HISTORY_S * HISTORY_HZ)
        self._next_hist = 0.0
        self.energy_kwh = 0.0
        self._supply = Supply()
        self.tripped: set[str] = set()
        self.oltc = [k for k in self.g.order if self.g.nodes[k]["kind"] == "transformer"
                     and self.g.nodes[k]["rating"].get("power_kva", 0) > 10000]
        self._oltc_t = {k: 0.0 for k in self.oltc}
        # settle: idle site, a few seconds so the UPS and shelves start from steady state
        for _ in range(int(12.0 / self.p["dt_s"])):
            self.step()
        self.t = 0.0
        self.history.clear()
        self.events.clear()
        self.event("site at idle: job not started")

    # ── settings ─────────────────────────────────────────────────────────────

    def _gpu(self) -> dict:
        return dict(GPU_SMOOTH if self.p["gpu_smoothing"] else GPU_RAW)

    def _ups_params(self, rated: float) -> dict:
        p = {"rated_kw": rated, "capacity_kwh": rated * self.p["battery_min"] / 60, "max_c_rate": 15,
             "soc_init_pct": 100, "recharge_pct": 5, "smoothing_enabled": self.p["ups_smoothing"]}
        if self.p["ups_smoothing"]:
            p.update(UPS_SMOOTH)
        return p

    def configure(self, **kw) -> None:
        with self.lock:
            self.p.update({k: v for k, v in kw.items() if k in DEFAULTS})
            self.job.set(**{k: self.p[k] for k in ("iteration_s", "desync_ms", "init_s", "ckpt_every_s", "ckpt_s",
                                                   "restart_s")}, **self._gpu())
            for sh in self.shelves:
                sh.p["storage_enabled"] = self.p["shelf_storage"]
                sh.capacity_kj = sh.p["storage_kj_per_shelf"] * sh.shelves if self.p["shelf_storage"] else 0.0
                sh.energy_kj = min(sh.energy_kj, sh.capacity_kj) if sh.capacity_kj else 0.0
            for u in self.ups.values():
                u.p["smoothing_enabled"] = self.p["ups_smoothing"]
                if self.p["ups_smoothing"]:
                    u.p.update(UPS_SMOOTH)
            self.event("settings changed: " + ", ".join(f"{k}={v}" for k, v in kw.items()))

    def event(self, text: str) -> None:
        self.events.append({"t": round(self.t, 2), "text": text})

    # ── commands ─────────────────────────────────────────────────────────────

    def command(self, cmd: str, **a) -> dict:
        with self.lock:
            t = self.t
            if cmd == "start":
                self.job.start(t)
            elif cmd == "stop":
                self.job.stop(t)
            elif cmd == "checkpoint":
                self.job.checkpoint(t)
            elif cmd == "fail":
                rack = self.g.rack_index.get(a.get("rack")) if a.get("rack") else None
                self.job.fail(t, rack, a.get("gpu"))
            elif cmd == "sag":
                dur = float(a.get("duration_ms", 150)) / 1000
                self.sags.append((t, t + dur, float(a.get("residual_pct", 70))))
                self.event(f"grid sag to {a.get('residual_pct', 70)} % for {dur * 1000:.0f} ms")
                return {"ok": True}
            elif cmd == "freq_event":
                from ..sims.site_year import freq_events
                evs = freq_events()
                ev = next((e for e in evs if e["name"] == a.get("name")), evs[0] if evs else None)
                if ev is None:
                    return {"ok": False, "error": "no frequency events in the data"}
                # start the replay 20 s before the lowest sample
                lo = min(range(len(ev["hz"])), key=lambda i: ev["hz"][i])
                t0 = max(0.0, ev["t"][lo] - 20)
                k = next(i for i, x in enumerate(ev["t"]) if x >= t0)
                self.freq_replay = {"name": ev["name"], "start": ev["start"], "t0": t, "t": [x - ev["t"][k] for x in ev["t"][k:]],
                                    "hz": ev["hz"][k:], "min_hz": min(ev["hz"])}
                self.event(f"replaying recorded Tasmanian frequency event {ev['name']} (minimum {min(ev['hz']):.3f} Hz)")
                return {"ok": True}
            elif cmd == "trip_tx":
                tx = a.get("tx", "TX-HV-B")
                self.trip(tx)
                return {"ok": True}
            elif cmd == "restore_tx":
                self.restore()
                return {"ok": True}
            else:
                return {"ok": False, "error": f"unknown command {cmd!r}"}
            if self.job.log:
                self.event(self.job.log[-1][1])
            return {"ok": True}

    def trip(self, tx: str) -> None:
        """Lose a 110/11 kV transformer: its incomer opens and the bus coupler closes."""
        sec = tx[-1]
        other = "A" if sec == "B" else "B"
        self.el.out_of_service |= {tx, f"CB-MV-INC-{sec}", f"GRID-{sec}"}
        self.tripped.add(tx)
        board = f"MV-SWBD-{sec}"
        tie_from = [s for s in self.g.nodes[board]["sources"] if s.get("normally_open")]
        if tie_from:
            self.g.switch(board, tie_from[0]["id"], True)
            self.g.switch(board, f"CB-MV-INC-{sec}", False)
            self.event(f"{tx} tripped: 11 kV bus coupler closed, section {other} carries the whole site")
        else:
            self.event(f"{tx} tripped: section {sec} has no tie in this direction; its blocks run on UPS battery")

    def restore(self) -> None:
        self.el.out_of_service.clear()
        self.g.closed.clear()
        self.g.opened.clear()
        self.g.rebuild()
        self.tripped.clear()
        self.event("intake restored: both 110/11 kV transformers in service, bus coupler open")

    # ── stepping ─────────────────────────────────────────────────────────────

    def _grid(self) -> Supply:
        v = 100.0
        for t0, t1, res in self.sags:
            if t0 <= self.t < t1 + self.p["dt_s"]:
                v = min(v, res)
        self.sags = [s for s in self.sags if s[1] > self.t - 1]
        self.grid_v_pu = v / 100
        return Supply(up=True, v_pct=v, dip_ms=self.p["dt_s"] * 1000 if v < 90 else 0.0)

    def _frequency(self, dt: float) -> None:
        fr = self.freq_replay
        if fr:
            x = self.t - fr["t0"]
            ts = fr["t"]
            if x >= ts[-1]:
                self.freq_replay = None
                self.event("frequency event replay finished")
            else:
                i = max(0, min(len(ts) - 2, next((k for k in range(len(ts)) if ts[k] > x), len(ts) - 1) - 1))
                a, b = ts[i], ts[i + 1]
                w = (x - a) / (b - a) if b > a else 0.0
                self.freq = fr["hz"][i] + w * (fr["hz"][i + 1] - fr["hz"][i])
        if not self.freq_replay:
            # quiet grid: a slow random walk inside the normal band
            self.freq += (50.0 - self.freq) * 0.02 + 0.004 * math.sin(self.t * 0.37) * math.sin(self.t * 1.3)
        p = self.p
        want = 0.0
        if p["ffr_enabled"] and self.freq < p["ffr_trigger_hz"]:
            cap = min(p["ffr_mw"] * 1000, sum(self.el.out_P[u] for u in self.it_ups))
            want = cap * min(1.0, (p["ffr_trigger_hz"] - self.freq) / (p["ffr_trigger_hz"] - p["ffr_full_hz"]))
        step = p["ffr_mw"] * 1000 * dt / p["ffr_ramp_s"]
        self.ffr_kw = min(want, self.ffr_kw + step) if want > self.ffr_kw else want

    def step(self) -> None:
        with self.lock:
            dt = self.p["dt_s"]
            dth = dt / 3600
            self.t += dt
            supply = self._grid()
            self._frequency(dt)
            # 1-2: racks
            self.job.step(self.t, dt)
            for i, r in enumerate(self.g.racks):
                dc = self.job.rack_level(i) * r["max_kw"]
                self.rack_dc[i] = dc
                self.rack_ac[i] = self.shelves[i].step(dc, dth, True)
            sf = self.p["support_factor"]
            for j, s in enumerate(self.g.support):
                self.support_kw[j] = s["typical_kw"] * sf
            # 3: plant follows the heat
            heat = sum(self.rack_ac) + sum(self.support_kw)
            target = heat * self.p["mech_pct"] / 100
            self.mech_kw += (target - self.mech_kw) * min(1.0, dt / self.p["mech_tau_s"])
            tot = sum(self.g.nodes[k]["plant_kw"] for k in self.g.plant) or 1.0
            for k in self.g.plant:
                self.plant_kw[k] = self.mech_kw * self.g.nodes[k]["plant_kw"] / tot
            # 4: backward sweep, stepping the UPS
            it_out = sum(self.el.out_P[u] for u in self.it_ups) or 1.0
            ffr = self.ffr_kw
            delivered = [0.0]
            live = self.g.energized(self.el.out_of_service, self.el.generators_on) \
                if self.el.out_of_service else None

            def ups_step(uid, out_kw):
                u = self.ups[uid]
                feeder_dead = live is not None and not live[uid]
                sup = Supply(up=False, v_pct=0.0) if feeder_dead else supply
                responding = ffr > 0 and uid in self.it_ups
                if responding:                       # no recharge while the battery supports the grid
                    keep, u.p["recharge_pct"] = u.p["recharge_pct"], 0.0
                p_in = u.step(out_kw, dth, sup)
                if responding:
                    u.p["recharge_pct"] = keep
                if ffr > 0 and uid in self.it_ups and sup.up and u.mode == "normal":
                    share = ffr * self.el.out_P[uid] / it_out
                    got = u.battery.exchange(min(share, p_in), dth)
                    p_in -= got
                    delivered[0] += got
                    u.status = "frequency response"
                return p_in, u.loss_kw

            self.el.backward(self.rack_ac, self.support_kw, self.plant_kw, ups_step)
            self.ffr_delivered_kw = delivered[0]
            # 5: forward sweep
            self.el.forward(self.grid_v_pu, {k: u.status for k, u in self.ups.items()})
            self._tap_changers(dt)
            grid_kw = sum(self.el.P[r] for r in self.g.roots if self.g.nodes[r]["kind"] == "utility_supply")
            self.energy_kwh += grid_kw * dth
            if self.t >= self._next_hist:
                self._next_hist = self.t + 1 / HISTORY_HZ
                self.history.append(self._hist_row(grid_kw))

    def _tap_changers(self, dt: float) -> None:
        """On-load tap changers: one 1.25 % step after the 11 kV bus has been out of a
        +-1 % band for 5 s, within +-10 %. Slow on purpose, as real ones are."""
        for tx in self.oltc:
            if tx in self.el.out_of_service:
                continue
            v = self.el.secondary_v(tx)
            nom = self.g.nodes[tx]["v_nom"]
            err = (v - nom) / nom
            if abs(err) > 0.01 and v > 0.5 * nom:
                self._oltc_t[tx] += dt
                if self._oltc_t[tx] >= 5.0:
                    self._oltc_t[tx] = 0.0
                    new = max(-10.0, min(10.0, self.el.tap[tx] - math.copysign(1.25, err)))
                    if new != self.el.tap[tx]:
                        self.el.tap[tx] = new
                        self.event(f"{tx} tap changer stepped to {new:+.2f} %")
            else:
                self._oltc_t[tx] = 0.0

    def _hist_row(self, grid_kw: float) -> list:
        return [round(self.t, 2), round(grid_kw, 1), round(sum(self.rack_dc), 1), round(sum(self.rack_ac), 1),
                round(self.mech_kw, 1), round(self.freq, 4), round(self.ffr_kw, 1),
                round(self.el.V.get("MV-SWBD-A", 0), 1), self.job.state]

    # ── views ────────────────────────────────────────────────────────────────

    def summary(self) -> dict:
        with self.lock:
            el, g = self.el, self.g
            grid = [r for r in g.roots if g.nodes[r]["kind"] == "utility_supply"]
            p = sum(el.P[r] for r in grid)
            q = sum(el.Q[r] for r in grid)
            s = math.hypot(p, q)
            losses = {"shelves": sum(sh.loss_kw for sh in self.shelves),
                      "busways_cables": sum(el.loss[k] for k in g.order if g.nodes[k]["kind"] not in ("ups", "transformer")),
                      "ups": sum(el.loss[k] for k in g.ups),
                      "transformers": sum(el.loss[k] for k in g.order if g.nodes[k]["kind"] == "transformer")}
            blocks = {}
            for b in g.blocks:
                ris = [i for i, r in enumerate(g.racks) if r["block"] == b]
                ups = [u for u in g.ups if g.nodes[u]["block"] == b]
                blocks[f"B{b}"] = {
                    "rack_dc_kw": sum(self.rack_dc[i] for i in ris), "rack_ac_kw": sum(self.rack_ac[i] for i in ris),
                    "support_kw": sum(self.support_kw[j] for j, x in enumerate(g.support) if x["block"] == b),
                    "mech_kw": sum(self.plant_kw[k] for k in g.plant if g.nodes[k]["block"] == b),
                    "ups_soc_pct": sum(self.ups[u].battery.soc for u in ups) / len(ups) * 100 if ups else None,
                    "ups_status": sorted({self.ups[u].status for u in ups}),
                }
            it = sum(self.rack_ac) + sum(self.support_kw)
            return {
                "t": round(self.t, 2), "speed": self.p["speed"],
                "job": {"state": self.job.state, "phase": self.job.phase(self.t), "iteration": self.job.iteration,
                        "failed_gpu": ({"rack": g.racks[self.job.failed_gpu[0]]["id"], "gpu": self.job.failed_gpu[1]}
                                       if self.job.failed_gpu else None),
                        "racks": len(g.racks), "gpus": len(g.racks) * rackmod.GPUS},
                "grid": {"kw": p, "kvar": q, "kva": s, "pf": p / s if s else 1.0, "freq_hz": self.freq,
                         "v_110kv": el.V.get("GRID-A", 0), "v_11kv_a": el.V.get("MV-SWBD-A", 0),
                         "v_11kv_b": el.V.get("MV-SWBD-B", 0), "ffr_kw": self.ffr_kw,
                         "freq_event": self.freq_replay["name"] if self.freq_replay else None,
                         "tripped": sorted(self.tripped), "sag": self.grid_v_pu < 0.999},
                "it": {"gpu_dc_kw": sum(self.rack_dc), "rack_ac_kw": sum(self.rack_ac),
                       "shelf_store_kw": sum(sh.store_kw for sh in self.shelves),
                       "support_kw": sum(self.support_kw), "it_kw": it},
                "mech_kw": self.mech_kw, "losses_kw": losses,
                "ups_battery_kw": {"recharge": sum(u.recharge_kw for u in self.ups.values()),
                                   "smoothing": sum(u.smoothing_kw for u in self.ups.values()),
                                   "frequency_response": self.ffr_delivered_kw,
                                   "frequency_response_target": self.ffr_kw},
                "pue": p / it if it else None,
                "blocks": blocks,
                "smoothing": {k: self.p[k] for k in ("gpu_smoothing", "shelf_storage", "ups_smoothing")},
                "energy_mwh": self.energy_kwh / 1000,
                "events": list(self.events)[-12:],
            }

    def assets(self, ids=None, sheet: str | None = None) -> dict:
        """Live values per asset: [kW, kvar, V, A, % of rating, loss kW, status]."""
        with self.lock:
            el, g = self.el, self.g
            out = {}
            for k in ids or g.order:
                n = g.nodes.get(k)
                if n is None or (sheet and n.get("sheet") != sheet):
                    continue
                st = self.ups[k].status if k in self.ups else ("out of service" if k in el.out_of_service else
                                                                 ("standby" if n["kind"] == "generator" else ""))
                v = el.V[k]
                if n["kind"] == "transformer":
                    v = el.secondary_v(k)
                out[k] = [round(el.P[k], 1), round(el.Q[k], 1), round(v, 1), round(el.I[k], 1),
                          None if el.loading_pct(k) is None else round(el.loading_pct(k), 1), round(el.loss[k], 2), st]
                if k in self.ups:
                    out[k].append(round(self.ups[k].battery.soc * 100, 1))
            return out

    def racks(self) -> list:
        """Every AI rack: [id, DC kW, AC kW, % of max, lowest feed V, state]."""
        with self.lock:
            fg = self.job.failed_gpu[0] if self.job.failed_gpu and self.job.state == "failed" else None
            st = "halted" if self.job.state == "failed" else self.job.state
            return [[r["id"], round(self.rack_dc[i], 2), round(self.rack_ac[i], 2),
                     round(100 * self.rack_dc[i] / r["max_kw"], 1), round(min(self.el.rack_feed_v[i]), 1),
                     "failed" if i == fg else st] for i, r in enumerate(self.g.racks)]

    def rack(self, rid: str) -> dict:
        with self.lock:
            i = self.g.rack_index[rid]
            fg = self.job.failed_gpu[1] if self.job.failed_gpu and self.job.failed_gpu[0] == i else None
            d = rackmod.detail(self.g.racks[i], self.rack_dc[i], self.rack_ac[i], self.shelves[i],
                               [v for v in self.el.rack_feed_v[i]], self.job.state, fg)
            d["phase"] = self.job.phase(self.t)
            d["upstream"] = sorted({u for f in self.g.racks[i]["feeds"] for u in [f["node"], *self.g.upstream(f["node"])]})
            return d

    def rollup(self, level: str) -> dict:
        """Totals at a zoom level: site | block | hall | row | group."""
        with self.lock:
            out: dict = {}
            for i, r in enumerate(self.g.racks):
                key = {"site": "site", "block": f"B{r['block']}", "hall": r["hall"], "row": f"{r['hall']}-{r['row']}",
                       "group": r["group"]}[level]
                o = out.setdefault(key, {"racks": 0, "gpus": 0, "dc_kw": 0.0, "ac_kw": 0.0, "max_kw": 0.0,
                                         "min_feed_v": 1e9})
                o["racks"] += 1
                o["gpus"] += rackmod.GPUS
                o["dc_kw"] += self.rack_dc[i]
                o["ac_kw"] += self.rack_ac[i]
                o["max_kw"] += r["max_kw"]
                o["min_feed_v"] = min(o["min_feed_v"], min(self.el.rack_feed_v[i]))
            for o in out.values():
                o["load_pct"] = 100 * o["dc_kw"] / o["max_kw"]
                o["amps_at_400v"] = o["ac_kw"] * 1000 / (SQRT3 * 400 * 0.99)
            return out


class Runner:
    """Steps a LiveSite in (scaled) real time on a background thread."""

    def __init__(self, site: LiveSite):
        self.site = site
        self.stop_flag = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="live-site", daemon=True)
        self.step_ms = 0.0

    def start(self) -> "Runner":
        self.thread.start()
        return self

    def _loop(self) -> None:
        wall = time.monotonic()
        sim0 = self.site.t
        while not self.stop_flag.is_set():
            target = sim0 + (time.monotonic() - wall) * self.site.p["speed"]
            n = 0
            while self.site.t < target and n < 200:
                a = time.perf_counter()
                self.site.step()
                self.step_ms = 0.9 * self.step_ms + 0.1 * (time.perf_counter() - a) * 1000
                n += 1
            if n >= 200:            # falling behind: drop the backlog rather than spiral
                wall, sim0 = time.monotonic(), self.site.t
            time.sleep(0.01)
