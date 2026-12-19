"""A synchronous PyTorch training job across a fleet of GPU racks, as power.

Data-parallel training steps every GPU in lock-step: all of them compute the
forward and backward pass together, all of them wait on the gradient
all-reduce together, all of them run the optimizer together. So the racks do
not average each other out the way independent inference jobs do; the whole
fleet swings as one load, once per iteration, and drops together at every
checkpoint, failure and job end. That is what this component models.

Each iteration is three phases, each a fraction of the iteration time at a
fraction of rack maximum power:

    compute     forward and backward pass          high (dense GEMMs)
    comm        exposed collective communication   low  (GPUs wait on the fabric)
    optimizer   optimizer step                     a short dip (bandwidth-bound)

Around the iterations, a job timeline: idle, initialisation (loading weights,
building process groups), training, a synchronous checkpoint every so often, an
optional failure followed by a restart, and the end of the job.

Calibration. The compute and optimizer levels come from our own single-GPU
B300 measurement (gpu-power-lab, rung R1, Llama-3.1 8B full fine-tune, bf16):
the full step averaged 95 % of the 1100 W limit, fwd/bwd held ~97 %, and the
optimizer phase pulled instantaneous power down to ~59 % (5th percentile,
645 W). A single GPU has no collectives, so the comm level and the comm
fraction are estimates to calibrate at node and cluster scale (rung R3, not
yet run). Rack figures include CPUs, NICs, switches and fans, which swing less
than the GPUs; the defaults put the rack's compute level a little below the
GPU's for that reason. ``verified: false`` throughout.

GPU power smoothing. Blackwell Ultra (GB300) racks add controls that act at
the GPU: a power floor (a hardware "power burner" holds power up rather than
let it fall below the floor while the job runs), and limits on how fast power
may ramp up and down (NVML exposes ramp rates in mW/s, a hysteresis and a
percentage floor; nvidia-smi ``power-smoothing``). NVIDIA publishes no
defaults. Microsoft, NVIDIA and OpenAI (arXiv 2508.14318) allow a floor of up
to 90 % of TDP on GB200 and used 65 % in a microbenchmark. Ramp-down is held
by burning; ramp-up is held by throttling, which costs a little time. Both are
modelled here, with what they cost: burned energy and throttled work.

Racks are split into up to eight groups whose iterations are offset across a
spread (``desync_ms``) to represent stragglers; at 0 they are in perfect
lock-step, the worst case for the grid.

Times inside the component are seconds from ``origin_h`` (the start of the
run), set by the simulation.
"""

from __future__ import annotations

from ..engine import clamp
from ..params import field, resolve

# Per rack. max_kw is the published or estimated rack maximum; idle_kw is our
# estimate. gpus is per rack. Provenance as in gpu_load.SERVERS.
RACKS = {
    "gb200-nvl72": {"label": "GB200 NVL72", "max_kw": 132.0, "idle_kw": 33.0, "gpus": 72,
                    "provenance": {"source": "Published rack figures 120-132 kW", "verified": False,
                                   "note": "idle_kw estimated"}},
    "gb300-nvl72": {"label": "GB300 NVL72", "max_kw": 135.0, "idle_kw": 40.0, "gpus": 72,
                    "provenance": {"source": "Lenovo: 135 kW TDP, 155 kW peak; HPE/Supermicro 132 kW. GPU up to "
                                             "1.4 kW (NVIDIA). Idle: NVIDIA says racks swing from about 30 % at idle",
                                   "verified": False, "note": "idle_kw = 30 % of max, an estimate"}},
    "gb300-nvl72-142": {"label": "GB300 NVL72, 142 kW (RD110 design load)", "max_kw": 142.0, "idle_kw": 42.6,
                        "gpus": 72,
                        "provenance": {"source": "Schneider Electric RD110 one-line, 'AI racks (142 kW)'; NVIDIA "
                                                 "Enterprise RA NVL72 AI Factory, 'up to 142 kW per rack'",
                                       "verified": False, "note": "idle_kw = 30 % of max, an estimate"}},
    "vr200-nvl72-maxq": {"label": "Vera Rubin NVL72, Max-Q", "max_kw": 190.0, "idle_kw": 45.0, "gpus": 72,
                         "provenance": {"source": "Supply-chain estimate ~190 kW per rack", "verified": False,
                                        "note": "idle_kw estimated"}},
    "vr200-nvl72-maxp": {"label": "Vera Rubin NVL72, Max-P", "max_kw": 230.0, "idle_kw": 45.0, "gpus": 72,
                         "provenance": {"source": "Supply-chain estimate ~230 kW per rack", "verified": False,
                                        "note": "idle_kw estimated"}},
    "dgx-b300": {"label": "DGX B300 node (8 GPUs)", "max_kw": 14.5, "idle_kw": 3.6, "gpus": 8,
                 "provenance": {"source": "Colfax DGX B300 listing, 14.5 kW at the busbar", "verified": False,
                                "note": "idle_kw estimated"}},
}

