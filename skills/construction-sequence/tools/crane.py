"""Crane logistics checks: everything the crane and its delivery trucks do on
site is checked against what is standing on that day, before any view is made.

Geometry is in model millimetres, plan view (x, y). The crane's body is a
rectangle along x (the lane direction) at its set-up; its outrigger pads are
the four corners of the spread; a delivery truck parks on the lane beside it.
The crane drives in along `route_in`, along the lane between set-ups and out
the way it came. Fence lines (`barriers`) may only be crossed inside a gate
(`gates`). Boxes and segments, so a finding is a place to look, but each one
is a real conflict in the plan as drawn and is reported as an error.

    logistics:
      crane:
        carrier_m: [15.5, 2.75]       # length, width
        outriggers_m: [8.03, 7.60]    # spread along, across the carrier
        route_in: [[x, y], ...]       # from the road to the lane
        lane_y: -17000
        truck_offset_m: 16
        max_idle_days: 5
      barriers: [rules]               # fence linework the crane may not cross
      gates: [rules]                  # openings in it

A lifting task carries `crane: {setup: CS1}` and finds its set-up from the
outrigger linework in its `temp` rules, or from `crane: {at: [x, y]}`.
Mobilise and demobilise tasks carry `crane: {role: mobilise|demobilise}`.
"""

from __future__ import annotations

import re

TRUCK = (13.5, 2.5)                # length, width of a semi with its load, m
PAD = 1000.0                       # outrigger pad, mm square
CLEAR_LOW = 150.0                  # a pad may not land on anything this high
CLEAR_BODY = (300.0, 2500.0)       # a body hits what rises above 300 mm, below 2.5 m


def _rect(cx, cy, along, across):
    return [cx - along / 2, cy - across / 2, cx + along / 2, cy + across / 2]


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _area(r):
    return max(r[2] - r[0], 0) * max(r[3] - r[1], 0)


def _clip(p, q, r):
    """Liang-Barsky: the part of segment p-q inside rectangle r, as (t0, t1),
    or None if it misses."""
    t0, t1 = 0.0, 1.0
    dx, dy = q[0] - p[0], q[1] - p[1]
    for pk, qk in ((-dx, p[0] - r[0]), (dx, r[2] - p[0]),
                   (-dy, p[1] - r[1]), (dy, r[3] - p[1])):
        if pk == 0:
            if qk < 0:
                return None
        else:
            t = qk / pk
            if pk < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return None
    return t0, t1


def _swept(points, width):
    """A rectangle per leg of a path, the vehicle's width wide."""
    h = width / 2
    out = []
    for a, b in zip(points, points[1:]):
        out.append([min(a[0], b[0]) - h, min(a[1], b[1]) - h,
                    max(a[0], b[0]) + h, max(a[1], b[1]) + h])
    return out


def lane_path(a, b, lane_y):
    if lane_y is None:
        return [a, b]
    return [a, (a[0], lane_y), (b[0], lane_y), b]


