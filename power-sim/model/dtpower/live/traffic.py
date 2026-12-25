"""Time-of-day request rates for an inference pool: a measured hourly shape, applied in each user
region's own time zone, mixed by the share of users in each region.

Shapes come from dtpower/data/llm_traffic.json (tools/derive_llm_traffic.py: Azure LLM inference
trace 2024 and BurstGPT, both CC BY 4.0). A "local" shape is read at each region's local hour, so a
pool serving Australia and South-East Asia sees two offset curves added together; a "utc" shape is
already a multi-region total and is read at the UTC hour.

The result is scaled so the busiest hour of the week is 1.0: a pool's load_pct is then its load at
the peak hour, which is how serving capacity is sized.

Region user shares are estimates (population and internet-user counts, rounded), not traffic data;
a site or scenario can give its own as {"Area/Zone": weight} or {"<region preset>": weight}.
"""

from __future__ import annotations

import datetime as dt
import json
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(__file__).resolve().parents[1] / "data" / "llm_traffic.json"

# user share by time zone (estimates: population or internet users, rounded)
REGIONS: dict[str, dict] = {
    "au": {"label": "Australia",
           "zones": {"Australia/Sydney": 0.60, "Australia/Brisbane": 0.21, "Australia/Adelaide": 0.07,
                     "Australia/Darwin": 0.01, "Australia/Perth": 0.11},
           "basis": "share of population by time zone, approximate (estimate)"},
    "sea": {"label": "South-East Asia",
            "zones": {"Asia/Jakarta": 0.40, "Asia/Manila": 0.18, "Asia/Ho_Chi_Minh": 0.16, "Asia/Bangkok": 0.13,
                      "Asia/Kuala_Lumpur": 0.07, "Asia/Makassar": 0.04, "Asia/Singapore": 0.02},
            "basis": "share of internet users by time zone, approximate (estimate)"},
    "nz": {"label": "New Zealand", "zones": {"Pacific/Auckland": 1.0}, "basis": "one zone"},
    "utc": {"label": "UTC", "zones": {"UTC": 1.0}, "basis": "one zone"},
}


@lru_cache(maxsize=1)
def shapes() -> dict:
    return json.loads(DATA.read_text())["shapes"]


def zones(regions) -> dict[str, float]:
    """'au' | {'au': 0.5, 'sea': 0.5} | {'Asia/Tokyo': 1} -> {zone: weight}, weights summing to 1."""
    if isinstance(regions, str):
        regions = {regions: 1.0}
    out: dict[str, float] = {}
    for k, w in regions.items():
        if k in REGIONS:
            for z, zw in REGIONS[k]["zones"].items():
                out[z] = out.get(z, 0.0) + w * zw
        else:
            ZoneInfo(k)                       # raises for an unknown zone
            out[k] = out.get(k, 0.0) + w
    tot = sum(out.values()) or 1.0
    return {z: w / tot for z, w in out.items()}


class Traffic:
    """multiplier(utc) in [0, 1]: offered requests relative to the busiest hour of the week."""

    def __init__(self, shape: str = "office", regions="au"):
        sh = shapes()
        if shape not in sh:
            raise KeyError(f"no traffic shape {shape!r}: one of {', '.join(sh)}")
        self.shape_id, self.s = shape, sh[shape]
        self.regions = regions
        self.zones = zones(regions if self.s["clock"] == "local" else "utc")
        self.tz = {z: ZoneInfo(z) for z in self.zones}
        wk, we = self.s["weekday"], self.s["weekend"]
        vol = self.s.get("weekend_volume")
        # weekend curve on the weekday scale: same daily volume ratio as the trace
        self.we = [x * vol * sum(wk) / sum(we) for x in we] if vol else list(wk)
        self.wk = wk
        self.peak = 1.0
        # busiest hour of a sample week, in steps of 15 min
        t0 = dt.datetime(2026, 1, 5, tzinfo=dt.timezone.utc)
        self.peak = max(self._raw(t0 + dt.timedelta(minutes=15 * i)) for i in range(7 * 96)) or 1.0

    def _at(self, local: dt.datetime) -> float:
        curve = self.we if local.weekday() >= 5 else self.wk
        h = local.hour + local.minute / 60 + local.second / 3600
        i = int(h) % 24
        f = h - int(h)
        # piecewise-linear between hourly means, centred on the half hour
        if f >= 0.5:
            a, b, u = curve[i], curve[(i + 1) % 24], f - 0.5
        else:
            a, b, u = curve[(i - 1) % 24], curve[i], f + 0.5
        return a + (b - a) * u

    def _raw(self, utc: dt.datetime) -> float:
        return sum(w * self._at(utc.astimezone(self.tz[z])) for z, w in self.zones.items())

    def multiplier(self, utc: dt.datetime) -> float:
        return self._raw(utc) / self.peak

    def describe(self) -> dict:
        return {"shape": self.shape_id, "label": self.s["label"], "regions": self.regions,
                "source": self.s["source"]}
