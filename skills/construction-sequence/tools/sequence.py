#!/usr/bin/env python3
"""Compile a construction sequence: a plan file plus a model, out to a dated,
checked plan that the 4D viewer plays.

    python3 sequence.py PLAN.yaml [--mode refit|ground_up] [--out DIR]

Inputs
  PLAN.yaml   layers of tasks, each with a duration, its predecessors, and rules
              saying which model parts it builds, removes or uses temporarily.
              templates/sequence.template.yaml is the shape.
  parts.json  the model's solids (model-review's part table: name, label, tree
              path, world bounding box in mm).
  overlays    the model's 2D linework (extract_overlays.py).

Outputs, in --out (default: beside the plan)
  plan.json   tasks with dates, the part -> task map, overlay windows, service
              access zones and every check. The viewer reads this.
  plan.md     the same as a programme table and a checks list, for review.

A part is claimed by the first task (in file order) whose `builds` rules match
it. Durations are working days on the plan's calendar. Dependencies are
finish-to-start unless written "ID:SS" or "ID:FF"; a lag is "+N" or "-N"
working days, so "L2.1+5" (five clear working days after L2.1 finishes) and
"L3.2:SS+3" both work.

Nothing here invents a duration or a dependency. A task without `days` is an
error, and every task carries a `source` so a reviewer can see whether a number
came from a programme, a vendor, or an assumption someone accepted.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass, field

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crane  # noqa: E402  (beside this file)
import delivery  # noqa: E402

DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DEP = re.compile(r"^\s*(?P<id>[^:+\-\s?][^:+\s?]*?)\s*(?::(?P<kind>FS|SS|FF))?"
                 r"\s*(?:(?P<sign>[+-])\s*(?P<lag>\d+))?\s*(?P<opt>\?)?\s*$", re.I)


class PlanError(ValueError):
    """A plan that cannot be compiled: the message says what to fix."""


class NoTasks(PlanError):
    """The plan has no tasks in this mode (a refit-only plan, say)."""


# ------------------------------------------------------------------ rules

def _compile_rule(rule):
    if isinstance(rule, str):
        rule = {"path": rule}
    if not isinstance(rule, dict) or not rule:
        raise PlanError(f"rule must be a mapping or a group label, got {rule!r}")
    unknown = set(rule) - {"path", "label", "name"}
    if unknown:
        raise PlanError(f"rule keys are path, label and name; got {sorted(unknown)}")
    out = {}
    if "path" in rule:
        # one group, or a list: every one on the tree path
        ps = rule["path"] if isinstance(rule["path"], list) else [rule["path"]]
        out["path"] = [re.compile(str(p)) if str(p).startswith("^") else str(p) for p in ps]
    if "label" in rule:
        out["label"] = re.compile(str(rule["label"]))
    if "name" in rule:
        out["name"] = str(rule["name"])
    return out


def compile_rules(rules):
    """A list of rules is an OR; the keys inside one rule are an AND."""
    if rules is None:
        return []
    if not isinstance(rules, list):
        rules = [rules]
    return [_compile_rule(r) for r in rules]


def matches(item, rules):
    """True if any rule matches. `path` matches any group on the tree path
    (exactly, or as a regex when it starts with ^), and a list of them must
    all be there; `label` is a regex search
    on the label; `name` is the FreeCAD internal name, exactly."""
    for rule in rules:
        ok = True
        if "path" in rule:
            groups = item.get("path", [])
            ok = all((p in groups) if isinstance(p, str)
                     else any(p.search(g) for g in groups) for p in rule["path"])
        if ok and "label" in rule:
            ok = bool(rule["label"].search(item.get("label", "")))
        if ok and "name" in rule:
            ok = item.get("name") == rule["name"]
        if ok:
            return True
    return False


# --------------------------------------------------------------- calendar

class Calendar:
    """Working days from a start date. Day 0 is the first working day on or
    after the start; a task of N days occupying days s..s+N-1 finishes at the
    end of day s+N-1."""

    def __init__(self, start, workdays=("mon", "tue", "wed", "thu", "fri"),
                 holidays=()):
        self.workdays = {DAYS[d.lower()[:3]] for d in workdays}
        if not self.workdays:
            raise PlanError("calendar has no working days")
        self.holidays = {_date(h) for h in holidays}
        self.start = _date(start)
        self._days = []

    def _is_work(self, d):
        return d.weekday() in self.workdays and d not in self.holidays

    def date(self, index):
        """Calendar date of working day `index` (0-based)."""
        if index < 0:
            raise PlanError("a task would start before the plan start; check "
                            "negative lags")
        d = self._days[-1] + dt.timedelta(days=1) if self._days else self.start
        while len(self._days) <= index:
            while not self._is_work(d):
                d += dt.timedelta(days=1)
            self._days.append(d)
            d += dt.timedelta(days=1)
        return self._days[index]


def _date(value):
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise PlanError(f"not a date (YYYY-MM-DD): {value!r}") from exc


# ------------------------------------------------------------------ tasks

@dataclass
class Task:
    id: str
    name: str
    layer: str
    days: int
    after: list
    source: str
    builds: list = field(default_factory=list)
    removes: list = field(default_factory=list)
    temp: list = field(default_factory=list)
    lift: bool = False
    crane: dict | None = None
    delivery: dict | None = None
    lay: dict | None = None        # buried services laid piece by piece in a trench
    weather: str | None = None     # "dry": goes ahead on dry days only
    wet_days: int = 0              # allowance for lost wet days, in `days`
    note: str = ""
    es: int = 0          # early start, working-day index
    ef: int = 0          # early finish, exclusive
    ls: int = 0
    lf: int = 0


def _lay_spec(tid, spec):
    """`lay: true`, or `lay: {order: downstream_first | name, trench_m: 0.6}`."""
    if not spec:
        return None
    spec = {} if spec is True else dict(spec)
    order = spec.setdefault("order", "name")
    if order not in ("name", "downstream_first"):
        raise PlanError(f"task {tid}: lay order is name or downstream_first, got {order!r}")
    spec["trench_m"] = float(spec.get("trench_m", 0.6))
    return spec


def _natural(text):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", text)]


def lay_order(names, named, order):
    """The order a task's buried parts go in. `downstream_first` lays a
    gravity drain from its outfall upstream (the deepest invert first), each
    pit or chamber (a part that reaches the surface) just before the first
    pipe that meets it; `name` goes by label, run by run."""
    if order == "name":
        return sorted(names, key=lambda n: _natural(named[n]["label"]))
    pits = [n for n in names if named[n]["bbox"][5] >= -50]
    pipes = sorted((n for n in names if n not in pits), key=lambda n: named[n]["bbox"][2])
    out, placed = [], set()
    for n in pipes:
        b = named[n]["bbox"]
        for q in pits:
            if q not in placed and _touches(b, named[q]["bbox"], gap=300):
                out.append(q)
                placed.add(q)
        out.append(n)
    return out + [q for q in pits if q not in placed]


def parse_dep(text):
    """'ID', 'ID+N', 'ID:SS+N', with a trailing '?' for a predecessor that
    only exists in some modes. Returns (id, kind, lag, optional)."""
    m = DEP.match(str(text))
    if not m:
        raise PlanError(f"cannot read dependency {text!r}: write ID, ID+N or ID:SS+N")
    lag = int(m["lag"] or 0) * (-1 if m["sign"] == "-" else 1)
    return m["id"], (m["kind"] or "FS").upper(), lag, bool(m["opt"])


def load_tasks(plan, mode):
    layers, tasks = [], []
    seen, all_ids = set(), set()
    for layer in plan.get("layers") or []:
        if "id" not in layer or "name" not in layer:
            raise PlanError("every layer needs an id and a name")
        layers.append({"id": str(layer["id"]), "name": layer["name"],
                       "colour": layer.get("colour", "#888888"),
                       "note": layer.get("note", "")})
        for t in layer.get("tasks") or []:
            all_ids.add(str(t.get("id", "")))
            modes = t.get("modes")
            if modes and mode not in modes:
                continue
            tid = str(t.get("id", ""))
            if not tid:
                raise PlanError(f"a task in layer {layer['id']} has no id")
            if tid in seen:
                raise PlanError(f"task id {tid} is used twice")
            seen.add(tid)
            if "days" not in t:
                raise PlanError(f"task {tid} has no duration (days); a duration "
                                f"is never assumed")
            if "source" not in t:
                raise PlanError(f"task {tid} has no source for its duration")
            weather = t.get("weather")
            if weather not in (None, "dry"):
                raise PlanError(f"task {tid}: weather is \"dry\" or left out, got {weather!r}")
            wet = int(t.get("wet_days") or 0)
            if wet and weather != "dry":
                raise PlanError(f"task {tid}: wet_days is an allowance for a dry-days-only task")
            if wet > int(t["days"]):
                raise PlanError(f"task {tid}: wet_days ({wet}) is part of days ({t['days']})")
            tasks.append(Task(
                id=tid, name=t.get("name", tid), layer=str(layer["id"]),
                days=int(t["days"]), after=[parse_dep(d) for d in t.get("after") or []],
                source=str(t["source"]), builds=compile_rules(t.get("builds")),
                removes=compile_rules(t.get("removes")),
                temp=compile_rules(t.get("temp")), lift=bool(t.get("lift")),
                crane=t.get("crane"), delivery=t.get("delivery"),
                weather=weather, wet_days=wet, note=t.get("note", ""),
                lay=_lay_spec(tid, t.get("lay"))))
    if not tasks:
        raise NoTasks("the plan has no tasks for this mode")
    return layers, tasks, all_ids


def schedule(tasks, all_ids=()):
    """Forward and backward pass. Raises on unknown predecessors and cycles.
    An optional predecessor ('ID?') that is in the plan but not in this mode
    is dropped; one that is in no mode is still an error."""
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        kept = []
        for pid, kind, lag, optional in t.after:
            if pid in by_id:
                kept.append((pid, kind, lag))
            elif optional and pid in all_ids:
                continue
            else:
                raise PlanError(f"task {t.id} follows {pid}, which is not in the "
                                f"plan (or not in this mode; write {pid}? if that "
                                f"is intended)")
        t.after = kept
    order, state = [], {}

    def visit(t, trail):
        if state.get(t.id) == 2:
            return
        if state.get(t.id) == 1:
            raise PlanError("dependency cycle: " + " -> ".join(trail + [t.id]))
        state[t.id] = 1
        for pid, _, _ in t.after:
            visit(by_id[pid], trail + [t.id])
        state[t.id] = 2
        order.append(t)

    for t in tasks:
        visit(t, [])

    # Finishes are exclusive here (a 3-day task starting on day 0 ends at 3), so
    # a zero-day milestone needs no special case: it starts and ends together.
    for t in order:
        es = 0
        for pid, kind, lag in t.after:
            p = by_id[pid]
            if kind == "FS":
                es = max(es, p.ef + lag)
            elif kind == "SS":
                es = max(es, p.es + lag)
            else:                                   # FF
                es = max(es, p.ef + lag - t.days)
        t.es = max(es, 0)
        t.ef = t.es + t.days
    end = max(t.ef for t in tasks)
    succ = {t.id: [] for t in tasks}
    for t in tasks:
        for pid, kind, lag in t.after:
            succ[pid].append((t, kind, lag))
    for t in reversed(order):
        lf = end
        for s, kind, lag in succ[t.id]:
            if kind == "FS":
                lf = min(lf, s.ls - lag)
            elif kind == "SS":
                lf = min(lf, s.ls - lag + t.days)
            else:
                lf = min(lf, s.lf - lag)
        t.lf = lf
        t.ls = lf - t.days
    return end


# ----------------------------------------------------------------- geometry

def _overlap_xy(a, b):
    w = min(a[3], b[3]) - max(a[0], b[0])
    h = min(a[4], b[4]) - max(a[1], b[1])
    return max(w, 0) * max(h, 0)


def _area(b):
    return max(b[3] - b[0], 0) * max(b[4] - b[1], 0)


def supports(parts, gap_mm=60.0, min_share=0.3, footprints=None):
    """For each part, the parts it sits on: a lower part whose top is within
    `gap_mm` of this part's underside and which carries at least `min_share`
    of its footprint. Axis-aligned boxes, so it is a screen, not a structural
    check; a lower part with a drawn outline in `footprints` ({name: [polygon,
    ...]}, a slab's L-shapes and strips) is judged by that outline instead."""
    footprints = footprints or {}
    out = {}
    for p in parts:
        b = p["bbox"]
        if _area(b) <= 0:
            continue
        under = []
        for q in parts:
            if q is p:
                continue
            c = q["bbox"]
            if abs(c[5] - b[2]) <= gap_mm and c[2] < b[2] - 1:
                if q["name"] in footprints:
                    share = _share_in(b, footprints[q["name"]])
                else:
                    share = _overlap_xy(b, c) / _area(b)
                if share >= min_share:
                    under.append(q["name"])
        if under:
            out[p["name"]] = under
    return out


def _share_in(b, polys, n=6):
    """The share of box b's plan that lies inside the polygons, by sampling."""
    inside = 0
    for i in range(n):
        for j in range(n):
            x = b[0] + (b[3] - b[0]) * (i + 0.5) / n
            y = b[1] + (b[4] - b[1]) * (j + 0.5) / n
            inside += any(delivery._in_poly(x, y, p) for p in polys)
    return inside / (n * n)


def _touches(a, b, gap=50.0):
    """Boxes within `gap` mm of each other on every axis: a connection."""
    return all(a[i] - gap <= b[i + 3] and b[i] - gap <= a[i + 3] for i in range(3))


def _rule_text(rule):
    """A plan rule as a reader sees it: 'path GEN 1 UNIT, label ^P-LT'."""
    if not isinstance(rule, dict):
        return f"group {rule}"
    out = []
    for k in ("path", "label", "name"):
        if k in rule:
            v = rule[k]
            out.append(f"{k} {' and '.join(v) if isinstance(v, list) else v}")
    return ", ".join(out)


def access_zones(parts, rules_list, solids, gone=()):
    """Service clearance boxes round each target, and what stands in them.

    Not an obstruction: what the target stands on (or anything lower than its
    base), what touches it (its own pipes and cables end at it), anything a
    task removes (`gone`), and anything matching the zone's `ignore` rules.
    One finding per target, listing what is in the way."""
    zones, clashes = [], []
    for spec in rules_list:
        rules = compile_rules(spec.get("targets"))
        ignore = compile_rules(spec.get("ignore"))
        c = float(spec.get("clearance_m", 1.0)) * 1000.0
        for p in parts:
            if not matches(p, rules):
                continue
            b = p["bbox"]
            box = [b[0] - c, b[1] - c, b[2], b[3] + c, b[4] + c, b[5]]
            zones.append({"name": spec.get("name", "access"), "part": p["name"],
                          "label": p["label"], "box": box,
                          "clearance_m": c / 1000.0, "rule": rules_list.index(spec)})
            hits = []
            for q in solids:
                d = q["bbox"]
                if (q["name"] == p["name"] or q["name"] in gone
                        or d[5] <= b[2] + 60 or _touches(b, d)
                        or matches(q, ignore)):
                    continue
                if all(d[i] < box[i + 3] and d[i + 3] > box[i] for i in range(3)):
                    hits.append(q["label"])
            if hits:
                clashes.append({"zone": spec.get("name", "access"),
                                "target": p["label"], "part": p["name"],
                                "obstructions": sorted(set(hits))})
    return zones, clashes


# ------------------------------------------------------------------ compile

def compile_plan(plan, parts, overlays, mode=None):
    mode = mode or plan.get("mode", "ground_up")
    if mode not in ("refit", "ground_up"):
        raise PlanError("mode is refit or ground_up")
    cal = Calendar(plan["start"], **(plan.get("calendar") or {}))
    layers, tasks, all_ids = load_tasks(plan, mode)
    end = schedule(tasks, all_ids)
    by_id = {t.id: t for t in tasks}

    def for_mode(key):
        """A rule list, or {refit: [...], ground_up: [...], all: [...]}."""
        value = plan.get(key)
        if isinstance(value, dict):
            unknown = set(value) - {"refit", "ground_up", "all"}
            if unknown:
                raise PlanError(f"{key} keys are refit, ground_up and all; got "
                                f"{sorted(unknown)}")
            value = (value.get("all") or []) + (value.get(mode) or [])
        return compile_rules(value)

    exclude = for_mode("exclude")
    existing = for_mode("existing")
    context = for_mode("context")
    checks = []

    solids = [p for p in parts if not matches(p, exclude)]
    part_state = {}
    claimed = {t.id: 0 for t in tasks}
    for p in solids:
        rec = {}
        if matches(p, existing):
            rec["build"] = "existing"
        else:
            for t in tasks:
                if matches(p, t.builds):
                    rec["build"] = t.id
                    claimed[t.id] += 1
                    break
        for t in tasks:
            if matches(p, t.removes):
                rec["remove"] = t.id
                claimed[t.id] += 1
                break
        for t in tasks:
            if matches(p, t.temp):
                rec.setdefault("temp", []).append(t.id)
                claimed[t.id] += 1
        if not rec:
            checks.append({"level": "warn", "check": "unassigned",
                           "text": f"no task builds {p['label']} "
                                   f"({' / '.join(p.get('path', []))})"})
            rec["build"] = None
        part_state[p["name"]] = rec

    overlay_state = {}
    for o in overlays:
        if matches(o, exclude):
            continue
        rec = {}
        if matches(o, context):
            rec["always"] = True
        for t in tasks:
            if matches(o, t.temp):
                rec.setdefault("temp", []).append(t.id)
                claimed[t.id] += 1
            if matches(o, t.builds):
                rec.setdefault("build", t.id)
                claimed[t.id] += 1
        if rec:
            overlay_state[o["name"]] = rec

    for t in tasks:
        if (t.builds or t.removes or t.temp) and not claimed[t.id]:
            checks.append({"level": "warn", "check": "empty-rule",
                           "text": f"task {t.id} {t.name}: its rules match nothing "
                                   f"in the model"})

    # Nothing goes up before what it stands on.
    names = {p["name"]: p for p in solids}
    outlines = {}
    for o in overlays:
        if o.get("footprint") and o.get("solid"):
            outlines.setdefault(o["solid"], []).extend(
                [[(q[0], q[1]) for q in ln[:-1]] for ln in o["lines"]])
    for name, under in supports(solids, footprints=outlines).items():
        mine = part_state[name].get("build")
        if mine in (None, "existing"):
            continue
        start = by_id[mine].es
        for u in under:
            theirs = part_state.get(u, {}).get("build")
            if theirs in (None, "existing") or theirs == mine:
                continue
            if by_id[theirs].ef > start:
                checks.append({
                    "level": "error", "check": "support",
                    "text": f"{names[name]['label']} ({mine}, starts "
                            f"{cal.date(start)}) sits on {names[u]['label']} "
                            f"({theirs}, finishes {cal.date(max(by_id[theirs].ef - 1, 0))})"})

    # Crane logistics: set-ups, pads, the drive in and out, truck parking,
    # idle time. All against what stands on the day (tools/crane.py).
    crane_checks, setups, crane_notes = crane.check(plan, tasks, by_id, part_state, overlays,
                                       overlay_state, solids, cal, matches,
                                       compile_rules)
    checks.extend(crane_checks)
    delivery_checks, deliveries = delivery.check(plan, tasks, by_id, part_state, overlays,
                                                 overlay_state, solids, cal, matches,
                                                 compile_rules, crane_setups=setups)
    checks.extend(delivery_checks)
    for t in tasks:
        if t.weather == "dry" and not t.wet_days:
            checks.append({"level": "warn", "check": "weather",
                           "text": f"{t.id} goes ahead on dry days only, and its {t.days} "
                                   f"days allow none for rain: set wet_days from the "
                                   f"site's rain days for {cal.date(t.es):%B}"})

    gone = {n for n, rec in part_state.items() if rec.get("remove")}
    # The requirements the service clearances answer to: each rule's `basis`
    # names rows of `requirements.rows`; a row's `min_m` is the least
    # clearance it allows.
    reqs = plan.get("requirements") or {}
    rows = reqs.get("rows") or {}
    service_rules = []
    for spec in plan.get("service_access") or []:
        name = spec.get("name", "access")
        basis = [str(b) for b in spec.get("basis") or []]
        for b in basis:
            if b not in rows:
                checks.append({"level": "error", "check": "requirement",
                               "text": f"{name} cites {b}, which requirements.rows does not hold"})
            elif rows[b].get("min_m") is not None and \
                    float(spec.get("clearance_m", 1.0)) < float(rows[b]["min_m"]):
                checks.append({"level": "warn", "check": "requirement",
                               "text": f"{name}: {spec.get('clearance_m', 1.0)} m clearance is "
                                       f"less than {b} asks ({rows[b]['min_m']} m: "
                                       f"{rows[b].get('text', '')})"})
        if not basis:
            checks.append({"level": "warn", "check": "requirement",
                           "text": f"{name}: its {spec.get('clearance_m', 1.0)} m clearance "
                                   f"cites no requirement"})
        service_rules.append({"name": name, "clearance_m": float(spec.get("clearance_m", 1.0)),
                              "targets": [_rule_text(r) for r in spec.get("targets") or []],
                              "ignore": [_rule_text(r) for r in spec.get("ignore") or []],
                              "basis": basis, "note": spec.get("note", "")})
    zones, clashes = access_zones(solids, plan.get("service_access") or [],
                                  solids, gone)
    for c in clashes:
        shown = ", ".join(c["obstructions"][:4])
        more = len(c["obstructions"]) - 4
        if more > 0:
            shown += f" and {more} more"
        checks.append({"level": "warn", "check": "access", "part": c["part"],
                       "text": f"{c['zone']} round {c['target']}: {shown} in the "
                               f"clearance zone"})

    names_by = {p["name"]: p for p in solids}

    def task_out(t):
        if t.days:
            start, finish = cal.date(t.es), cal.date(t.ef - 1)
        else:
            # a milestone is shown at the end of the day its predecessor ends
            start = finish = cal.date(max(t.es - 1, 0))
        return {"id": t.id, "name": t.name, "layer": t.layer, "days": t.days,
                "start": start.isoformat(), "finish": finish.isoformat(),
                "float_days": t.ls - t.es, "critical": t.ls == t.es,
                "after": [f"{a}{'' if k == 'FS' else ':' + k}"
                          f"{'' if not g else ('+' if g > 0 else '') + str(g)}"
                          for a, k, g in t.after],
                "source": t.source, "lift": t.lift, "crane": t.crane,
                "setup": setups.get(t.id),
                "delivery": deliveries.get(t.id),
                "weather": t.weather, "wet_days": t.wet_days,
                "lay": ({"order": t.lay["order"], "parts": lay_order([n for n, r in part_state.items()
                                             if r.get("build") == t.id], names_by, t.lay["order"]),
                         "trench_m": t.lay["trench_m"]} if t.lay else None),
                "note": t.note, "parts": claimed[t.id]}

    out_tasks = [task_out(t) for t in sorted(tasks, key=lambda t: (t.es, t.id))]
    for lay in layers:
        mine = [t for t in out_tasks if t["layer"] == lay["id"]]
        lay["start"] = min((t["start"] for t in mine), default=None)
        lay["finish"] = max((t["finish"] for t in mine), default=None)
    return {
        "site": plan.get("site", ""), "mode": mode,
        "start": cal.date(0).isoformat(),
        "finish": cal.date(max(end - 1, 0)).isoformat(),
        "working_days": end, "layers": layers, "tasks": out_tasks,
        "parts": part_state, "overlays": overlay_state,
        "access_zones": zones, "checks": checks,
        "service_rules": service_rules,
        "requirements": {"source": reqs.get("source"),
                         "rows": {k: v for k, v in rows.items()
                                  if any(k in r["basis"] for r in service_rules)}},
        "model": plan.get("model", {}),
        # Passed through for the viewer: crane access route, lane, sizes.
        "logistics": plan.get("logistics", {}),
        "openings": crane_notes["openings"],
        "isolations": crane_notes["isolations"],
        "fence_solids": crane_notes["fence_solids"],
        # Cut away in the view while anything is delivered inside.
        "roof_parts": [p["name"] for p in solids
                       if (plan.get("logistics") or {}).get("roof")
                       and matches(p, compile_rules(plan["logistics"]["roof"]))],
    }


def report(result):
    lines = [f"# Construction sequence: {result['site']} ({result['mode']})", "",
             f"{result['start']} to {result['finish']}, "
             f"{result['working_days']} working days.", "",
             "| Layer | Task | Start | Finish | Days | Float | Parts | Source |",
             "|---|---|---|---|---|---|---|---|"]
    layer_name = {lay["id"]: lay["name"] for lay in result["layers"]}
    for t in result["tasks"]:
        flag = " **critical**" if t["critical"] else ""
        if t.get("weather") == "dry":
            flag += f" (dry days only{', ' + str(t['wet_days']) + ' wet days allowed' if t['wet_days'] else ''})"
        lines.append(f"| {layer_name[t['layer']]} | {t['id']} {t['name']}{flag} | "
                     f"{t['start']} | {t['finish']} | {t['days']} | "
                     f"{t['float_days']} | {t['parts']} | {t['source']} |")
    lines += ["", "## Checks", ""]
    if not result["checks"]:
        lines.append("None.")
    for c in result["checks"]:
        lines.append(f"- **{c['level']}** ({c['check']}): {c['text']}")
    return "\n".join(lines) + "\n"


def load_parts(base, model):
    """model.parts is one part table or a list of them. A table with
    `replaces` (explode_links.py) stands in for those parts of the others."""
    paths = model.get("parts")
    if not paths:
        raise PlanError("model.parts is not set in the plan")
    tables = []
    for p in paths if isinstance(paths, list) else [paths]:
        with open(os.path.join(base, p)) as fh:
            tables.append(json.load(fh))
    replaced = {n for t in tables for n in t.get("replaces", [])}
    return [p for t in tables for p in t["part_table"] if p["name"] not in replaced]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan")
    ap.add_argument("--mode", choices=["refit", "ground_up"])
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    base = os.path.dirname(os.path.abspath(a.plan))
    try:
        with open(a.plan) as fh:
            plan = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        print(f"plan error: {a.plan} is not valid YAML{where}: "
              f"{getattr(exc, 'problem', exc)}. Quote dependencies such as "
              f'"C1:SS+5" and "E0?".', file=sys.stderr)
        return 2
    model = plan.get("model") or {}

    def load(key):
        path = model.get(key)
        if not path:
            raise PlanError(f"model.{key} is not set in the plan")
        with open(os.path.join(base, path)) as fh:
            return json.load(fh)

    try:
        parts = load_parts(base, model)
        overlays = load("overlays")["overlays"] if model.get("overlays") else []
        result = compile_plan(plan, parts, overlays, a.mode)
    except NoTasks as exc:
        print(f"{exc}", file=sys.stderr)
        return 3
    except PlanError as exc:
        print(f"plan error: {exc}", file=sys.stderr)
        return 2
    out = a.out or base
    os.makedirs(out, exist_ok=True)
    stem = f"plan-{result['mode']}"
    with open(os.path.join(out, stem + ".json"), "w") as fh:
        json.dump(result, fh, indent=1)
    with open(os.path.join(out, stem + ".md"), "w") as fh:
        fh.write(report(result))
    errors = sum(c["level"] == "error" for c in result["checks"])
    warns = sum(c["level"] == "warn" for c in result["checks"])
    print(f"{result['site']} ({result['mode']}): {len(result['tasks'])} tasks, "
          f"{result['start']} to {result['finish']}, {result['working_days']} "
          f"working days; {errors} errors, {warns} warnings -> {out}/{stem}.json")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
