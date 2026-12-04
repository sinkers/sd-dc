"""Hall topology: the node graph the ROM integrates.

A `HallSpec` is a purely geometric/nameplate description — no calibration
parameters, no state. Two loaders build one:

  * `from_cfd_export()`   - an as-built room, from the FreeCAD export contract
                            `cfd_export_params.json`. This is what the twin
                            runs. A *hall directory* (`hall.json` + the export +
                            optional ROM params and viewer geometry) wraps it;
                            see `load_hall()`.
  * `from_hall_parameters()` - the parametric `case-hall` model, from its
                            `system/hallParameters`. This is what the ROM is
                            calibrated against, because it is the case with
                            result data on disk. Rack names match the CFD
                            function-object tags (rA00 ... rB11) so calibration
                            can join on them directly.

Both produce the same node graph:

    4 fan-wall modules -> 4 cold zones -> 24 racks -> hot aisle -> return -> modules

Cold zones are (row A | row B) x (west half | east half) of the pod. The split
by half is what lets a single fan-wall module going offline produce an
asymmetric result; the split by row is what lets the two rows differ.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .constants import to_kelvin

@dataclass(frozen=True)
class RackSpec:
    name: str  # telemetry / actor binding key, e.g. "A05" or "rA04"
    row: str  # "A" or "B"
    position: int  # 0-based position along the row, west to east
    design_kw: float  # nameplate air-side load
    rack_class: str  # "b300", "ib_leaf", "net", ...
    zone: str  # cold zone it breathes from


@dataclass(frozen=True)
class ModuleSpec:
    name: str  # "W1" / "W2" / "E1" / "E2" (export halls) or "A1".."B2" (case-hall)
    end: str  # "west" or "east"
    airflow_m3h: float  # nameplate volumetric flow at full speed
    capacity_kw: float  # net sensible cooling capacity


@dataclass(frozen=True)
class ZoneSpec:
    name: str
    row: str
    half: str  # "west" or "east"
    volume_m3: float


@dataclass(frozen=True)
class HallSpec:
    name: str
    racks: tuple[RackSpec, ...]
    modules: tuple[ModuleSpec, ...]
    zones: tuple[ZoneSpec, ...]
    hot_aisle_volume_m3: float
    return_volume_m3: float
    supply_temp_c: float
    design_delta_t_k: float
    allowable_max_c: float
    recommended_max_c: float
    notes: dict = field(default_factory=dict)

    # -- convenience lookups -------------------------------------------------
    @property
    def rack_names(self) -> list[str]:
        return [r.name for r in self.racks]

    @property
    def module_names(self) -> list[str]:
        return [m.name for m in self.modules]

    @property
    def zone_names(self) -> list[str]:
        return [z.name for z in self.zones]

    @property
    def design_load_kw(self) -> float:
        return sum(r.design_kw for r in self.racks)

    @property
    def installed_capacity_kw(self) -> float:
        return sum(m.capacity_kw for m in self.modules)

    def zone_index(self, name: str) -> int:
        return self.zone_names.index(name)

    def rack_zone_indices(self) -> list[int]:
        return [self.zone_index(r.zone) for r in self.racks]

    def supply_temp_k(self) -> float:
        return to_kelvin(self.supply_temp_c)


def _zone_name(row: str, half: str) -> str:
    return f"cold_{row}_{half}"


def _build_zones(row_letters, cold_volume_per_zone_m3) -> tuple[ZoneSpec, ...]:
    return tuple(
        ZoneSpec(_zone_name(row, half), row, half, cold_volume_per_zone_m3)
        for row in row_letters
        for half in ("west", "east")
    )


def _assign_zone(row: str, position: int, racks_per_row: int) -> str:
    half = "west" if position < racks_per_row / 2 else "east"
    return _zone_name(row, half)


# ---------------------------------------------------------------------------
# As-built halls from a CFD export (the twin's live configuration)
# ---------------------------------------------------------------------------

# Rack tag suffix in an export's `rack_schedule_kw` ("A03-HD") -> twin rack
# class. A hall's own hall.json can replace these rules.
DEFAULT_CLASS_RULES = (
    (r"^HD$", "b300"),
    (r"^NET$", "net"),
    (r"^SPARE$", "spare"),
)


def schedule_from_export(
    p: dict,
    class_rules=DEFAULT_CLASS_RULES,
    driven_min_kw: float | None = None,
) -> dict[str, tuple[float, str]]:
    """The export's own `rack_schedule_kw` (`A04-HD: 36.0`) as a twin schedule.

    `class_rules` is a list of (regex on the tag suffix, rack class); the first
    match wins and anything unmatched is "net". If `driven_min_kw` is given,
    `b300` racks below it are demoted to "hd" so the auto profile only moves the
    genuinely high-density racks.
    """
    rules = [(re.compile(rx), klass) for rx, klass in class_rules]
    out = {}
    for tag, kw in p["rack_schedule_kw"].items():
        num, _, cab = tag.partition("-")
        klass = next((k for rx, k in rules if rx.match(cab)), "net")
        if klass == "b300" and driven_min_kw is not None and kw < driven_min_kw:
            klass = "hd"
        out[num] = (float(kw), klass)
    return out


def from_cfd_export(
    path: str | Path,
    schedule: dict[str, tuple[float, str]] | None = None,
    design_delta_t_k: float = 15.0,
    *,
    name: str = "hall",
    fanwall_per_end_m3h: float = 130000.0,
    fanwall_per_end_kw: float = 475.0,
    modules_per_end: int = 2,
    supply_temp_c: float = 28.0,
    allowable_max_c: float = 35.0,
    recommended_max_c: float = 27.0,
) -> HallSpec:
    """Build a hall spec from a FreeCAD CFD export contract.

    `schedule` maps rack number ("A05") to (air kW, class). Defaults to the
    export's own `rack_schedule_kw`, classed by `schedule_from_export`. The fan
    wall at each end is `modules_per_end` independently failable modules sharing
    the per-end nameplate airflow and capacity.
    """
    p = json.loads(Path(path).read_text())
    mm = p["scale"]  # 0.001, model mm -> m

    room = p["room"]
    room_x = [v * mm for v in room["x"]]
    room_y = [v * mm for v in room["y"]]
    eave = room["eave"] * mm

    hac = p["hac"]
    hac_x = [v * mm for v in hac["x"]]
    hac_y = [v * mm for v in hac["y"]]
    baffle_z = [v * mm for v in hac["baffle_z"]]

    rows = p["racks"]["rows"]
    rack_h = p["racks"]["h"] * mm
    pod_len = hac_x[1] - hac_x[0]

    schedule = schedule or schedule_from_export(p)
    racks_per_row = len([k for k in schedule if k.startswith("A")])

    racks = []
    for row in ("A", "B"):
        for i in range(racks_per_row):
            key = f"{row}{i + 1:02d}"
            kw, klass = schedule[key]
            racks.append(
                RackSpec(
                    name=key,
                    row=row,
                    position=i,
                    design_kw=kw,
                    rack_class=klass,
                    zone=_assign_zone(row, i, racks_per_row),
                )
            )

    # Cold aisle for row A is the strip from the wall to the row's intake face;
    # for row B it is the strip from its intake face to the far wall. Zone
    # volume runs the full free height and half the pod length.
    cold_depth = {
        "A": rows["A"]["intake_y"] * mm - room_y[0],
        "B": room_y[1] - rows["B"]["intake_y"] * mm,
    }
    zones = tuple(
        ZoneSpec(
            _zone_name(row, half),
            row,
            half,
            cold_depth[row] * (pod_len / 2.0) * eave,
        )
        for row in ("A", "B")
        for half in ("west", "east")
    )

    hot_volume = (hac_y[1] - hac_y[0]) * pod_len * baffle_z[1]

    fw = p["fanwall"]
    fw_w = (fw["y"][1] - fw["y"][0]) * mm
    fw_d = (fw["w_x"][1] - fw["w_x"][0]) * mm
    fw_top = fw["top"] * mm
    rack_solid = len(racks) * 0.6 * 1.2 * rack_h

    room_volume = (room_x[1] - room_x[0]) * (room_y[1] - room_y[0]) * eave
    return_volume = max(
        50.0,
        room_volume
        - hot_volume
        - rack_solid
        - 2 * fw_w * fw_d * fw_top
        - sum(z.volume_m3 for z in zones),
    )

    # Each end's fan wall is split into independently failable modules; the
    # export (and hall.json) quote per-end totals.
    n_mod = int(modules_per_end)
    modules = tuple(
        ModuleSpec(
            f"{tag}{i}", end, fanwall_per_end_m3h / n_mod, fanwall_per_end_kw / n_mod
        )
        for tag, end in (("W", "west"), ("E", "east"))
        for i in range(1, n_mod + 1)
    )

    return HallSpec(
        name=name,
        racks=tuple(racks),
        modules=modules,
        zones=zones,
        hot_aisle_volume_m3=hot_volume,
        return_volume_m3=return_volume,
        supply_temp_c=supply_temp_c,
        design_delta_t_k=design_delta_t_k,
        allowable_max_c=allowable_max_c,
        recommended_max_c=recommended_max_c,
        notes={
            "source": str(path),
            "containment": hac.get("scheme", ""),
            "room_volume_m3": round(room_volume, 1),
        },
    )


# ---------------------------------------------------------------------------
# case-hall (the calibration configuration)
# ---------------------------------------------------------------------------

DEFAULT_HALL_PARAMETERS = (
    Path(__file__).resolve().parents[3]
    / "cfd-cabinet-cooling"
    / "case-hall"
    / "system"
    / "hallParameters"
)


def read_hall_parameters(path: str | Path = DEFAULT_HALL_PARAMETERS) -> dict:
    """Parse `key value` lines out of hallParameters, dropping # comments.

    Mirrors make_hall_dicts.read_params so the ROM reads the same file the CFD
    was generated from rather than a transcription of it.
    """
    out: dict[str, object] = {}
    for raw in Path(path).read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        key = parts[0]
        if len(parts) == 1:
            out[key] = ""
            continue
        val = " ".join(parts[1:])
        try:
            out[key] = float(val)
        except ValueError:
            out[key] = val
    return out


def from_hall_parameters(
    path: str | Path = DEFAULT_HALL_PARAMETERS,
    rack_loads_kw: dict[str, float] | None = None,
) -> HallSpec:
    """Build a spec matching the parametric case-hall CFD model.

    Rack names are the CFD function-object tags (rA00 ... rB11), so per-rack
    calibration data joins on `name` with no translation layer.
    """
    p = read_hall_parameters(path)

    n = int(p["nRacksPerRow"])
    pitch = float(p["rackPitch"])
    pod_len = n * pitch
    side = float(p["sideAisle"])
    plenum_floor = float(p["plenumFloorZ"])
    plenum_h = float(p["plenumHeight"])
    hall_w = float(p["hallWidth"])
    hot_w = float(p["hotAisleWidth"])
    rack_d = float(p["rackDepth"])
    cont_z = plenum_floor - float(p["containmentGap"])

    unit_d = float(p["unitDepth"])
    unit_w = float(p["unitWidth"])
    unit_h = float(p["unitHeight"])
    rear_gap = float(p["rearGap"])
    clearance = float(p["clearance"])
    lx = 2 * (rear_gap + unit_d + clearance) + pod_len

    load_kw = float(p["rackLoad_kW"])
    racks = []
    for row in ("A", "B"):
        for i in range(n):
            name = f"r{row}{i:02d}"
            kw = (rack_loads_kw or {}).get(name, load_kw)
            racks.append(
                RackSpec(
                    name=name,
                    row=row,
                    position=i,
                    design_kw=kw,
                    rack_class="hd",
                    zone=_assign_zone(row, i, n),
                )
            )

    zones = tuple(
        ZoneSpec(
            _zone_name(row, half),
            row,
            half,
            side * (pod_len / 2.0) * plenum_floor,
        )
        for row in ("A", "B")
        for half in ("west", "east")
    )

    hot_volume = hot_w * pod_len * cont_z

    hall_volume = lx * hall_w * (plenum_floor + plenum_h)
    rack_solid = len(racks) * pitch * rack_d * float(p["rackHeight"])
    unit_solid = 2 * unit_d * unit_w * unit_h
    return_volume = max(
        50.0,
        hall_volume
        - hot_volume
        - rack_solid
        - unit_solid
        - sum(z.volume_m3 for z in zones),
    )

    per_module_m3h = float(p["unitAirflow_m3h"])
    per_module_kw = float(p["unitCapacity_kW"])
    n_mod = int(p["modulesPerUnit"])
    modules = tuple(
        ModuleSpec(f"{tag}{i + 1}", end, per_module_m3h, per_module_kw)
        for tag, end in (("A", "west"), ("B", "east"))
        for i in range(n_mod)
    )

    return HallSpec(
        name="case-hall",
        racks=tuple(racks),
        modules=modules,
        zones=zones,
        hot_aisle_volume_m3=hot_volume,
        return_volume_m3=return_volume,
        supply_temp_c=float(p["supplyTemp_C"]),
        design_delta_t_k=float(p["serverDeltaT_K"]),
        allowable_max_c=float(p["allowableMax_C"]),
        recommended_max_c=float(p["recommendedMax_C"]),
        notes={"source": str(path), "hall_volume_m3": round(hall_volume, 1)},
    )


# ---------------------------------------------------------------------------
# Hall directories: which hall the twin runs
# ---------------------------------------------------------------------------
#
# A hall directory holds everything site-specific, so the code carries none:
#
#   <hall>/hall.json           name, export file, schedule, fan wall nameplate
#   <hall>/<export>.json       the FreeCAD CFD export contract
#   <hall>/<params>.json       optional: this hall's own ROM calibration
#   <hall>/geometry/           optional: the viewer bundle (prepare_geometry.py)
#
# `--hall` / DTHALL_HALL names one. A name is looked up in each directory on
# DTHALL_HALLS_DIR (os.pathsep-separated), then in the packaged `halls/`, which
# ships the synthetic `example` hall so the twin runs and tests with no site
# data. A path to a directory is used as is. "case-hall" is the parametric
# calibration hall from cfd-cabinet-cooling.

PACKAGED_HALLS = Path(__file__).with_name("halls")
DEFAULT_HALL = "example"
CASE_HALL = "case-hall"


def hall_search_path() -> list[Path]:
    extra = os.environ.get("DTHALL_HALLS_DIR", "")
    roots = [Path(d).expanduser() for d in extra.split(os.pathsep) if d]
    return roots + [PACKAGED_HALLS]


def available_halls() -> list[str]:
    names = {CASE_HALL}
    for root in hall_search_path():
        if root.is_dir():
            names.update(d.name for d in root.iterdir() if (d / "hall.json").is_file())
    return sorted(names)


def resolve_hall_dir(hall: str | Path) -> Path:
    """The directory for a hall name or path. Raises FileNotFoundError."""
    p = Path(hall).expanduser()
    if (p / "hall.json").is_file():
        return p.resolve()
    if p.name == str(hall):  # a bare name: search for it
        for root in hall_search_path():
            if (root / str(hall) / "hall.json").is_file():
                return (root / str(hall)).resolve()
    raise FileNotFoundError(
        f"no hall {str(hall)!r}: not a directory with hall.json, and not found on "
        f"DTHALL_HALLS_DIR or in {PACKAGED_HALLS}. Available: "
        + ", ".join(available_halls())
    )


def from_hall_dir(hall_dir: str | Path) -> HallSpec:
    """Build the spec a hall directory describes. See the section comment."""
    d = Path(hall_dir).resolve()
    cfg = json.loads((d / "hall.json").read_text())
    export_path = d / cfg.get("export", "export_params.json")
    export = json.loads(export_path.read_text())

    sched = cfg.get("schedule", "from_export")
    if sched == "from_export":
        schedule = schedule_from_export(
            export,
            class_rules=cfg.get("class_rules", DEFAULT_CLASS_RULES),
            driven_min_kw=cfg.get("driven_min_kw"),
        )
    else:
        schedule = {k: (float(v[0]), str(v[1])) for k, v in sched.items()}

    fw = cfg.get("fanwall", {})
    spec = from_cfd_export(
        export_path,
        schedule=schedule,
        design_delta_t_k=float(cfg.get("design_delta_t_k", 15.0)),
        name=cfg.get("name", d.name),
        fanwall_per_end_m3h=float(fw.get("per_end_m3h", 130000.0)),
        fanwall_per_end_kw=float(fw.get("per_end_kw", 475.0)),
        modules_per_end=int(fw.get("modules_per_end", 2)),
        supply_temp_c=float(cfg.get("supply_temp_c", 28.0)),
        allowable_max_c=float(cfg.get("allowable_max_c", 35.0)),
        recommended_max_c=float(cfg.get("recommended_max_c", 27.0)),
    )

    # Optional: the fan walls' operating duty in kg/s, taken as 100 % fan speed,
    # when the CFD ran them at duty rather than at nameplate airflow.
    duty = fw.get("duty_kgs")
    if duty is not None:
        from .constants import density

        m3h = float(duty) / density(to_kelvin(spec.supply_temp_c)) * 3600.0
        spec = replace(
            spec, modules=tuple(replace(m, airflow_m3h=m3h) for m in spec.modules)
        )

    notes = dict(spec.notes)
    notes["hall_dir"] = str(d)
    params = cfg.get("params")
    notes["params"] = str(d / params) if params else None
    geometry = d / cfg.get("geometry", "geometry")
    notes["geometry"] = str(geometry) if (geometry / "manifest.json").is_file() else None
    return replace(spec, notes=notes)


def load_hall(hall: str | Path | None = None) -> HallSpec:
    """The hall the twin should run: `hall`, else $DTHALL_HALL, else "example"."""
    hall = hall or os.environ.get("DTHALL_HALL") or DEFAULT_HALL
    if str(hall) == CASE_HALL:
        return from_hall_parameters()
    return from_hall_dir(resolve_hall_dir(hall))
