"""Rack power shelves: AC in, the rack's DC busbar out, with optional energy
storage that smooths what the shelves draw from the AC side.

An NVL72-class rack is fed by several power shelves, each holding several PSUs
that share the rack's DC busbar. One asset here stands for every shelf in the
job's racks (``racks`` x ``shelves_per_rack``).

Conversion loss follows a PSU efficiency curve fitted through three points (10,
50 and 100 % of shelf rating), loaded per shelf. With N+N redundancy the PSUs
share the load, so at full rack power each one runs near half its rating, close
to the top of the curve.

Energy storage. The GB300 generation adds energy storage to the power shelf:
a capacitor bank on the DC side that can supply or absorb the difference
between what the rack draws and what the shelf takes from the grid. Here that
is a store of ``storage_kj_per_shelf`` usable kilojoules, and a controller
that:

  * makes the AC input follow a low-pass filtered copy of the rack load
    (time constant ``filter_s``), so the store covers every swing faster than
    that: one iteration's compute and communication phases;
  * limits how fast the AC input may change (``ramp_pct_s``, % of rack max
    per second), except that when the store cannot pay for a ramp that slow,
    the input ramps just fast enough to empty (or fill) the store at the end of
    it. An edge then becomes the longest ramp the stored energy allows;
  * pulls the store back toward half full over ``recentre_s``, much slower
    than the filter, so it is ready for the next swing in either direction;
  * gives way when the store is empty or full: the input then has to follow the
    load, which is what an undersized store looks like from the grid.

Sources. Eight 33 kW shelves of six 5.5 kW PSUs, N+N (NVIDIA DGX GB200 guide,
Vertiv, Flex, Lenovo). PSU efficiency above 96.5 % at 50-100 % load and 97.5 %
peak (vendor); the 10 % point is our estimate, no curve is published. Storage:
NVIDIA rates the GB300 shelf capacitors at 65 J per GPU, about 4.7 kJ per rack;
Vertiv's GB300 PSU lists a 150 J reserve. That is enough to ride a fraction of a
second of a rack's swing, not a whole iteration: the store handles the fast
edges, and the GPU floor and ramp limits handle the rest. Capacitance and the
usable voltage window are not published, so usable energy is taken as given,
and capacitor losses are not modelled. ``verified: false``.
"""

from __future__ import annotations

from ..engine import clamp
from ..params import field, resolve

EPS = 1e-9


def _fit_loss(e10: float, e50: float, e100: float) -> tuple[float, float, float]:
    """Loss as a fraction of rating, k0 + k1 x + k2 x^2, through three efficiency points."""
    pts = [(0.1, e10 / 100), (0.5, e50 / 100), (1.0, e100 / 100)]
    rows = [[1.0, x, x * x, x * (1 / eta - 1)] for x, eta in pts]
    # Gaussian elimination, 3x3
    for i in range(3):
        piv = rows[i][i]
        rows[i] = [v / piv for v in rows[i]]
        for j in range(3):
            if j != i:
                f = rows[j][i]
                rows[j] = [a - f * b for a, b in zip(rows[j], rows[i])]
    return rows[0][3], rows[1][3], rows[2][3]


