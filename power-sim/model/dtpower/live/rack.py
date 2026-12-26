"""Inside a GB300 NVL72 rack: power shelves, the DC busbar, trays, GPUs.

    4 busways (A-D) ── 8 AC feeds (2 per busway, 63 A) ── 8 power shelves (6 x 5.5 kW PSUs)
        ── 50 V DC busbar ── 18 compute trays (4 GPUs + 2 Grace CPUs each)
                          └─ 9 NVLink switch trays, NICs, fans and management

The split of rack power between parts is an estimate built to two published
figures: a Blackwell Ultra GPU's 1.4 kW board power, and the RD110 rack's 142 kW
maximum and 42.6 kW idle (30 % of max). Each part draws an idle share plus a
share of the rack's dynamic power, so the parts always add up to the rack.
GPUs differ a little from each other (silicon and cooling), by a fixed factor of
a few per cent each, renormalised so the rack total is unchanged.

Voltages: the shelves hold the busbar at 50 V; the busbar's resistance drops it a
little along the rack. Core voltages behind the GPU regulators are not published
and are not modelled: a GPU's figures are at its board input.
"""

from __future__ import annotations

import hashlib
import math

GPUS, TRAYS, SWITCH_TRAYS, CPUS = 72, 18, 9, 36
DC_V = 50.0
BUSBAR_OHM = 0.00005           # end to end, estimate: a 50 V rack busbar carrying ~2,900 A drops ~0.15 V
PSU_PF = 0.99

# (count, idle kW each, dynamic kW each at rack max)
PARTS = {
    "gpu": (GPUS, 0.20, 1.20),            # 1.4 kW board power at max (published)
    "cpu": (CPUS, 0.10, 0.20),            # Grace, with memory (estimate)
    "switch_tray": (SWITCH_TRAYS, 0.60, 0.40),   # NVLink switch tray (estimate)
    "other": (1, 19.2, 2.2),              # NICs, DPUs, fans, management (balance, estimate)
}
IDLE_KW = sum(n * i for n, i, _ in PARTS.values())        # 42.6
DYN_KW = sum(n * d for n, _, d in PARTS.values())         # 99.4
BASIS = ("estimate: GPU 1.4 kW board power (published); CPU, switch-tray and other shares are estimates that "
         "add up to the RD110 rack's 142 kW max and 42.6 kW idle")


def _factor(rack_id: str, gpu: int) -> float:
    h = int(hashlib.sha1(f"{rack_id}/{gpu}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return 1.0 + 0.06 * (h - 0.5)          # +-3 %


_FACTORS: dict[str, list[float]] = {}


def gpu_factors(rack_id: str) -> list[float]:
    f = _FACTORS.get(rack_id)
    if f is None:
        raw = [_factor(rack_id, g) for g in range(GPUS)]
        m = sum(raw) / GPUS
        f = _FACTORS[rack_id] = [x / m for x in raw]
    return f


def split(dc_kw: float) -> tuple[float, dict]:
    """(dynamic fraction x, kW per part kind) for a rack drawing dc_kw on its busbar."""
    x = max(0.0, min(1.2, (dc_kw - IDLE_KW) / DYN_KW))
    return x, {k: n * (i + d * x) for k, (n, i, d) in PARTS.items()}


def detail(rack: dict, dc_kw: float, ac_kw: float, shelf, feed_v: list[float], state: str,
           failed_gpu: int | None = None) -> dict:
    """Everything inside one rack, for the drill-down: feeds, shelves, busbar, trays, GPUs."""
    x, parts = split(dc_kw)
    n_sh = rack["shelves"]
    shelf_out = dc_kw / n_sh
    shelf_in = ac_kw / n_sh
    # The shelves' capacitor stores give (+) or take (-) DC power, so AC in can sit
    # below DC out on a rising edge. Losses are the PSUs' conversion loss, not ac - dc.
    store_kw = getattr(shelf, "store_kw", 0.0) if shelf is not None else 0.0
    loss_kw = max(0.0, ac_kw - (dc_kw - store_kw)) if ac_kw > 0 else 0.0
    psu_out = (dc_kw - store_kw) / n_sh
    shelf_rated = rack["psus_per_shelf"] * rack["psu_kw"]
    i_bus = dc_kw * 1000 / DC_V
    feeds, k = [], 0
    for f, v in zip(rack["feeds"], feed_v):
        for j in range(f["feeds"]):
            p = ac_kw / n_sh
            i = p * 1000 / (math.sqrt(3) * v * PSU_PF) if v > 0 else 0.0
            feeds.append({"id": f"{rack['id']}-F{f['busway']}{j + 1}", "busway": f["busway"], "busway_node": f["node"],
                          "v": v, "a": i, "kw": p, "rating_a": f["feed_a"], "load_pct": 100 * i / f["feed_a"],
                          "shelf_u": f["shelf_u"][j] if j < len(f["shelf_u"]) else None})
            k += 1
    shelves = [{"id": f"{rack['id']}-PS{s + 1}", "in_kw": shelf_in, "out_kw": shelf_out,
                "psu_out_kw": psu_out, "store_kw": store_kw / n_sh,
                "eff_pct": 100 * psu_out / shelf_in if shelf_in > 0 else 0.0,
                "load_pct": 100 * shelf_out / shelf_rated, "rated_kw": shelf_rated,
                "out_v": DC_V, "out_a": shelf_out * 1000 / DC_V,
                "store_pct": shelf.snapshot().get("store_pct") if shelf is not None else None}
               for s in range(n_sh)]
    f = gpu_factors(rack["id"])
    gpu_idle, gpu_dyn = PARTS["gpu"][1], PARTS["gpu"][2]
    trays, gpus = [], []
    for t in range(TRAYS):
        # busbar voltage falls along the rack, trays nearest the shelves highest (centre-fed estimate)
        pos = abs((t + 0.5) / TRAYS - 0.5) * 2
        v = DC_V - i_bus * BUSBAR_OHM * pos
        tray_g = []
        for g in range(4):
            n = t * 4 + g
            kw = 0.0 if failed_gpu == n and state == "failed" else gpu_idle + gpu_dyn * x * f[n]
            tray_g.append(kw)
            gpus.append({"id": f"{rack['id']}-T{t + 1:02d}-G{g}", "index": n, "tray": t + 1, "kw": kw, "v": v,
                         "a": kw * 1000 / v, "load_pct": 100 * kw / (gpu_idle + gpu_dyn),
                         "state": "failed" if failed_gpu == n and state == "failed" else ("halted" if state == "failed" else state)})
        cpu_kw = 2 * (PARTS["cpu"][1] + PARTS["cpu"][2] * x)
        kw = sum(tray_g) + cpu_kw
        trays.append({"id": f"{rack['id']}-T{t + 1:02d}", "kind": "compute", "kw": kw, "v": v, "a": kw * 1000 / v,
                      "gpu_kw": sum(tray_g), "cpu_kw": cpu_kw})
    for s in range(SWITCH_TRAYS):
        kw = PARTS["switch_tray"][1] + PARTS["switch_tray"][2] * x
        trays.append({"id": f"{rack['id']}-S{s + 1}", "kind": "nvlink_switch", "kw": kw, "v": DC_V,
                      "a": kw * 1000 / DC_V})
    return {"id": rack["id"], "dc_kw": dc_kw, "ac_kw": ac_kw, "loss_kw": loss_kw, "store_kw": store_kw, "busbar_v": DC_V,
            "busbar_a": i_bus, "x": x, "parts_kw": parts, "feeds": feeds, "shelves": shelves, "trays": trays,
            "gpus": gpus, "basis": BASIS}