class Site:
    """What stands, and which fences are up, on a given working day."""

    def __init__(self, solids, part_state, overlays, overlay_state, by_id,
                 barrier_rules, gate_rules, matches):
        self.solids, self.state, self.by_id = solids, part_state, by_id
        self.barriers = []                     # (segments, overlay state)
        self.gates = []
        for o in overlays:
            st = overlay_state.get(o["name"], {})
            if barrier_rules and matches(o, barrier_rules):
                segs = [((ln[i][0], ln[i][1]), (ln[i + 1][0], ln[i + 1][1]))
                        for ln in o["lines"] for i in range(len(ln) - 1)]
                self.barriers.append((o["label"], segs, st))
            if gate_rules and matches(o, gate_rules) and o.get("bbox"):
                b = o["bbox"]
                self.gates.append([b[0] - 1000, b[1] - 1000, b[3] + 1000, b[4] + 1000])

    def _done(self, task_id, day):
        t = self.by_id.get(task_id)
        return t is not None and t.ef <= day

    def standing(self, day, skip=()):
        for p in self.solids:
            if p["name"] in skip:
                continue
            rec = self.state[p["name"]]
            up = rec.get("build") == "existing" or self._done(rec.get("build"), day)
            if up and not self._done(rec.get("remove"), day):
                yield p

    def hits(self, rect, day, low, high, skip=()):
        """Solids standing on `day` inside `rect` whose height range meets
        [low, high], ignoring anything that encloses the rectangle (a fence or
        boundary drawn as one solid round the site)."""
        out = []
        for p in self.standing(day, skip):
            b = p["bbox"]
            fp = [b[0], b[1], b[3], b[4]]
            if _area(fp) > 10 * max(_area(rect), 1) and fp[0] <= rect[0] and fp[2] >= rect[2]:
                continue
            if _overlap(fp, rect) and b[5] > low and b[2] < high:
                out.append(p["label"])
        return sorted(set(out))

    def fences(self, day):
        for label, segs, st in self.barriers:
            # Up unless a task builds it (then from its finish) or it is only
            # temporary works; linework no task touches is existing.
            built = st.get("build")
            up = (st.get("always") or (not built and not st.get("temp"))
                  or self._done(built, day))
            if up:
                yield label, segs

    def crossings(self, rect, day):
        """Fence lines through `rect`, unless the crossing is inside a gate."""
        out = []
        for label, segs in self.fences(day):
            for p, q in segs:
                cut = _clip(p, q, rect)
                if cut is None:
                    continue
                t = (cut[0] + cut[1]) / 2
                mid = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
                if any(g[0] <= mid[0] <= g[2] and g[1] <= mid[1] <= g[3]
                       for g in self.gates):
                    continue
                out.append(label)
                break
        return sorted(set(out))


