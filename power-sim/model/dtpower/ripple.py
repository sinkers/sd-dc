"""What a power series looks like to the grid: its swings, its ramps, and the
frequencies they repeat at.

A training job's power is periodic at its iteration rate, which for large jobs
sits between about 0.05 and 5 Hz. That band overlaps where power systems have
electromechanical and control-loop modes (roughly 0.1 to 20 Hz), which is why
grid operators ask about it. These figures are what a connection study would
ask for first: peak, trough, the largest ramp in a second, the largest swing in
a window, and the dominant oscillation with its amplitude.

Standard library only. The spectrum is a direct DFT at a fixed set of
frequencies on a series averaged down to ``SPECTRUM_HZ``, which is enough for
the band that matters and fast enough to run on every request.
"""

from __future__ import annotations

import cmath
import math

SPECTRUM_HZ = 10.0          # resample to this before the DFT
SPECTRUM_MAX_POINTS = 4096
BAND = (0.02, 5.0)          # Hz, analysed band (Nyquist of the resampled series)
SWING_WINDOW_S = 5.0        # a draft grid-operator limit is peak-to-peak over any rolling 5 s


def _avg_to(series: list[float], dt_s: float, hz: float) -> tuple[list[float], float]:
    n = max(1, round(1 / (hz * dt_s)))
    out = [sum(series[i:i + n]) / len(series[i:i + n]) for i in range(0, len(series) - n + 1, n)]
    return out, n * dt_s


def spectrum(series: list[float], dt_s: float, band=BAND, points: int = 250) -> list[tuple[float, float]]:
    """[(Hz, amplitude kW)] for a sinusoid-equivalent amplitude at each frequency."""
    x, dts = _avg_to(series, dt_s, SPECTRUM_HZ) if dt_s < 1 / SPECTRUM_HZ else (list(series), dt_s)
    x = x[-SPECTRUM_MAX_POINTS:]
    n = len(x)
    if n < 8:
        return []
    # remove the mean and any linear trend, so a slow ramp does not pose as the
    # lowest frequency in the band
    mx = (n - 1) / 2
    mean = sum(x) / n
    sxx = sum((i - mx) ** 2 for i in range(n))
    slope = sum((i - mx) * (v - mean) for i, v in enumerate(x)) / sxx
    x = [v - mean - slope * (i - mx) for i, v in enumerate(x)]
    # Hann window; amplitude corrected by its coherent gain (0.5)
    w = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]
    xw = [a * b for a, b in zip(x, w)]
    lo, hi = band
    hi = min(hi, 0.5 / dts)
    lo = max(lo, 1 / (n * dts))
    out = []
    for k in range(points):
        f = lo * (hi / lo) ** (k / (points - 1))
        rot = cmath.exp(-2j * math.pi * f * dts)
        z, acc = 1 + 0j, 0j
        for v in xw:
            acc += v * z
            z *= rot
        out.append((f, 2 * abs(acc) / (n * 0.5)))
    return out


def metrics(series: list[float], dt_s: float, with_spectrum: bool = True) -> dict:
    n = len(series)
    if n == 0:
        return {}
    peak, trough = max(series), min(series)
    mean = sum(series) / n
    k1 = max(1, round(1.0 / dt_s))
    ramps = [series[i + k1] - series[i] for i in range(n - k1)] or [0.0]
    steps = [(series[i + 1] - series[i]) / dt_s for i in range(n - 1)] or [0.0]
    kw = max(1, round(SWING_WINDOW_S / dt_s))
    swing = 0.0
    for i in range(0, max(1, n - kw + 1), max(1, kw // 4)):
        win = series[i:i + kw]
        swing = max(swing, max(win) - min(win))
    out = {
        "peak_kw": peak, "min_kw": trough, "mean_kw": mean,
        "energy_kwh": sum(series) * dt_s / 3600,
        "ramp_up_kw_s": max(ramps), "ramp_down_kw_s": -min(ramps),       # over one second
        "step_up_kw_s": max(steps), "step_down_kw_s": -min(steps),       # step to step
        "swing_kw": swing,                                               # largest in any 5 s window
    }
    if with_spectrum:
        spec = spectrum(series, dt_s)
        if spec:
            f, a = max(spec, key=lambda p: p[1])
            out.update({"osc_hz": f, "osc_kw": a})
            out["spectrum"] = spec
    return out
