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
      gates: [rules]                  # permanent openings in it (linework or solids)
      barrier_solids: [rules]         # the fence as a solid; judged by its lines
      no_go:                          # overhead lines, pole exclusion zones
        - {name: ..., rules: [rules], clearance_m: null,
           isolated: {from: TASK, to: TASK, permit: TASK}}
          # isolated: the line is dead from the start of `from` to the end of
          # `to`; `permit` (the isolation agreed with the operator) must finish
          # before `from` starts. Lifts inside the window are not judged
          # against the zone, but each is listed as relying on the isolation.
          # no part of the crane's footprint inside a closed zone; nearer to
          # the linework than clearance_m is an error, and with no clearance
          # given the nearest approach is reported for someone to confirm
      openings:                       # fence taken down for a while
        - {name: ..., box: [x0, y0, x1, y1], open: TASK, close: TASK}
          # down from the start of `open` to the end of `close`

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


def _seg_rect_distance(p, q, r):
    """Shortest plan distance from segment p-q to rectangle r (0 if it enters)."""
    if _clip(p, q, r) is not None:
        return 0.0

    def pt_rect(x, y):
        dx = max(r[0] - x, 0, x - r[2])
        dy = max(r[1] - y, 0, y - r[3])
        return (dx * dx + dy * dy) ** 0.5

    def pt_seg(x, y):
        vx, vy = q[0] - p[0], q[1] - p[1]
        L2 = vx * vx + vy * vy
        t = 0 if not L2 else max(0, min(1, ((x - p[0]) * vx + (y - p[1]) * vy) / L2))
        cx, cy = p[0] + t * vx, p[1] + t * vy
        return ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5

    corners = [(r[0], r[1]), (r[0], r[3]), (r[2], r[1]), (r[2], r[3])]
    return min([pt_rect(*p), pt_rect(*q)] + [pt_seg(*c) for c in corners])


def _inside(pt, ring):
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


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
                 barrier_rules, gate_rules, matches, openings=(), fence_solids=()):
        self.state, self.by_id = part_state, by_id
        # a gate drawn as a solid (a sliding gate's leaf) is open when used:
        # an opening in the fence, not something standing in the way
        gate_solids = [p for p in solids if gate_rules and matches(p, gate_rules)]
        skip = set(fence_solids) | {p["name"] for p in gate_solids}
        self.solids = [p for p in solids if p["name"] not in skip]
        self.openings = []                     # (box, from day, to day)
        for o in openings:
            a, b = by_id.get(o.get("open")), by_id.get(o.get("close"))
            if a is not None:
                self.openings.append((o["box"], a.es, b.ef if b is not None else 10 ** 9))
        self.barriers = []                     # (segments, overlay state)
        self.gates = [[p["bbox"][0] - 1000, p["bbox"][1] - 1000, p["bbox"][3] + 1000,
                       p["bbox"][4] + 1000] for p in gate_solids]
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
                if any(f <= day < t and g[0] <= mid[0] <= g[2] and g[1] <= mid[1] <= g[3]
                       for g, f, t in self.openings):
                    continue                   # that section is down today
                out.append(label)
                break
        return sorted(set(out))


