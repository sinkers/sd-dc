"""What each pod is running: training jobs, vLLM inference serving, or nothing.

A pod is a block of the site graph (an RD110 block, a Hypercube). Every pod belongs to one
workload; a workload is one of

    training   a LiveJob over its pods' racks (start, checkpoint, fail a GPU, stop), in lock-step
    inference  vLLM-style serving (LiveInference): requests arrive, are prefilled, then decoded with
               continuous batching; rack power follows how busy prefill and decode are
    idle       racks at idle power

Pods can be moved between workloads while the site runs; a training job that gains or loses
pods keeps its state (a real scheduler would restart it; the "assign" command says so).
"""

from __future__ import annotations

import math
import random

from ..components.training_job import RACKS
from .job import LiveJob
from .traffic import Traffic

TYPES = ("training", "inference", "idle")

# vLLM serving on one NVL72 rack. Every figure is an estimate to be replaced with a measured
# `vllm bench serve` run on the rack and model in question; the shape (prefill compute-bound near full
# power, decode memory-bound well below it) is the robust part.
INFER_DEFAULTS = {
    "model": "70B-class dense model, FP8, tensor parallel 8 (9 vLLM engines per NVL72 rack)",
    "prefill_tok_s": 1.2e6,       # per rack, prompt tokens per second at full prefill (estimate)
    "decode_tok_s": 3.0e5,        # per rack, output tokens per second at full batch (estimate)
    "per_seq_tok_s": 60.0,        # one sequence's decode speed when the batch is not full (~16 ms ITL)
    "max_seqs": 4608,             # per rack: 9 engines x max_num_seqs 512
    "engines": 9,                 # per rack
    "prompt_tokens": 1500,
    "output_tokens": 300,
    "load_pct": 60.0,             # offered requests as % of the rack's sustainable request rate
    "burst_pct": 15.0,            # slow random swing in the arrival rate, +- % (traffic is not Poisson-flat)
    "traffic": None,              # time of day: {"shape": "office", "regions": "au" | {"au": .5, "sea": .5}};
                                  # with it, load_pct is the load at the week's busiest hour (traffic.py)
    "prefill_power": 0.95,        # fraction of rack max (above idle) with prefill saturated (estimate)
    "decode_power": 0.65,         # fraction of rack max (above idle) with decode saturated (estimate)
}