GROUPS = 8
EPS = 1e-9


class TrainingJob:
    id = "train"
    label = "Training job (GPU racks)"
    kind = "gpu_rack"
    kind_proposed = True     # IndustroML has `server` and `load`, but no rack-scale IT kind
    role = "load"
    ports = [{"name": "IN", "medium": "dc_lv"}]
    schema = [
        field("rack", "Rack type", kind="select", default="gb300-nvl72",
              options=[{"value": k, "label": v["label"]} for k, v in RACKS.items()]),
        field("racks", "Racks in the job", default=8, unit="racks", min=1, max=2000, step=1),
        # iteration
        field("iteration_s", "Iteration time", default=2.0, unit="s", min=0.1, max=60, step=0.1,
              help="One optimizer step of the whole job: forward, backward, all-reduce, optimizer."),
        field("compute_frac_pct", "Compute share of the iteration", default=75, unit="%", min=10, max=100, step=1),
        field("optimizer_frac_pct", "Optimizer share of the iteration", default=5, unit="%", min=0, max=30, step=1,
              help="The rest of the iteration, after compute and optimizer, is exposed communication."),
        field("compute_pct", "Power while computing", default=93, unit="% of rack max", min=30, max=110, step=1,
              help="Calibrated from a single B300 at 95-97 % of its power limit; the rack's CPUs and fans swing less."),
        field("comm_pct", "Power during communication", default=45, unit="% of rack max", min=10, max=100, step=1,
              help="GPUs wait on the collectives: 75, 50 or 20 % of TDP depending on the model (ASPLOS'24). "
                   "Calibrate at node scale."),
        field("optimizer_pct", "Power during the optimizer step", default=60, unit="% of rack max", min=10, max=100, step=1,
              help="Measured on a single B300: ~59 % of its limit."),
        field("desync_ms", "Spread between racks", default=0, unit="ms", min=0, max=2000, step=10,
              help="Iteration offset across the fleet. 0 is perfect lock-step, the worst case."),
        # timeline
        field("start_s", "Job starts at", default=10, unit="s", min=0, max=86400, step=1),
        field("init_s", "Initialisation", default=30, unit="s", min=0, max=3600, step=1),
        field("init_pct", "Power during initialisation", default=35, unit="% of rack max", min=0, max=100, step=1,
              advanced=True),
        field("ckpt_every_s", "Checkpoint every", default=0, unit="s of training", min=0, max=86400, step=10,
              help="0: no checkpoints."),
        field("ckpt_s", "Checkpoint duration", default=20, unit="s", min=1, max=3600, step=1),
        field("ckpt_pct", "Power during a checkpoint", default=30, unit="% of rack max", min=0, max=100, step=1,
              advanced=True),
        field("fail_at_s", "Job fails at", default=0, unit="s", min=0, max=86400, step=1,
              help="0: no failure. On failure every GPU drops to idle at once, then the job restarts."),
        field("restart_s", "Restart delay", default=60, unit="s", min=1, max=7200, step=1),
        field("end_s", "Job ends at", default=0, unit="s", min=0, max=86400, step=1, help="0: runs to the end."),
        # GPU power smoothing
        field("floor_enabled", "GPU power floor", kind="toggle", default=False,
              help="While the job runs, the GPUs burn power rather than fall below the floor."),
        field("floor_pct", "Power floor", default=65, unit="% of rack max", min=0, max=100, step=1),
        field("ramp_up_enabled", "Limit ramp-up rate", kind="toggle", default=False,
              help="The GPUs are throttled while power climbs, which costs a little time."),
        field("ramp_up_pct_s", "Ramp-up limit", default=50, unit="% of max per s", min=1, max=1000, step=1),
        field("ramp_down_enabled", "Limit ramp-down rate", kind="toggle", default=False,
              help="Power falls no faster than this; the GPUs burn the difference."),
        field("ramp_down_pct_s", "Ramp-down limit", default=20, unit="% of max per s", min=1, max=1000, step=1),
        field("cap_enabled", "Power cap", kind="toggle", default=False),
        field("cap_pct", "Cap level", default=90, unit="% of rack max", min=20, max=100, step=1),
    ]

    def __init__(self, params: dict | None = None):
        self.p = resolve(self.schema, params)
        self.spec = RACKS[self.p["rack"]]
        self.origin_h = 0.0
        self.reset()

    # ── timeline ─────────────────────────────────────────────────────────────

    def _timeline(self, horizon_s: float = 86400.0) -> list[tuple[float, float, str]]:
        """(start_s, end_s, state) segments, state in idle | init | train | ckpt."""
        p = self.p
        segs: list[tuple[float, float, str]] = []
        t = p["start_s"]
        end = p["end_s"] if p["end_s"] > 0 else horizon_s
        fail = p["fail_at_s"] if p["fail_at_s"] > 0 else None
        if t > 0:
            segs.append((0.0, t, "idle"))

        def add(a, b, state):
            b = min(b, end)
            if fail is not None and a < fail < b:
                segs.append((a, fail, state))
                return fail, True
            if b > a:
                segs.append((a, b, state))
            return b, False

        while t < end:
            t, failed = add(t, t + p["init_s"], "init")
            if failed:
                segs.append((fail, min(fail + p["restart_s"], end), "idle"))
                t, fail = fail + p["restart_s"], None
                continue
            while t < end:
                run = p["ckpt_every_s"] if p["ckpt_every_s"] > 0 else end - t
                t, failed = add(t, t + run, "train")
                if failed:
                    break
                if p["ckpt_every_s"] <= 0 or t >= end:
                    break
                t, failed = add(t, t + p["ckpt_s"], "ckpt")
                if failed:
                    break
            if failed:
                segs.append((fail, min(fail + p["restart_s"], end), "idle"))
                t, fail = fail + p["restart_s"], None
                continue
            break
        if end < horizon_s:
            segs.append((end, horizon_s, "idle"))
        return segs

    def reset(self) -> None:
        p = self.p
        T = p["iteration_s"]
        fc = p["compute_frac_pct"] / 100
        fo = min(p["optimizer_frac_pct"] / 100, 1 - fc)
        fm = max(0.0, 1 - fc - fo)
        # iteration phases: (duration s, level as a fraction of rack max)
        self.phases = [(fc * T, p["compute_pct"] / 100), (fm * T, p["comm_pct"] / 100),
                       (fo * T, p["optimizer_pct"] / 100)]
        self.phases = [(d, lv) for d, lv in self.phases if d > EPS]
        self.iter_energy = sum(d * lv for d, lv in self.phases)    # fraction-seconds per iteration
        self.idle_frac = self.spec["idle_kw"] / self.spec["max_kw"]
        self.timeline = self._timeline()
        g = min(GROUPS, int(p["racks"]))
        spread = p["desync_ms"] / 1000
        self.offsets = [spread * (i / (g - 1) - 0.5) if g > 1 else 0.0 for i in range(g)]
        self.y = None                 # smoothed level, fraction of max, per group
        self.kw = self.demand_kw = 0.0
        self.state = "idle"
        self.burn_kwh = 0.0           # energy burned by the floor and the ramp-down limit
        self.throttled_kwh = 0.0      # energy the ramp-up limit and the cap held back
        self.capped_kwh = 0.0
        self.compute_kwh = 0.0        # energy at the compute level: the work rate's yardstick
        self.peak_kw = 0.0

    # ── power ────────────────────────────────────────────────────────────────

    def _iter_integral(self, x: float) -> float:
        """Integral of the iteration profile from phase 0 to x seconds (x >= 0)."""
        T = self.p["iteration_s"]
        n, r = divmod(x, T)
        acc = n * self.iter_energy
        for d, lv in self.phases:
            if r <= d:
                return acc + r * lv
            acc += d * lv
            r -= d
        return acc

    def _level_integral(self, a: float, b: float, offset: float) -> float:
        """Integral of demand, as a fraction of rack max, from a to b seconds."""
        p = self.p
        out = 0.0
        for s0, s1, state in self.timeline:
            if s1 <= a:
                continue
            if s0 >= b:
                break
            lo, hi = max(a, s0), min(b, s1)
            if state == "train":
                # phase runs from the start of the segment; an offset (a straggler)
                # shifts it, and before its first iteration a lagging group idles
                # at the comm level, waiting.
                x0, x1 = lo - s0 - offset, hi - s0 - offset
                if x1 <= 0:
                    out += (hi - lo) * p["comm_pct"] / 100
                    continue
                if x0 < 0:
                    out += -x0 * p["comm_pct"] / 100
                    x0 = 0.0
                out += self._iter_integral(x1) - self._iter_integral(x0)
            else:
                lv = {"idle": self.idle_frac, "init": p["init_pct"] / 100, "ckpt": p["ckpt_pct"] / 100}[state]
                out += (hi - lo) * max(lv, self.idle_frac)
        return out

    def state_at(self, s: float) -> str:
        for s0, s1, state in self.timeline:
            if s0 <= s < s1:
                return state
        return "idle"

    def step(self, t: float, dt: float, price: float = 0.0) -> float:
        p = self.p
        a = (t - self.origin_h) * 3600
        dts = dt * 3600
        b = a + dts
        self.state = self.state_at(a)
        running = self.state != "idle"
        ups = p["ramp_up_pct_s"] / 100 * dts
        downs = p["ramp_down_pct_s"] / 100 * dts
        cap = p["cap_pct"] / 100 if p["cap_enabled"] else None
        if self.y is None:
            self.y = [None] * len(self.offsets)
        dem_sum = out_sum = burn = held = capped = 0.0
        for g, off in enumerate(self.offsets):
            d = self._level_integral(a, b, off) / dts
            target = d
            if cap is not None and target > cap:
                capped += target - cap
                target = cap
            if p["floor_enabled"] and running:
                target = max(target, p["floor_pct"] / 100)
            y = self.y[g]
            if y is None:
                y = target
            if p["ramp_up_enabled"] and target > y + ups:
                target = y + ups
            if p["ramp_down_enabled"] and target < y - downs:
                target = y - downs
            self.y[g] = target
            dem_sum += d
            out_sum += target
            ref = min(d, cap) if cap is not None else d
            burn += max(0.0, target - ref)
            held += max(0.0, ref - target)
        k = self.spec["max_kw"] * p["racks"] / len(self.offsets)
        self.demand_kw = dem_sum * k
        self.kw = out_sum * k
        self.burn_kwh += burn * k * dt
        self.throttled_kwh += held * k * dt
        self.capped_kwh += capped * k * dt
        self.compute_kwh += self.demand_kw * dt if self.state == "train" else 0.0
        self.peak_kw = max(self.peak_kw, self.kw)
        return self.kw

    def observe(self, reading: dict, dt: float) -> float:
        self.kw = self.demand_kw = float(reading["kw"])
        return self.kw

    @property
    def max_kw(self) -> float:
        return self.spec["max_kw"] * self.p["racks"]

    def snapshot(self) -> dict:
        return {
            "kw": self.kw,
            "demand_kw": self.demand_kw,
            "state": self.state,
            "max_kw": self.max_kw,
            "burn_kwh": self.burn_kwh,
            "throttled_kwh": self.throttled_kwh,
            "capped_kwh": self.capped_kwh,
            "rack_label": self.spec["label"],
        }
