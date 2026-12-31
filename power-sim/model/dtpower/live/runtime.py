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

import datetime as dt
import math
import threading
import time
from collections import deque
from zoneinfo import ZoneInfo

from ..components.power_shelf import PowerShelf
from ..components.supply import Supply
from ..components.ups import UPS
from . import rack as rackmod
from .component import Watch, describe as describe_component
from .electrical import SQRT3, Electrical
from .graph import SiteGraph
from .job import LiveJob
from .scenarios import DEFAULT as DEFAULT_SCENARIO, catalogue, expand
from .workloads import Workloads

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
        self.g = graph or SiteGraph()
        # the site's own defaults (its graph's profile), then the caller's settings
        self.p = {**DEFAULTS, **self.g.profile.get("live", {}), **(params or {})}
        self.el = Electrical(self.g)
        self.watch = Watch()      # traces for the components someone has open
        self.t = 0.0
        self.lock = threading.RLock()
        # the site clock: UTC at t = 0 (settings "clock_utc", ISO), else the wall clock now
        cu = self.p.get("clock_utc")
        self.clock0 = (dt.datetime.fromisoformat(cu) if cu else dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
        # what each pod runs: a starting scenario (scenarios.py, or the site profile's own)
        self.load_scenario(self.p.get("scenario"), announce=False, start=False)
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
        # the MV buses the transmission transformers feed, for the summary's voltages
        self.mv_buses = sorted(k for k, n in self.g.nodes.items() if n["kind"] == "switchboard"
                               and n["v_nom"] > 1000 and not n.get("block"))
        # settle: idle site, a few seconds so the UPS and shelves start from steady state
        for _ in range(int(12.0 / self.p["dt_s"])):
            self.step()
        self.t = 0.0
        self.history.clear()
        self.events.clear()
        if self._to_start:
            label = self.scenarios()[self.scenario]["label"] if self.scenario else "site profile workloads"
            self._start_scenario()
            self.event(f"scenario: {label}")
            self._workload_logs()
        else:
            self.event("site at idle: job not started")

    def _wsum(self, per_rack: list[float]) -> float:
        """A per-rack-entry list summed over real racks (an entry can stand for several)."""
        return sum(v * c for v, c in zip(per_rack, self.g.count))

    # ── settings ─────────────────────────────────────────────────────────────

    def scenarios(self) -> dict[str, dict]:
        return catalogue(self.g.profile.get("live", {}).get("scenarios"))

    def load_scenario(self, name: str | None = None, announce: bool = True, start: bool = True) -> None:
        """Replace every workload with a scenario's mix and start the ones it says are running.

        With no name, a site profile's explicit `live.workloads` list wins (no scenario), then the
        profile's `live.scenario`, then the built-in default."""
        live = self.g.profile.get("live", {})
        if name is None and live.get("workloads"):
            spec, self.scenario = live["workloads"], None
        else:
            cat = self.scenarios()
            name = name or live.get("scenario") or DEFAULT_SCENARIO
            if name not in cat:
                raise KeyError(f"no scenario {name!r}: one of {', '.join(cat)}")
            blocks = sorted({r["block"] for r in self.g.racks})
            spec, self.scenario = expand(cat[name], blocks), name
        self.wl = Workloads(self.g.racks, self.g.count, self._job_params(), spec)
        self.wl.clock = self.utc
        self._logs_seen: dict[int, tuple] = {}      # workload object -> the last log entry copied
        self._to_start = [s["id"] for s in spec if s.get("start")]
        if start:
            self._start_scenario()
        if announce:
            self.event(f"scenario: {self.scenarios()[name]['label']}" if self.scenario else "workloads from the site profile")
            self._workload_logs()

    def utc(self, t: float | None = None) -> dt.datetime:
        return self.clock0 + dt.timedelta(seconds=self.t if t is None else t)

    def _start_scenario(self) -> None:
        for wid in self._to_start:
            w = self.wl.w.get(wid)
            if w and w.get("obj") is not None:
                w["obj"].start(self.t)
        self._to_start = []

    def _local_str(self) -> str:
        tzn = self.g.profile.get("live", {}).get("tz", "UTC")
        return self.utc().astimezone(ZoneInfo(tzn)).strftime("%a %H:%M ") + tzn

    @property
    def job(self) -> LiveJob:
        """The first training job: what the single-job views and commands show."""
        return self.wl.primary()

    def _job_params(self) -> dict:
        return {k: self.p[k] for k in ("iteration_s", "desync_ms", "init_s", "ckpt_every_s", "ckpt_s",
                                       "restart_s")} | self._gpu()

    def _job_summary(self) -> dict:
        """The first training job, for the single-job readouts: its own racks and GPUs, not the site's."""
        j = self.job
        w = next((w for w in self.wl.w.values() if w.get("obj") is j), None)
        ris = w["racks"] if w else []
        racks = sum(self.g.count[i] for i in ris)
        fg = None
        if j.failed_gpu and j.failed_gpu[0] < len(ris):
            fg = {"rack": self.g.racks[ris[j.failed_gpu[0]]]["id"], "gpu": j.failed_gpu[1]}
        return {"state": j.state, "phase": j.phase(self.t), "iteration": j.iteration, "failed_gpu": fg,
                "racks": racks, "gpus": racks * rackmod.GPUS}

    def _workload_logs(self) -> None:
        """Copy new lines from every workload's own log into the site's events."""
        for w in self.wl.w.values():
            o = w.get("obj")
            if o is None:
                continue
            if not o.log or self._logs_seen.get(id(o)) is o.log[-1]:
                continue
            last = self._logs_seen.get(id(o))
            start = next((k + 1 for k in range(len(o.log) - 1, -1, -1) if o.log[k] is last), 0)
            for _, text in o.log[start:]:
                self.event(f"{w['label']}: {text}" if len(self.wl.w) > 1 else text)
            self._logs_seen[id(o)] = o.log[-1]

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
            for w in self.wl.of_kind("training"):
                w["obj"].set(**self._job_params())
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
            wid = a.get("workload")
            if cmd in ("start", "stop") and wid and wid in self.wl.w and self.wl.w[wid]["type"] == "inference":
                o = self.wl.w[wid]["obj"]
                o.start(t) if cmd == "start" else o.stop(t)
            elif cmd in ("start", "stop", "checkpoint"):
                for w in self.wl.of_kind("training", wid):
                    getattr(w["obj"], cmd)(t)
            elif cmd == "fail":
                rack = self.g.rack_index.get(a.get("rack")) if a.get("rack") else None
                if rack is not None:
                    wid, k = self.wl.where[rack]
                    if self.wl.w[wid]["type"] == "training":
                        self.wl.w[wid]["obj"].fail(t, k, a.get("gpu"))
                else:
                    for w in self.wl.of_kind("training", wid):
                        if w["obj"].n:
                            w["obj"].fail(t, None, a.get("gpu"))
                            break
            elif cmd == "serve":            # start (on) or drain (off) inference workloads
                for w in self.wl.of_kind("inference", wid):
                    w["obj"].start(t) if a.get("on", True) else w["obj"].stop(t)
            elif cmd == "load":             # offered load, % of the serving racks' capacity
                for w in self.wl.of_kind("inference", wid):
                    w["obj"].p["load_pct"] = max(0.0, min(150.0, float(a.get("load_pct", 60))))
                self.event(f"inference load set to {a.get('load_pct')} % of capacity" + (f" on {wid}" if wid else ""))
            elif cmd == "surge":
                for w in self.wl.of_kind("inference", wid):
                    w["obj"].set_surge(t, float(a.get("pct", 50)), float(a.get("duration_s", 60)))
            elif cmd == "clock":            # jump the site clock: {"utc": ISO} or {"local_hour": 14.5}
                try:
                    if a.get("utc"):
                        new = dt.datetime.fromisoformat(a["utc"]).astimezone(dt.timezone.utc)
                    else:
                        tz = ZoneInfo(self.g.profile.get("live", {}).get("tz", "UTC"))
                        loc = self.utc().astimezone(tz)
                        h = float(a.get("local_hour", 12)) % 24
                        new = loc.replace(hour=int(h), minute=int(h % 1 * 60), second=0, microsecond=0)
                        new = new.astimezone(dt.timezone.utc)
                except (ValueError, KeyError) as e:
                    return {"ok": False, "error": str(e)}
                self.clock0 = new - dt.timedelta(seconds=self.t)
                self.event(f"site clock set to {self._local_str()}")
                return {"ok": True}
            elif cmd == "scenario":
                try:
                    self.load_scenario(a.get("name"))
                except KeyError as e:
                    return {"ok": False, "error": str(e.args[0])}
                return {"ok": True, "scenario": self.scenario}
            elif cmd == "assign":
                try:
                    msg = self.wl.assign(int(a["pod"]), a["workload"], a.get("type"), a.get("label"))
                except (KeyError, ValueError) as e:
                    return {"ok": False, "error": str(e)}
                self.event(msg + " (a real scheduler would restart a training job that changes size)")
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
            self._workload_logs()
            return {"ok": True}

    def trip(self, tx: str) -> None:
        """Lose a transmission transformer (every winding of it): each board it fed
        opens its incomer and closes its normally open alternative incomer."""
        N = self.g.nodes
        windings = [k for k, n in N.items() if k == tx or n.get("unit") == tx]
        out = set(windings)
        sec = tx.rsplit("-", 1)[-1]
        if f"GRID-{sec}" in N and len(sec) == 1 and not any(n.get("unit") for n in N.values()):
            out.add(f"GRID-{sec}")          # one line per transformer: the line goes with it
        moved = []
        for w in windings:
            for inc in [k for k, n in N.items() if n["kind"] == "breaker" and k.startswith("CB-MV-INC-")
                        and any(x["id"] == w for x in n["sources"])]:
                out.add(inc)
                for board in [k for k, n in N.items() if any(x["id"] == inc for x in n["sources"])]:
                    tie = [x for x in N[board]["sources"] if x.get("normally_open")]
                    if tie:
                        self.g.switch(board, tie[0]["id"], True)
                        self.g.switch(board, inc, False)
                        via = N[tie[0]["id"]]["sources"]
                        moved.append((board, via[0]["id"] if via else "?"))
                    else:
                        moved.append((board, None))
        self.el.out_of_service |= out
        self.tripped.add(tx)
        if not moved:
            self.event(f"{tx} tripped")
        for board, via in moved:
            b = board.removeprefix("MV-SWBD-")
            self.event(f"{tx} tripped: MV board {b} moved to {via}" if via else
                       f"{tx} tripped: board {b} has no alternative incomer; its blocks run on battery")

    def restore(self) -> None:
        self.el.out_of_service.clear()
        self.g.closed.clear()
        self.g.opened.clear()
        self.g.rebuild()
        self.tripped.clear()
        self.event("intake restored: all transmission transformers in service, bus couplers open")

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
            self.wl.step(self.t, dt)
            self._workload_logs()
            for i, r in enumerate(self.g.racks):
                dc = self.wl.level(i) * r["max_kw"]
                self.rack_dc[i] = dc
                self.rack_ac[i] = self.shelves[i].step(dc, dth, True)
            sf = self.p["support_factor"]
            for j, s in enumerate(self.g.support):
                self.support_kw[j] = s["typical_kw"] * sf
            # 3: plant follows the heat
            heat = self._wsum(self.rack_ac) + sum(self.support_kw)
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
            self.watch.sample(self)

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
        return [round(self.t, 2), round(grid_kw, 1), round(self._wsum(self.rack_dc), 1), round(self._wsum(self.rack_ac), 1),
                round(self.mech_kw, 1), round(self.freq, 4), round(self.ffr_kw, 1),
                round(self.el.V.get(self.mv_buses[0], 0) if self.mv_buses else 0, 1), self.job.state]

    # ── views ────────────────────────────────────────────────────────────────

    def summary(self) -> dict:
        with self.lock:
            el, g = self.el, self.g
            grid = [r for r in g.roots if g.nodes[r]["kind"] == "utility_supply"]
            p = sum(el.P[r] for r in grid)
            q = sum(el.Q[r] for r in grid)
            s = math.hypot(p, q)
            mv = self.mv_buses
            losses = {"shelves": self._wsum([sh.loss_kw for sh in self.shelves]),
                      "busways_cables": sum(el.loss[k] for k in g.order if g.nodes[k]["kind"] not in ("ups", "transformer")),
                      "ups": sum(el.loss[k] for k in g.ups),
                      "transformers": sum(el.loss[k] for k in g.order if g.nodes[k]["kind"] == "transformer")}
            blocks = {}
            for b in g.blocks:
                ris = [i for i, r in enumerate(g.racks) if r["block"] == b]
                ups = [u for u in g.ups if g.nodes[u]["block"] == b]
                blocks[f"B{b}"] = {
                    "rack_dc_kw": sum(self.rack_dc[i] * g.count[i] for i in ris),
                    "rack_ac_kw": sum(self.rack_ac[i] * g.count[i] for i in ris),
                    "support_kw": sum(self.support_kw[j] for j, x in enumerate(g.support) if x["block"] == b),
                    "mech_kw": sum(self.plant_kw[k] for k in g.plant if g.nodes[k]["block"] == b),
                    "ups_soc_pct": sum(self.ups[u].battery.soc for u in ups) / len(ups) * 100 if ups else None,
                    "ups_status": sorted({self.ups[u].status for u in ups}),
                }
            it = self._wsum(self.rack_ac) + sum(self.support_kw)
            return {
                "t": round(self.t, 2), "speed": self.p["speed"],
                "job": self._job_summary(),
                "grid": {"kw": p, "kvar": q, "kva": s, "pf": p / s if s else 1.0, "freq_hz": self.freq,
                         "v_110kv": el.V.get(grid[0], 0) if grid else 0, "v_11kv_a": el.V.get(mv[0], 0) if mv else 0,
                         "v_11kv_b": el.V.get(mv[-1], 0) if mv else 0, "ffr_kw": self.ffr_kw,
                         "freq_event": self.freq_replay["name"] if self.freq_replay else None,
                         "tripped": sorted(self.tripped), "sag": self.grid_v_pu < 0.999},
                "it": {"gpu_dc_kw": self._wsum(self.rack_dc), "rack_ac_kw": self._wsum(self.rack_ac),
                       "shelf_store_kw": self._wsum([sh.store_kw for sh in self.shelves]),
                       "support_kw": sum(self.support_kw), "it_kw": it},
                "mech_kw": self.mech_kw, "losses_kw": losses,
                "ups_battery_kw": {"recharge": sum(u.recharge_kw for u in self.ups.values()),
                                   "smoothing": sum(u.smoothing_kw for u in self.ups.values()),
                                   "frequency_response": self.ffr_delivered_kw,
                                   "frequency_response_target": self.ffr_kw},
                "pue": p / it if it else None,
                "workloads": self.wl.summary(self.t, self.rack_dc, rackmod.GPUS),
                "scenario": self.scenario,
                "clock": {"utc": self.utc().isoformat(timespec="seconds"), "local": self._local_str(),
                          "tz": self.g.profile.get("live", {}).get("tz", "UTC")},
                "scenarios": [{"id": k, "label": v.get("label", k), "note": v.get("note", "")}
                              for k, v in self.scenarios().items()],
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
            out = []
            for i, r in enumerate(self.g.racks):
                wid, st, failed = self.wl.rack_state(i)
                out.append([r["id"], round(self.rack_dc[i], 2), round(self.rack_ac[i], 2),
                            round(100 * self.rack_dc[i] / r["max_kw"], 1), round(min(self.el.rack_feed_v[i]), 1),
                            "failed" if failed else st, wid])
            return out

    def rack(self, rid: str) -> dict:
        with self.lock:
            i = self.g.rack_index[rid]
            wid, k = self.wl.where[i]
            w = self.wl.w[wid]
            o = w.get("obj")
            if w["type"] == "training":
                fg = o.failed_gpu[1] if o.failed_gpu and o.failed_gpu[0] == k else None
                state, phase = o.state, o.phase(self.t)
            else:
                fg, state = None, (o.state if o else "idle")
                phase = "serving" if state == "serving" else state
            d = rackmod.detail(self.g.racks[i], self.rack_dc[i], self.rack_ac[i], self.shelves[i],
                               [v for v in self.el.rack_feed_v[i]], state, fg)
            d["phase"] = phase
            d["workload"] = {"id": wid, "type": w["type"], "label": w["label"]}
            d["upstream"] = sorted({u for f in self.g.racks[i]["feeds"] for u in [f["node"], *self.g.upstream(f["node"])]})
            return d

    def component(self, cid: str) -> dict:
        """One component's model, parameters, state, characteristic curve and trace (component.py)."""
        return describe_component(self, cid)

    def rollup(self, level: str) -> dict:
        """Totals at a zoom level: site | block | hall | row | group."""
        with self.lock:
            out: dict = {}
            for i, r in enumerate(self.g.racks):
                key = {"site": "site", "block": f"B{r['block']}", "hall": r["hall"], "row": f"{r['hall']}-{r['row']}",
                       "group": r["group"]}[level]
                o = out.setdefault(key, {"racks": 0, "gpus": 0, "dc_kw": 0.0, "ac_kw": 0.0, "max_kw": 0.0,
                                         "min_feed_v": 1e9})
                c = self.g.count[i]
                o["racks"] += c
                o["gpus"] += rackmod.GPUS * c
                o["dc_kw"] += self.rack_dc[i] * c
                o["ac_kw"] += self.rack_ac[i] * c
                o["max_kw"] += r["max_kw"] * c
                o["min_feed_v"] = min(o["min_feed_v"], min(self.el.rack_feed_v[i]))
                o["lv_v"] = self.g.nodes[r["feeds"][0]["node"]].get("v_nom", 400.0) if r.get("feeds") else 400.0
            for o in out.values():
                o["load_pct"] = 100 * o["dc_kw"] / o["max_kw"]
                o["amps"] = o["ac_kw"] * 1000 / (SQRT3 * o["lv_v"] * 0.99)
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
        speed = self.site.p["speed"]
        while not self.stop_flag.is_set():
            if self.site.p["speed"] != speed:   # re-anchor, or a slower speed leaves the target behind sim time
                wall, sim0, speed = time.monotonic(), self.site.t, self.site.p["speed"]
            target = sim0 + (time.monotonic() - wall) * speed
            n = 0
            while self.site.t < target and n < 200:
                a = time.perf_counter()
                self.site.step()
                self.step_ms = 0.9 * self.step_ms + 0.1 * (time.perf_counter() - a) * 1000
                n += 1
            if n >= 200:            # falling behind: drop the backlog rather than spiral
                wall, sim0 = time.monotonic(), self.site.t
            time.sleep(0.01)