class LiveInference:
    """vLLM-style serving on `racks` racks, as one aggregate: a prefill queue, a decode batch."""

    def __init__(self, racks: float, idle: float, params: dict | None = None, seed: int = 0):
        self.p = {**INFER_DEFAULTS, **(params or {})}
        self.racks = racks
        self.idle = idle
        self.rng = random.Random(seed)
        self.state = "idle"
        self.queue_tok = 0.0          # prompt tokens waiting for prefill
        self.active = 0.0             # sequences decoding
        self.level = idle
        self.surge: tuple[float, float] | None = None   # (until t, factor)
        self.burst = 0.0
        self.m = {"rps": 0.0, "tok_out_s": 0.0, "ttft_ms": 0.0, "itl_ms": 0.0, "prefill_util": 0.0,
                  "decode_util": 0.0, "queue_tok": 0.0, "active_seqs": 0.0}
        self.log: list[tuple[float, str]] = []
        tr = self.p.get("traffic")
        self.traffic = Traffic(tr.get("shape", "office"), tr.get("regions", "au")) if tr else None
        self.m["traffic_pct"] = 100.0

    def capacity_rps(self) -> float:
        """Requests per second one rack sustains: the tighter of prefill and decode."""
        p = self.p
        return min(p["prefill_tok_s"] / p["prompt_tokens"], p["decode_tok_s"] / p["output_tokens"])

    def start(self, t):
        if self.state != "serving":
            self.state = "serving"
            self.log.append((t, "serving: requests admitted"))

    def stop(self, t):
        if self.state == "serving":
            self.state = "draining"
            self.log.append((t, "draining: no new requests, finishing those in flight"))

    def set_surge(self, t, pct, dur):
        self.surge = (t + dur, 1 + pct / 100)
        self.log.append((t, f"traffic surge +{pct:g} % for {dur:g} s"))

    def _arrivals(self, mean: float) -> float:
        if mean <= 0:
            return 0.0
        if mean > 50:
            return max(0.0, self.rng.gauss(mean, math.sqrt(mean)))
        k, L, prod = 0, math.exp(-mean), self.rng.random()
        while prod > L:
            k += 1
            prod *= self.rng.random()
        return float(k)

    def step(self, t: float, dt: float, utc=None) -> float:
        p, R = self.p, self.racks
        tf = self.traffic.multiplier(utc) if (self.traffic and utc is not None) else 1.0
        self.m["traffic_pct"] = 100 * tf
        if R <= 0:
            self.level = self.idle
            return self.level
        cap_pref, cap_dec, cap_seqs = R * p["prefill_tok_s"], R * p["decode_tok_s"], R * p["max_seqs"]
        rate = 0.0
        if self.state == "serving":
            # slow random walk on the offered load (minutes), plus any surge
            self.burst += (-self.burst * dt / 120) + self.rng.gauss(0, p["burst_pct"] / 100 * math.sqrt(dt / 60))
            f = 1 + max(-0.9, self.burst)
            if self.surge and t < self.surge[0]:
                f *= self.surge[1]
            elif self.surge:
                self.surge = None
            rate = p["load_pct"] / 100 * self.capacity_rps() * R * f * tf
        arr = self._arrivals(rate * dt)
        self.queue_tok += arr * p["prompt_tokens"]
        # prefill, limited by the batch room
        room_tok = max(0.0, cap_seqs - self.active) * p["prompt_tokens"]
        served = min(self.queue_tok, cap_pref * dt, room_tok)
        self.queue_tok -= served
        pu = served / (cap_pref * dt)
        self.active += served / p["prompt_tokens"]
        # decode with continuous batching
        dec = min(cap_dec, self.active * p["per_seq_tok_s"])
        du = dec / cap_dec
        self.active = max(0.0, self.active - dec * dt / p["output_tokens"])
        if self.state == "draining" and self.active < max(0.5, 0.01 * cap_seqs) and self.queue_tok < 1:
            self.state, self.active, self.queue_tok = "idle", 0.0, 0.0
            self.log.append((t, "idle: drained"))
        lvl = self.idle + (1 - self.idle) * min(1.0, p["prefill_power"] * pu + p["decode_power"] * du * (1 - pu))
        self.level = lvl
        a = min(1.0, dt / 5.0)        # 5 s averages for the readouts
        m = self.m
        per_engine = p["prefill_tok_s"] / p["engines"]
        m["rps"] += a * (arr / dt - m["rps"])
        m["tok_out_s"] += a * (dec - m["tok_out_s"])
        m["ttft_ms"] += a * ((self.queue_tok / cap_pref + p["prompt_tokens"] / per_engine) * 1000 - m["ttft_ms"])
        m["itl_ms"] += a * ((1000 * self.active / dec if dec > 0 else 1000 / p["per_seq_tok_s"]) - m["itl_ms"])
        m["prefill_util"], m["decode_util"] = pu, du
        m["queue_tok"], m["active_seqs"] = self.queue_tok, self.active
        return lvl


