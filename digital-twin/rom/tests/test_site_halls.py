"""Every site hall on DTHALL_HALLS_DIR loads, steps and closes its energy.

Site halls live outside this repo (a private site-config checkout), so this
module skips unless DTHALL_HALLS_DIR points at one:

    DTHALL_HALLS_DIR=../sd-dc-config/digital-twin PYTHONPATH=rom pytest rom/tests
"""

import os
from pathlib import Path

import numpy as np
import pytest

from dthall import topology
from dthall.model import HallModel
from dthall.params import RomParams


def _site_halls() -> list[Path]:
    extra = os.environ.get("DTHALL_HALLS_DIR", "")
    roots = [Path(d) for d in extra.split(os.pathsep) if d]
    return sorted(
        d for root in roots if root.is_dir() for d in root.iterdir()
        if (d / "hall.json").is_file()
    )


HALLS = _site_halls()

pytestmark = pytest.mark.skipif(
    not HALLS, reason="no site halls: set DTHALL_HALLS_DIR to a site-config checkout"
)


@pytest.fixture(params=HALLS or [None], ids=lambda d: d.name if d else "none")
def spec(request):
    return topology.from_hall_dir(request.param)


def test_site_hall_loads(spec):
    assert spec.racks and spec.modules
    assert spec.design_load_kw > 0
    if spec.notes.get("params"):
        assert Path(spec.notes["params"]).is_file(), "hall.json names a missing params file"
    if spec.notes.get("geometry"):
        assert (Path(spec.notes["geometry"]) / "geometry.bin").is_file()


def test_site_hall_energy_and_mass_close_at_steady_state(spec):
    model = HallModel(spec, RomParams.for_spec(spec))
    _, obs = model.steady_state()
    assert np.isfinite(obs.it_load_kw) and obs.it_load_kw > 0
    err = abs(obs.cooling_kw - obs.it_load_kw) / obs.it_load_kw
    assert err < 1e-3, f"energy closure {err:.4%}"
    assert abs(obs.mass_residual) < 1e-6 * obs.return_flow + 1e-9