def check(plan, tasks, by_id, part_state, overlays, overlay_state, solids, cal,
          matches, compile_rules):
    """Returns (checks, setups, notes): findings, {task id: set-up} and the
    fence openings and line isolations, for the viewer."""
    logistics = plan.get("logistics") or {}
    cfg = logistics.get("crane") or {}
    craned = sorted((t for t in tasks if t.crane), key=lambda t: t.es)
    checks, setups = [], {}
    notes = {"openings": [], "isolations": [], "fence_solids": []}
    if not craned:
        return checks, setups, notes

    def err(kind, text):
        checks.append({"level": "error", "check": kind, "text": text})

    L, W = (v * 1000 for v in cfg.get("carrier_m", [15.5, 2.75]))
    SX, SY = (v * 1000 for v in cfg.get("outriggers_m", [8.0, 7.6]))
    lane = cfg.get("lane_y")
    route = [tuple(p) for p in cfg.get("route_in") or []]
    off = cfg.get("truck_offset_m", 16) * 1000
    max_idle = int(cfg.get("max_idle_days", 5))
    openings = logistics.get("openings") or []
    for o in openings:
        for key in ("open", "close"):
            if o.get(key) and o[key] not in by_id:
                err("crane-plan", f"fence opening {o.get('name', '')}: {key} task "
                                  f"{o[key]} is not in the plan (or not in this mode)")
        if not o.get("open"):
            err("crane-plan", f"fence opening {o.get('name', '')} has no task that "
                              f"takes the fence down (open:)")
    notes["openings"] = [{"name": o.get("name", ""), "box": o["box"],
                          "open": o.get("open"), "close": o.get("close")}
                         for o in openings if o.get("box")]
    fence_rules = compile_rules(logistics.get("barrier_solids"))
    notes["fence_solids"] = [p["name"] for p in solids
                             if fence_rules and matches(p, fence_rules)]
    site = Site(solids, part_state, overlays, overlay_state, by_id,
                compile_rules(logistics.get("barriers")),
                compile_rules(logistics.get("gates")), matches, openings,
                [p["name"] for p in solids if fence_rules and matches(p, fence_rules)])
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
        # The outrigger beams run about 1.2 m up between the body and the
        # pads: nothing taller may stand inside the spread.
        tall = [h for h in site.hits(s["outriggers"], t.es, 1200.0, 1200.0, skip)
                if h not in hit]
        if tall:
            err("crane-setup", f"{tag}: {', '.join(tall)} stands inside the outrigger "
                               f"spread, in the way of the beams")
        fence = site.crossings(s["outriggers"], t.es)
        if fence:
            err("crane-setup", f"{tag}: the {SX / 1000:g} x {SY / 1000:g} m outrigger spread "
                               f"crosses {', '.join(fence)}")
        s["body"] = body
        s["trucks"] = []
        if lane is not None:
            sides = {1 if (named[n]["bbox"][0] + named[n]["bbox"][3]) / 2 >= x else -1
                     for n in s["loads"] if n in named}
            for side in sorted(sides):
                truck = _rect(x + side * off, lane, TRUCK[0] * 1000, TRUCK[1] * 1000)
                s["trucks"].append([round(v) for v in truck])
                blocked = site.hits(truck, t.es, *CLEAR_BODY, skip=skip) + \
                    site.crossings(truck, t.es)
                if blocked:
                    err("truck-park", f"{tag}: the delivery truck's spot on the lane, "
                                      f"{off / 1000:g} m {'east' if side > 0 else 'west'} "
                                      f"of the crane, is blocked by {', '.join(blocked)}")

    # Overhead lines and exclusion zones: the crane's footprint at each
    # set-up (body and outrigger spread) against the no-go linework.
    for zone in logistics.get("no_go") or []:
        rules = compile_rules(zone.get("rules"))
        lines = [o for o in overlays if rules and matches(o, rules)]
        clearance = zone.get("clearance_m")
        name = zone.get("name", "no-go zone")
        window = None
        iso = zone.get("isolated")
        if iso:
            a, b, permit = (by_id.get(iso.get(k)) for k in ("from", "to", "permit"))
            missing = [iso.get(k) for k, v in (("from", a), ("to", b)) if v is None]
            if missing:
                err("crane-nogo", f"{name}: isolation task {', '.join(map(str, missing))} "
                                  f"is not in the plan (or not in this mode)")
            else:
                window = (a.es, b.ef)
                notes["isolations"].append({
                    "name": name, "from": iso.get("from"), "to": iso.get("to"),
                    "overlays": [o["name"] for o in lines]})
                if permit is None:
                    err("crane-nogo", f"{name}: the isolation has no permit task "
                                      f"(isolated: {{permit: ...}}) agreed before it")
                elif permit.ef > a.es:
                    err("crane-nogo", f"{name}: the isolation permit {permit.id} "
                                      f"finishes {cal.date(max(permit.ef - 1, 0))}, after "
                                      f"the isolation starts with {a.id} ({cal.date(a.es)})")
        for t in lifts:
            s = setups.get(t.id)
            if not s:
                continue
            if window and window[0] <= t.es and t.ef <= window[1]:
                checks.append({"level": "warn", "check": "crane-nogo",
                               "text": f"{t.id} {t.crane.get('setup', '')}: lifts under the "
                                       f"isolation of {name}; it may not go ahead "
                                       f"without it"})
                continue
            x, y = s["at"]
            foot = [min(x - L / 2, x - SX / 2 - PAD / 2), y - SY / 2 - PAD / 2,
                    max(x + L / 2, x + SX / 2 + PAD / 2), y + SY / 2 + PAD / 2]
            tag = f"{t.id} {t.crane.get('setup', '')}".strip()
            near, entered = None, []
            for o in lines:
                for ln in o["lines"]:
                    pts = [(p[0], p[1]) for p in ln]
                    closed = len(pts) > 3 and abs(pts[0][0] - pts[-1][0]) < 1 \
                        and abs(pts[0][1] - pts[-1][1]) < 1
                    if closed and (_inside((x, y), pts) or any(
                            foot[0] <= px <= foot[2] and foot[1] <= py <= foot[3]
                            for px, py in pts)):
                        entered.append(o["label"])
                    for a, b in zip(pts, pts[1:]):
                        dd = _seg_rect_distance(a, b, foot)
                        if near is None or dd < near[0]:
                            near = (dd, o["label"])
            if entered:
                err("crane-nogo", f"{tag}: the crane's footprint enters {name} "
                                  f"({', '.join(sorted(set(entered)))})")
            elif near is not None and clearance is not None and near[0] < clearance * 1000:
                err("crane-nogo", f"{tag}: the crane's footprint comes within "
                                  f"{near[0] / 1000:.1f} m of {near[1]} ({name}), inside "
                                  f"the {clearance:g} m clearance")
            elif near is not None and clearance is None and near[0] < 10000:
                checks.append({"level": "warn", "check": "crane-nogo",
                               "text": f"{tag}: the crane's footprint comes within "
                                       f"{near[0] / 1000:.1f} m of {near[1]} ({name}); "
                                       f"no clearance is set, confirm the approach "
                                       f"distance with the network operator"})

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
        # Without a demobilise task it leaves at the end of its last lift, as
        # the viewer shows it.
        legs.append((f"leaving after {vl[-1].id}", out,
                     demob.es if demob else max(vl[-1].ef - 1, vl[-1].es)))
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
    return checks, setups, notes