class Workloads:
    """Pods -> workloads, and each rack's level (fraction of its max) every step."""

    def __init__(self, racks: list[dict], counts: list[int], job_params: dict, spec: list[dict] | None = None,
                 rack_type: str = "gb300-nvl72-142"):
        self.racks, self.counts, self.job_params = racks, counts, job_params
        self.rack_type = rack_type
        self.idle = RACKS[rack_type]["idle_kw"] / RACKS[rack_type]["max_kw"]
        self.blocks = sorted({r["block"] for r in racks})
        self.clock = None             # t -> UTC datetime, for time-of-day traffic
        spec = spec or [{"id": "train-1", "type": "training", "label": "Training job", "blocks": self.blocks}]
        self.w: dict[str, dict] = {}
        self.pod: dict[int, str] = {}
        for s in spec:
            self._add(s["id"], s["type"], s.get("label"), s.get("params"))
            for b in s.get("blocks", []):
                self.pod[b] = s["id"]
        fallback = next(iter(self.w))
        for b in self.blocks:
            self.pod.setdefault(b, fallback)
        self._members()

    # ── membership ───────────────────────────────────────────────────────────

    def _add(self, wid: str, kind: str, label: str | None = None, params: dict | None = None) -> dict:
        if kind not in TYPES:
            raise ValueError(f"workload type must be one of {TYPES}")
        w = {"id": wid, "type": kind, "label": label or wid, "params": dict(params or {}), "racks": []}
        if kind == "training":
            w["obj"] = LiveJob(0, self.rack_type, params={**self.job_params, **(params or {})})
        elif kind == "inference":
            w["obj"] = LiveInference(0, self.idle, params, seed=len(self.w) + 1)
        self.w[wid] = w
        return w

    def _members(self) -> None:
        for w in self.w.values():
            w["racks"] = []
        self.where: list[tuple[str, int]] = []
        for i, r in enumerate(self.racks):
            w = self.w[self.pod[r["block"]]]
            self.where.append((w["id"], len(w["racks"])))
            w["racks"].append(i)
        for w in self.w.values():
            n = len(w["racks"])
            if w["type"] == "training":
                j = w["obj"]
                j.n = n
                j.group = [k % len(j.levels) for k in range(n)]
                if j.failed_gpu and j.failed_gpu[0] >= n:
                    j.failed_gpu = None
            elif w["type"] == "inference":
                w["obj"].racks = sum(self.counts[i] for i in w["racks"])

    def assign(self, block: int, wid: str, kind: str | None = None, label: str | None = None) -> str:
        if block not in self.blocks:
            raise KeyError(f"no pod {block}")
        if wid not in self.w:
            if not kind:
                raise KeyError(f"no workload {wid!r}: give its type to create it")
            self._add(wid, kind, label)
        old = self.pod[block]
        self.pod[block] = wid
        self._members()
        return f"pod {block} moved from {old} to {wid}"

    def primary(self) -> LiveJob:
        """The first training job (what the single-job views and commands show)."""
        for w in self.w.values():
            if w["type"] == "training":
                return w["obj"]
        if "_none" not in self.w:
            self._add("_none", "training", "no training")
        return self.w["_none"]["obj"]

    def of_kind(self, kind: str, wid: str | None = None) -> list[dict]:
        return [w for w in self.w.values() if w["type"] == kind and (wid is None or w["id"] == wid)]

    # ── stepping ─────────────────────────────────────────────────────────────

    def step(self, t: float, dt: float) -> None:
        utc = self.clock(t) if self.clock else None
        for w in self.w.values():
            if w["type"] == "training":
                w["obj"].step(t, dt)
            elif w["type"] == "inference":
                w["obj"].step(t, dt, utc)

    def level(self, i: int) -> float:
        wid, k = self.where[i]
        w = self.w[wid]
        if w["type"] == "training":
            return w["obj"].rack_level(k)
        if w["type"] == "inference":
            return w["obj"].level
        return self.idle

    def rack_state(self, i: int) -> tuple[str, str, bool]:
        """(workload id, state, this rack holds the failed GPU)."""
        wid, k = self.where[i]
        w = self.w[wid]
        if w["type"] == "training":
            j = w["obj"]
            return wid, ("halted" if j.state == "failed" else j.state), bool(j.failed_gpu and j.failed_gpu[0] == k
                                                                              and j.state == "failed")
        if w["type"] == "inference":
            return wid, w["obj"].state, False
        return wid, "idle", False

    def summary(self, t: float, rack_dc: list[float], gpus_per_rack: int) -> list[dict]:
        out = []
        for w in self.w.values():
            if w["id"] == "_none":
                continue
            ris = w["racks"]
            n = sum(self.counts[i] for i in ris)
            d = {"id": w["id"], "type": w["type"], "label": w["label"],
                 "pods": sorted(b for b, x in self.pod.items() if x == w["id"]), "racks": n, "gpus": n * gpus_per_rack,
                 "dc_kw": sum(rack_dc[i] * self.counts[i] for i in ris)}
            o = w.get("obj")
            if w["type"] == "training":
                d.update(state=o.state, phase=o.phase(t), iteration=o.iteration)
            elif w["type"] == "inference":
                d.update(state=o.state, load_pct=o.p["load_pct"], model=o.p["model"],
                         traffic=o.traffic.describe() if o.traffic else None,
                         capacity_rps=o.capacity_rps() * o.racks, **{k: round(v, 3) for k, v in o.m.items()})
            else:
                d.update(state="idle")
            out.append(d)
        return out
