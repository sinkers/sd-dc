"""Starting scenarios for the live site: which share of the pods runs what, and what is running.

A scenario is a list of workloads, each with a `share` of the site's pods (fractions, summing to
about 1), its type (training | inference | idle), optional params and whether it starts running.
`expand()` turns one into the pod-by-pod workload spec `Workloads` takes, so the same scenario
fits any site: pods are handed out in order by largest remainder, and every workload with a share
gets at least one pod while there are pods to give.

A site can add its own or replace these under `profile.live.scenarios` (same shape), and pick the
one it opens with in `profile.live.scenario`. The mixes below are illustrative operating states,
not measured fleet data. Inference pools with "traffic" follow a measured time-of-day curve in their
users' time zones (traffic.py); their load_pct is the load at the busiest hour of the week.
"""

from __future__ import annotations

BUILTIN: dict[str, dict] = {
    "training": {
        "label": "All training",
        "note": "One synchronous training job over every pod: the worst case for power swings.",
        "workloads": [{"id": "train-1", "type": "training", "label": "Training job", "share": 1.0, "start": True}],
    },
    "mixed": {
        "label": "Mixed: training, serving, idle",
        "note": "A large training job, a vLLM serving pool at moderate load and a few pods idle (spare or in maintenance).",
        "workloads": [
            {"id": "train-1", "type": "training", "label": "Training job", "share": 0.55, "start": True},
            {"id": "vllm-1", "type": "inference", "label": "vLLM serving", "share": 0.35, "start": True,
             "params": {"load_pct": 80, "traffic": {"shape": "office", "regions": "au"}}},
            {"id": "idle", "type": "idle", "label": "Idle", "share": 0.10},
        ],
    },
    "two-jobs": {
        "label": "Two training jobs and serving",
        "note": "Two training jobs with different step times, so their swings drift in and out of phase, plus a serving pool.",
        "workloads": [
            {"id": "train-1", "type": "training", "label": "Training job A", "share": 0.40, "start": True},
            {"id": "train-2", "type": "training", "label": "Training job B", "share": 0.30, "start": True,
             "params": {"iteration_s": 2.7}},
            {"id": "vllm-1", "type": "inference", "label": "vLLM serving", "share": 0.30, "start": True,
             "params": {"load_pct": 80, "traffic": {"shape": "office", "regions": "au"}}},
        ],
    },
    "inference": {
        "label": "Inference fleet, Australian users",
        "note": "Every pod serves Australian users: a chat pool on the office-hours curve and a batch pool on the API curve, each in the users' own time zones.",
        "workloads": [
            {"id": "vllm-1", "type": "inference", "label": "vLLM chat pool", "share": 0.65, "start": True,
             "params": {"load_pct": 85, "traffic": {"shape": "office", "regions": "au"}}},
            {"id": "vllm-2", "type": "inference", "label": "vLLM batch pool", "share": 0.35, "start": True,
             "params": {"load_pct": 60, "prompt_tokens": 4000, "output_tokens": 800,
                        "traffic": {"shape": "api", "regions": "au"}}},
        ],
    },
    "inference-au-sea": {
        "label": "Inference fleet, Australia and South-East Asia",
        "note": "As the Australian fleet, but half the users are in South-East Asia (UTC+7 to +8), so the daily peak is later and wider.",
        "workloads": [
            {"id": "vllm-1", "type": "inference", "label": "vLLM chat pool", "share": 0.65, "start": True,
             "params": {"load_pct": 85, "traffic": {"shape": "office", "regions": {"au": 0.5, "sea": 0.5}}}},
            {"id": "vllm-2", "type": "inference", "label": "vLLM batch pool", "share": 0.35, "start": True,
             "params": {"load_pct": 60, "prompt_tokens": 4000, "output_tokens": 800,
                        "traffic": {"shape": "api", "regions": {"au": 0.5, "sea": 0.5}}}},
        ],
    },
    "inference-global": {
        "label": "Inference fleet, global chat service",
        "note": "Every pod serves a multi-region chat service: the flattest curve (Azure conversation trace, about 1.9x peak to trough).",
        "workloads": [
            {"id": "vllm-1", "type": "inference", "label": "vLLM chat pool", "share": 1.0, "start": True,
             "params": {"load_pct": 85, "traffic": {"shape": "global-chat"}}},
        ],
    },
    "serving-idle": {
        "label": "Inference and idle, no training",
        "note": "Some pods serve (one busy pool, one light pool), the rest sit idle at rack idle power.",
        "workloads": [
            {"id": "vllm-1", "type": "inference", "label": "vLLM chat pool", "share": 0.35, "start": True,
             "params": {"load_pct": 80, "traffic": {"shape": "office", "regions": "au"}}},
            {"id": "vllm-2", "type": "inference", "label": "vLLM batch pool", "share": 0.15, "start": True,
             "params": {"load_pct": 60, "prompt_tokens": 4000, "output_tokens": 800,
                        "traffic": {"shape": "api", "regions": "au"}}},
            {"id": "idle", "type": "idle", "label": "Idle", "share": 0.50},
        ],
    },
    "ramp-up": {
        "label": "Early ramp-up",
        "note": "A part-filled site: one small training job, a small serving pool, most pods idle.",
        "workloads": [
            {"id": "train-1", "type": "training", "label": "Training job", "share": 0.20, "start": True},
            {"id": "vllm-1", "type": "inference", "label": "vLLM serving", "share": 0.15, "start": True,
             "params": {"load_pct": 80, "traffic": {"shape": "office", "regions": "au"}}},
            {"id": "idle", "type": "idle", "label": "Idle", "share": 0.65},
        ],
    },
    "idle": {
        "label": "Idle site",
        "note": "Nothing running; start a job from the workload panel.",
        "workloads": [{"id": "train-1", "type": "training", "label": "Training job", "share": 1.0}],
    },
}

DEFAULT = "idle"


def catalogue(site_scenarios: dict | None = None) -> dict[str, dict]:
    """The built-in scenarios with the site's own added (a site entry of the same name replaces it)."""
    return {**BUILTIN, **(site_scenarios or {})}


def expand(sc: dict, blocks: list[int]) -> list[dict]:
    """Scenario -> [{id, type, label, params, start, blocks}], pods split by share in block order."""
    ws = [w for w in sc["workloads"] if w.get("share", 0) > 0]
    n = len(blocks)
    if not ws or not n:
        return []
    tot = sum(w["share"] for w in ws)
    raw = [w["share"] / tot * n for w in ws]
    k = [int(x) for x in raw]
    # every workload gets a pod while there are enough to go round
    for i in range(len(ws)):
        if k[i] == 0 and sum(k) < n:
            k[i] = 1
    while sum(k) > n:                      # minimums took too many: take back from the largest
        k[max(range(len(k)), key=lambda i: k[i])] -= 1
    for i in sorted(range(len(ws)), key=lambda i: raw[i] - int(raw[i]), reverse=True):
        if sum(k) >= n:
            break
        k[i] += 1
    out, at = [], 0
    for w, c in zip(ws, k):
        out.append({"id": w["id"], "type": w["type"], "label": w.get("label", w["id"]),
                    "params": dict(w.get("params") or {}), "start": bool(w.get("start")),
                    "blocks": list(blocks[at:at + c])})
        at += c
    return [w for w in out if w["blocks"]]