class PowerShelf:
    id = "shelf"
    label = "Rack power shelves"
    kind = "power_shelf"
    kind_proposed = True     # IndustroML has `ups` and `pdu`, but no rack PSU shelf
    role = "conversion"
    ports = [{"name": "IN", "medium": "ac_lv_3ph"}, {"name": "OUT", "medium": "dc_lv"}]
    schema = [
        field("racks", "Racks", default=8, unit="racks", min=1, max=2000, step=1,
              help="Set from the training job by the simulation."),
        field("shelves_per_rack", "Power shelves per rack", default=8, unit="shelves", min=1, max=16, step=1),
        field("shelf_kw", "Shelf rating", default=33, unit="kW", min=5, max=200, step=0.5,
              help="All PSUs in one shelf, e.g. 6 x 5.5 kW."),
        field("eff_10_pct", "PSU efficiency at 10 % load", default=92, unit="%", min=80, max=99.5, step=0.1, advanced=True),
        field("eff_50_pct", "PSU efficiency at 50 % load", default=97.5, unit="%", min=85, max=99.5, step=0.1, advanced=True),
        field("eff_100_pct", "PSU efficiency at 100 % load", default=96.5, unit="%", min=85, max=99.5, step=0.1, advanced=True),
        field("storage_enabled", "Shelf energy storage", kind="toggle", default=False,
              help="Capacitor energy storage in the shelf covers fast swings so the AC input changes slowly."),
        field("storage_kj_per_shelf", "Usable energy per shelf", default=0.6, unit="kJ", min=0.1, max=500, step=0.1,
              help="NVIDIA: 65 J per GPU in GB300 shelves, ~4.7 kJ per rack, ~0.6 kJ per shelf of eight. Vertiv lists "
                   "150 J per PSU (~0.9 kJ per shelf). Larger values are what-ifs."),
        field("ramp_pct_s", "AC input ramp limit", default=100, unit="% of rack max per s", min=0.5, max=1000, step=0.5),
        field("filter_s", "Smoothing time constant", default=0.2, unit="s", min=0.05, max=120, step=0.05,
              help="The AC input follows the load filtered over about this long. Longer smooths more and needs more stored energy."),
        field("recharge_pct", "Store refill limit", default=2, unit="% of rack max", min=0.1, max=50, step=0.1,
              advanced=True, help="The most the shelves draw above (or below) the load to refill (or bleed) the store."),
        field("recentre_s", "Return to half full over", default=30, unit="s", min=1, max=600, step=1, advanced=True),
    ]

    def __init__(self, params: dict | None = None):
        self.p = resolve(self.schema, params)
        self.rack_max_kw = None      # set by the simulation from the training job
        self.reset()

    def reset(self) -> None:
        p = self.p
        self.k = _fit_loss(p["eff_10_pct"], p["eff_50_pct"], p["eff_100_pct"])
        self.capacity_kj = p["storage_kj_per_shelf"] * self.shelves if p["storage_enabled"] else 0.0
        self.energy_kj = self.capacity_kj / 2
        self.dc_in_kw = None          # DC power the PSUs deliver (before the store)
        self.filt_kw = None
        self.input_kw = self.output_kw = self.loss_kw = self.store_kw = 0.0
        self.loss_kwh = 0.0
        self.store_through_kj = 0.0   # energy cycled out of the store
        self.store_empty_s = self.store_full_s = 0.0
        self.status = "online"

    @property
    def shelves(self) -> int:
        return int(self.p["racks"] * self.p["shelves_per_rack"])

    @property
    def rated_kw(self) -> float:
        return self.shelves * self.p["shelf_kw"]

    def loss_at(self, dc_kw: float) -> float:
        if dc_kw <= 0:
            return self.k[0] * self.rated_kw if dc_kw == 0 else 0.0
        x = min(dc_kw / self.rated_kw, 1.2)
        k0, k1, k2 = self.k
        return self.rated_kw * max(0.0, k0 + k1 * x + k2 * x * x)

    def step(self, out_kw: float, dt: float, up=True) -> float:
        p = self.p
        dts = dt * 3600
        load = max(0.0, out_kw)
        if self.capacity_kj <= 0:
            psu = load
            self.store_kw = 0.0
        else:
            rack_max = (self.rack_max_kw or self.p["shelf_kw"] * p["shelves_per_rack"] / 2) * p["racks"]
            ramp = p["ramp_pct_s"] / 100 * rack_max * dts
            recharge = p["recharge_pct"] / 100 * rack_max
            if self.dc_in_kw is None:
                self.dc_in_kw = self.filt_kw = load
            self.filt_kw += (load - self.filt_kw) * min(1.0, dts / p["filter_s"])
            # Pull back toward half full slowly, and harder in the outer half of
            # the store's range, so a long ramp that the filter lags behind bleeds
            # into the input gradually instead of filling the store and then
            # handing the input a step.
            half = self.capacity_kj / 2
            dev = self.energy_kj - half
            edge = max(0.0, abs(dev) / half - 0.5) * 2
            # Refilling or bleeding the store is held to a small share of rack power,
            # so the input never overshoots the load by more than that.
            corr = clamp(dev / p["recentre_s"] + edge * dev / p["filter_s"], -recharge, recharge)
            target = self.filt_kw - corr
            # Refill in the low phases and bleed in the high ones: never draw above
            # the load while it is above its running mean, nor below it while it is
            # below, so the store's housekeeping adds nothing to the peak or trough.
            if target > load:
                target = min(target, max(load, self.filt_kw))
            elif target < load:
                target = max(target, min(load, self.filt_kw))
            # The ramp limit is a floor on how fast the input may move, not a hard
            # limit: when the gap between load and input would cost more energy
            # to bridge at that rate than the store holds, move faster, so the
            # edge becomes the longest ramp the store can pay for rather than a
            # flat hold followed by a jump. Bridging a gap g at rate r costs g^2 / 2r.
            gap = load - self.dc_in_kw
            avail = self.energy_kj if gap > 0 else self.capacity_kj - self.energy_kj
            need_rate = gap * gap / (2 * avail) if avail > EPS else float("inf")
            step_lim = max(ramp, need_rate * dts)
            psu = clamp(target, self.dc_in_kw - step_lim, self.dc_in_kw + step_lim)
            # the store can only give what it holds and take what it has room for
            psu = clamp(psu, load - self.energy_kj / dts, load + (self.capacity_kj - self.energy_kj) / dts)
            psu = max(0.0, psu)
            self.store_kw = load - psu
            self.energy_kj = clamp(self.energy_kj - self.store_kw * dts, 0.0, self.capacity_kj)
            if self.store_kw > 0:
                self.store_through_kj += self.store_kw * dts
            if self.energy_kj <= self.capacity_kj * 0.001:
                self.store_empty_s += dts
            elif self.energy_kj >= self.capacity_kj * 0.999:
                self.store_full_s += dts
        self.dc_in_kw = psu
        self.loss_kw = self.loss_at(psu) if load > 0 or psu > 0 else 0.0
        self.output_kw = load
        self.input_kw = psu + self.loss_kw if up else 0.0
        self.loss_kwh += self.loss_kw * dt
        self.status = "online" if up else "no input"
        return self.input_kw

    def snapshot(self) -> dict:
        return {
            "status": self.status,
            "input_kw": self.input_kw,
            "output_kw": self.output_kw,
            "loss_kw": self.loss_kw,
            # conversion efficiency of the PSUs alone; the store's share is store_kw
            "eff_pct": self.dc_in_kw / (self.dc_in_kw + self.loss_kw) * 100 if self.dc_in_kw and self.loss_kw >= 0 and self.dc_in_kw + self.loss_kw > 0 else 0.0,
            "store_kw": self.store_kw,
            "store_pct": self.energy_kj / self.capacity_kj * 100 if self.capacity_kj > 0 else None,
            "store_kj": self.energy_kj,
            "capacity_kj": self.capacity_kj,
            "shelves": self.shelves,
            "rated_kw": self.rated_kw,
        }
