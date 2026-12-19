"""Water drawn by an evaporative heat-rejection unit (open tower or closed-circuit
cooler with its spray on).

    evaporated = Q x latent_fraction / h_fg                       kg/s
    blowdown   = evaporated / (cycles - 1)                         (holds the dissolved solids at
                                                                    `cycles` times make-up water's)
    drift      = drift_fraction x circulating flow,  circulating = Q / (cp_water x range)
    drawn      = (evaporated + blowdown + drift) x 3600            L/h (1 kg = 1 L)

`latent_fraction` is the share of the heat leaving as latent heat; the rest
leaves as sensible heating of the air. It falls in cold dry air and rises in hot
air; a single value is a simplification (grade L until a vendor's evaporation
curve is used).
"""

from __future__ import annotations

from ..params import CONSTANTS

HFG = CONSTANTS["h_fg"].value
CPW = CONSTANTS["cp_water"].value


def water_l(q_kw: float, latent_fraction: float, cycles: float, drift_fraction: float, range_k: float) -> float:
    if q_kw <= 0.0:
        return 0.0
    if cycles <= 1.0:
        raise ValueError(f"cycles of concentration must be above 1, got {cycles}")
    evap = q_kw * latent_fraction / HFG
    blow = evap / (cycles - 1.0)
    drift = drift_fraction * q_kw / (CPW * range_k)
    return (evap + blow + drift) * 3600.0