def check(plan, tasks, by_id, part_state, overlays, overlay_state, solids, cal,
          matches, compile_rules):
    """Returns (checks, setups): findings, and {task id: set-up} for the viewer."""
    logistics = plan.get("logistics") or {}
    cfg = logistics.get("crane") or {}
    craned = sorted((t for t in tasks if t.crane), key=lambda t: t.es)
    checks, setups = [], {}
    if not craned:
        return checks, setups

    def err(kind, text):
        checks.append({"level": "error", "check": kind, "text": text})

    L, W = (v * 1000 for v in cfg.get("carrier_m", [15.5, 2.75]))
    SX, SY = (v * 1000 for v in cfg.get("outriggers_m", [8.0, 7.6]))
    lane = cfg.get("lane_y")
    route = [tuple(p) for p in cfg.get("route_in") or []]
    off = cfg.get("truck_offset_m", 16) * 1000
    max_idle = int(cfg.get("max_idle_days", 5))
    site = Site(solids, part_state, overlays, overlay_state, by_id,
                compile_rules(logistics.get("barriers")),
                compile_rules(logistics.get("gates")), matches)
    by_name = {o["name"]: o for o in overlays}

    # Set-ups and loads of each lifting task.
    lifts = [t for t in craned if not t.crane.get("role")]
    for t in lifts:
        at = t.crane.get("at")
        if not at:
            rigs = [by_name[n] for n, rec in overlay_state.items()
                    if t.id in rec.get("temp", []) and n in by_name
                    and by_name[n].get("bbox")
                    and re.search(r"outrigger", by_name[n]["label"], re.I)]
            if rigs:
                b = rigs[0]["bbox"]
                at = ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2)
        if not at:
            err("crane-plan", f"{t.id} lifts with the crane but has no set-up: draw its "
                              f"outriggers in the model or give crane: {{at: [x, y]}}")
            continue
        loads = [n for n, rec in part_state.items()
                 if rec.get("build") == t.id or rec.get("remove") == t.id]
        if not loads:
            err("crane-plan", f"{t.id} is a crane lift that builds or removes nothing")
        setups[t.id] = {"at": [round(at[0], 1), round(at[1], 1)],
                        "outriggers": _rect(at[0], at[1], SX, SY), "loads": loads}

    named = {p["name"]: p for p in solids}
    for t in lifts:
        s = setups.get(t.id)
        if not s:
            continue
        x, y = s["at"]
        tag = f"{t.id} {t.crane.get('setup', '')}".strip()
        skip = set(s["loads"])
        body = _rect(x, y, L, W)
        hit = site.hits(body, t.es, *CLEAR_BODY, skip=skip)
        if hit:
            err("crane-carrier", f"{tag}: the crane's body ({L / 1000:g} x {W / 1000:g} m) "
                                 f"stands over {', '.join(hit)}")
        pads = [_rect(x + sx * SX / 2, y + sy * SY / 2, PAD, PAD)
                for sx in (-1, 1) for sy in (-1, 1)]
        under = sorted({h for pad in pads for h in site.hits(pad, t.es, CLEAR_LOW, 1e9, skip)})
        if under:
            err("crane-setup", f"{tag}: outrigger pads land on {', '.join(under)}")
        fence = site.crossings(s["outriggers"], t.es)
        if fence:
            err("crane-setup", f"{tag}: the {SX / 1000:g} x {SY / 1000:g} m outrigger spread "
                               f"crosses {', '.join(fence)}")
        if lane is not None:
            sides = {1 if (named[n]["bbox"][0] + named[n]["bbox"][3]) / 2 >= x else -1
                     for n in s["loads"] if n in named}
            for side in sorted(sides):
                truck = _rect(x + side * off, lane, TRUCK[0] * 1000, TRUCK[1] * 1000)
                blocked = site.hits(truck, t.es, *CLEAR_BODY, skip=skip) + \
                    site.crossings(truck, t.es)
                if blocked:
                    err("truck-park", f"{tag}: the delivery truck's spot on the lane, "
                                      f"{off / 1000:g} m {'east' if side > 0 else 'west'} "
                                      f"of the crane, is blocked by {', '.join(blocked)}")

    # Visits, and the drives in, along and out.
    visits = []
    for t in craned:
        if visits and t.es - visits[-1][-1].ef <= max_idle:
            visits[-1].append(t)
        else:
            visits.append([t])
    for v in visits:
        vl = [t for t in v if t.id in setups]
        if not vl:
            continue
        mob = next((t for t in v if t.crane.get("role") == "mobilise"), None)
        demob = next((t for t in v if t.crane.get("role") == "demobilise"), None)
        legs = []
        first = tuple(setups[vl[0].id]["at"])
        arrive = list(route) + lane_path(route[-1], first, lane)[1:] if route else []
        legs.append((f"driving in for {vl[0].id}", arrive, (mob or vl[0]).es))
        for a, b in zip(vl, vl[1:]):
            pa, pb = tuple(setups[a.id]["at"]), tuple(setups[b.id]["at"])
            if pa != pb:
                legs.append((f"moving from {a.id} to {b.id}", lane_path(pa, pb, lane), b.es))
        last = tuple(setups[vl[-1].id]["at"])
        out = lane_path(last, route[-1], lane) + list(reversed(route))[1:] if route else []
        legs.append((f"leaving after {vl[-1].id}", out, demob.es if demob else vl[-1].ef))
        for what, path, day in legs:
            if len(path) < 2:
                continue
            skip = {n for t in vl for n in setups[t.id]["loads"]}
            hit, fence = set(), set()
            for box in _swept(path, W):
                hit.update(site.hits(box, day, *CLEAR_BODY, skip=skip))
            for p, q in zip(path, path[1:]):
                box = [min(p[0], q[0]) - W / 2, min(p[1], q[1]) - W / 2,
                       max(p[0], q[0]) + W / 2, max(p[1], q[1]) + W / 2]
                fence.update(site.crossings(box, day))
            if hit or fence:
                err("crane-route", f"the crane {what} ({cal.date(day)}) passes through "
                                   f"{', '.join(sorted(hit | fence))}")

    # A crane on site with nothing to lift is on hire for nothing.
    for prev, nxt in zip(craned, craned[1:]):
        gap = nxt.es - prev.ef
        if (gap > max_idle and not prev.crane.get("role")
                and nxt.crane.get("role") != "mobilise"):
            err("crane-idle", f"the crane stands {gap} working days between {prev.id} "
                              f"and {nxt.id} ({cal.date(nxt.es)}); demobilise after "
                              f"{prev.id} and mobilise again before {nxt.id}")
    for i, t in enumerate(craned):
        if t.crane.get("role") != "mobilise":
            continue
        nxt = next((u for u in craned[i + 1:] if not u.crane.get("role")), None)
        if nxt and nxt.es - t.ef > max_idle:
            err("crane-idle", f"{t.id} mobilises the crane {nxt.es - t.ef} working days "
                              f"before its first lift ({nxt.id}, {cal.date(nxt.es)}); "
                              f"mobilise it later or make the lifts before it a "
                              f"separate visit")
    return checks, setups
