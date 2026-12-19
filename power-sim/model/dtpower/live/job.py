"""A training job you can drive live: start it, checkpoint it, fail a GPU, stop it.

The batch TrainingJob component lays its whole timeline out from its settings.
Live, the timeline is made as it goes, by commands and by the job's own
checkpoint clock, so this keeps a state machine and borrows the component's
iteration waveform (three phases per iteration) and its smoothing rules.

Racks are held in eight phase groups, as TrainingJob does: in lock-step every
group is identical; with a desync spread each group runs offset in time.
"""

from __future__ import annotations

import hashlib

from ..components.training_job import RACKS, TrainingJob

GROUPS = 8
STATES = ("idle", "init", "train", "ckpt", "failed")


class LiveJob:
    def __init__(self, n_racks: int, rack: str = "gb300-nvl72-142", params: dict | None = None):
        self.n = n_racks
        self.helper = TrainingJob({"rack": rack, "racks": 1, **(params or {})})
        self.p = self.helper.p
        self.spec = RACKS[rack]
        self.idle = self.spec["idle_kw"] / self.spec["max_kw"]
        self.group = [i % GROUPS for i in range(n_racks)]
        self.state, self.t_state, self.since_ckpt = "idle", 0.0, 0.0
        self.iteration = 0
        self.failed_gpu: tuple[int, int] | None = None     # (rack index, gpu 0-71)
        self.y = [None] * GROUPS
        self.levels = [self.idle] * GROUPS
        self.demand = [self.idle] * GROUPS
        self.train_t0 = 0.0
        self.log: list[tuple[float, str]] = []

    # ── commands ─────────────────────────────────────────────────────────────

    def set(self, **params) -> None:
        for k, v in params.items():
            if k in self.p:
                self.p[k] = v
        self.helper.p.update(self.p)
        self.helper.reset()

    def _go(self, state: str, t: float, why: str) -> None:
        self.state, self.t_state = state, 0.0
        if state == "train":
            self.train_t0 = t
        self.log.append((t, why))
        del self.log[:-50]

    def start(self, t: float) -> None:
        if self.state in ("idle",):
            self.failed_gpu = None
            self._go("init", t, "job started: loading weights and building process groups")

    def stop(self, t: float) -> None:
        self._go("idle", t, "job stopped")

    def checkpoint(self, t: float) -> None:
        if self.state == "train":
            self.since_ckpt = 0.0
            self._go("ckpt", t, "checkpoint: every GPU pauses to write state")

    def fail(self, t: float, rack: int | None = None, gpu: int | None = None) -> None:
        if self.state in ("train", "ckpt", "init"):
            if rack is None:
                h = int(hashlib.sha1(f"{t:.3f}".encode()).hexdigest(), 16)
                rack, gpu = h % self.n, (h // self.n) % 72
            self.failed_gpu = (rack, gpu if gpu is not None else 0)
            self._go("failed", t, f"GPU {self.failed_gpu[1]} in rack {rack} failed: every GPU in the job stops")

    # ── stepping ─────────────────────────────────────────────────────────────

    def _offsets(self) -> list[float]:
        spread = self.p["desync_ms"] / 1000
        return [spread * (g / (GROUPS - 1) - 0.5) for g in range(GROUPS)]

    def step(self, t: float, dt: float) -> list[float]:
        """Advance dt seconds; return each phase group's level, as a fraction of rack max."""
        p = self.p
        self.t_state += dt
        # the job's own clock
        if self.state == "init" and self.t_state >= p["init_s"]:
            self.since_ckpt = 0.0
            self._go("train", t, "training")
        elif self.state == "train":
            self.since_ckpt += dt
            if p["ckpt_every_s"] > 0 and self.since_ckpt >= p["ckpt_every_s"]:
                self.checkpoint(t)
        elif self.state == "ckpt" and self.t_state >= p["ckpt_s"]:
            self._go("train", t, "training resumed after the checkpoint")
        elif self.state == "failed" and self.t_state >= p["restart_s"]:
            self._go("init", t, "restarting from the last checkpoint")

        running = self.state in ("init", "train", "ckpt")
        ups = p["ramp_up_pct_s"] / 100 * dt
        downs = p["ramp_down_pct_s"] / 100 * dt
        cap = p["cap_pct"] / 100 if p["cap_enabled"] else None
        fixed = {"idle": self.idle, "failed": self.idle, "init": p["init_pct"] / 100,
                 "ckpt": p["ckpt_pct"] / 100}.get(self.state)
        T = p["iteration_s"]
        for g, off in enumerate(self._offsets()):
            if fixed is not None:
                d = max(fixed, self.idle)
            else:
                a = t - dt - self.train_t0 - off
                b = t - self.train_t0 - off
                if b <= 0:
                    d = p["comm_pct"] / 100
                else:
                    a = max(a, 0.0)
                    d = (self.helper._iter_integral(b) - self.helper._iter_integral(a)) / (b - a) if b > a else \
                        p["comm_pct"] / 100
            self.demand[g] = d
            target = d
            if cap is not None:
                target = min(target, cap)
            if p["floor_enabled"] and running:
                target = max(target, p["floor_pct"] / 100)
            y = self.y[g] if self.y[g] is not None else target
            if p["ramp_up_enabled"] and target > y + ups:
                target = y + ups
            if p["ramp_down_enabled"] and target < y - downs:
                target = y - downs
            self.y[g] = target
            self.levels[g] = target
        if self.state == "train":
            self.iteration = int((t - self.train_t0) // T)
        return self.levels

    def rack_level(self, i: int) -> float:
        return self.levels[self.group[i]]

    def phase(self, t: float) -> str:
        """compute | comm | optimizer, while training."""
        if self.state != "train":
            return self.state
        x = (t - self.train_t0) % self.p["iteration_s"]
        for name, (d, _) in zip(("compute", "comm", "optimizer"), self.helper.phases):
            if x < d:
                return name
            x -= d
        return "optimizer"
