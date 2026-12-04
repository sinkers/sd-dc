"""Psychrometrics: saturation pressure, humidity ratio, wet bulb, air density,
and the air-off temperature of adiabatic pre-cooling.

Equations are ASHRAE Handbook - Fundamentals (2017, SI) chapter 1:
saturation pressure by Hyland-Wexler (eq. 5 over ice, eq. 6 over water),
humidity ratio eq. 20, wet bulb from the psychrometric relation (eq. 33 above
freezing, eq. 35 below), standard atmosphere pressure eq. 3, moist air
specific volume eq. 26. Temperatures in C, pressures in kPa.
"""

from __future__ import annotations

import math

KELVIN = 273.15


def p_ws(t_c: float) -> float:
    """Saturation vapour pressure, kPa (over ice below 0 C)."""
    T = t_c + KELVIN
    if t_c >= 0.0:
        ln = (-5.8002206e3 / T + 1.3914993 - 4.8640239e-2 * T + 4.1764768e-5 * T ** 2
              - 1.4452093e-8 * T ** 3 + 6.5459673 * math.log(T))
    else:
        ln = (-5.6745359e3 / T + 6.3925247 - 9.6778430e-3 * T + 6.2215701e-7 * T ** 2
              + 2.0747825e-9 * T ** 3 - 9.4840240e-13 * T ** 4 + 4.1635019 * math.log(T))
    return math.exp(ln) / 1000.0


def pressure_kpa(altitude_m: float) -> float:
    """Standard atmosphere pressure at an altitude."""
    return 101.325 * (1.0 - 2.25577e-5 * altitude_m) ** 5.2559


def humidity_ratio(p_w: float, p: float = 101.325) -> float:
    """kg water per kg dry air, from the vapour partial pressure."""
    return 0.621945 * p_w / (p - p_w)


def w_from_wet_bulb(t_db: float, t_wb: float, p: float = 101.325) -> float:
    ws = humidity_ratio(p_ws(t_wb), p)
    if t_wb >= 0.0:
        return ((2501.0 - 2.326 * t_wb) * ws - 1.006 * (t_db - t_wb)) / (2501.0 + 1.86 * t_db - 4.186 * t_wb)
    return ((2830.0 - 0.24 * t_wb) * ws - 1.006 * (t_db - t_wb)) / (2830.0 + 1.86 * t_db - 2.1 * t_wb)


def wet_bulb(t_db: float, rh: float, p: float = 101.325) -> float:
    """Thermodynamic wet bulb, C, from dry bulb and relative humidity (0-1)."""
    if not 0.0 <= rh <= 1.0:
        raise ValueError(f"relative humidity must be a fraction 0..1, got {rh}")
    w = humidity_ratio(rh * p_ws(t_db), p)
    lo, hi = -60.0, t_db
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if w_from_wet_bulb(t_db, mid, p) > w:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def density(t_db: float, w: float, p: float = 101.325) -> float:
    """Moist air density, kg/m3 (mass of dry air plus vapour per volume)."""
    v = 0.287042 * (t_db + KELVIN) * (1.0 + 1.607858 * w) / p
    return (1.0 + w) / v


def adiabatic_air_off(t_db: float, t_wb: float, effectiveness: float, max_drop_k: float | None = None) -> float:
    """Air temperature leaving an evaporative pad: t_db - eff (t_db - t_wb), no
    more than `max_drop_k` below the dry bulb when a limit is given."""
    t = t_db - effectiveness * (t_db - t_wb)
    if max_drop_k is not None:
        t = max(t, t_db - max_drop_k)
    return t
