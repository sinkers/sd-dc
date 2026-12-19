"""Indoor deliveries: a truck parks, a forklift takes each load through a
loading door to its place inside, and every move is checked against what
stands on the day, including what the same task has already put in place.

    logistics:
      forklift: {size_m: [2.9, 1.2], lift_m: 0.15}
      doors:
        LG-1:
          door: [rules]                # the door's solid; its box is the opening
          truck_at: [x, y]             # where the delivery truck stands, its middle
          truck_facing: south          # the way its cab points (default east)
          truck_in: [[x, y], ...]      # its route in, ending at truck_at; a last
                                       # leg against truck_facing is a reverse
          outside: [[x, y], ...]       # forklift path from the truck to the door
          inside: [x, y]               # first point inside the door
          note: text                   # shown in the viewer while it is used
          off_hardstand: reason        # where the forklift may leave the
                                       # hardstand: a warning with the reason
      hardstand: [rules]               # surfaces the forklift must stay on outside:
                                       # footprint outlines (build.sh --footprint)
                                       # or solids' plan boxes

    a task:
      delivery: {door: LG-1, unit: item, order: far_first}
      delivery: {door: LG-1, unit: pallet, groups: ["^_45_", "^_43_", ...]}

`unit: item` carries each load (parts whose footprints overlap are one load)
from the truck, through the door, and inside to its place: first across to
the load's line, then along it; or, with `aisles: [{y: mm, via: [[x, y]]}]`,
along the aisle nearest the load (by way of `via`), then square into its
slot, the way a rack is rolled in from its cold aisle. A load travels narrow
side first and turns for the last move; the forklift's lift applies until it
is set down for that move. `order: far_first` (default) places
the loads furthest from the door first, so the way in stays clear; `listed`
keeps the order of the task's `builds` rules. An aisle's `handoff_x` is
where the forklift sets the load down and skates take it on at its own
width, low: for a door in a wall inside the hall narrower than the forklift. `unit: pallet` brings one crate
per group (a regex matched against the parts' tree path, in the order given)
to the place nearest the group's middle that the path reaches, and the group
is then put up piece by piece: for service runs whose parts are broken down
for delivery.
"""

from __future__ import annotations

import re

from crane import Site, _rect

PALLET = (1.2, 1.0, 1.0)          # crate: length, width, height, m
TRUCK = (13500, 2500, 4000)       # length, width, height, mm
FACING = {"east": (1, 0), "west": (-1, 0), "north": (0, 1), "south": (0, -1)}


def _in_poly(x, y, poly):
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _on_edge(x, y, poly, tol=5):
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy or 1
        u = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / L2))
        if (x - x1 - u * dx) ** 2 + (y - y1 - u * dy) ** 2 <= tol * tol:
            return True
    return False


def _off_surface(path, polys, half):
    """The first point where the forklift, `half` either side of its line,
    leaves every surface."""
    for a, b in zip(path, path[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = (dx * dx + dy * dy) ** 0.5
        if not L:
            continue
        nx, ny = -dy / L, dx / L
        steps = max(1, int(L // 200))
        for i in range(steps + 1):
            cx, cy = a[0] + dx * i / steps, a[1] + dy * i / steps
            for side in (-half, 0, half):
                x, y = cx + nx * side, cy + ny * side
                if not any(_in_poly(x, y, p) or _on_edge(x, y, p) for p in polys):
                    return round(x), round(y)
    return None


def _box(names, named):
    bs = [named[n]["bbox"] for n in names if n in named]
    return [min(b[0] for b in bs), min(b[1] for b in bs), min(b[2] for b in bs),
            max(b[3] for b in bs), max(b[4] for b in bs), max(b[5] for b in bs)]


def _clusters(names, named):
    groups = []
    for n in names:
        b = named[n]["bbox"]
        g = next((g for g in groups if any(
            named[o]["bbox"][0] < b[3] and b[0] < named[o]["bbox"][3]
            and named[o]["bbox"][1] < b[4] and b[1] < named[o]["bbox"][4] for o in g)), None)
        if g:
            g.append(n)
        else:
            groups.append([n])
    return groups


def _legs(path, half_x, half_y):
    """The load's footprint swept along each leg (axis-aligned legs)."""
    out = []
    for a, b in zip(path, path[1:]):
        out.append([min(a[0], b[0]) - half_x, min(a[1], b[1]) - half_y,
                    max(a[0], b[0]) + half_x, max(a[1], b[1]) + half_y])
    return out


def check(plan, tasks, by_id, part_state, overlays, overlay_state, solids, cal,
          matches, compile_rules, crane_setups=None):
    """Returns (checks, deliveries): findings, and {task id: delivery} for the viewer."""
    logistics = plan.get("logistics") or {}
    doors = logistics.get("doors") or {}
    fork = logistics.get("forklift") or {}
    FL, FW = (v * 1000 for v in fork.get("size_m", [2.9, 1.2]))
    lift = fork.get("lift_m", 0.15) * 1000
    checks, out = [], {}
    named = {p["name"]: p for p in solids}
    site = Site(solids, part_state, overlays, overlay_state, by_id,
                compile_rules(logistics.get("barriers")),
                compile_rules(logistics.get("gates")), matches,
                logistics.get("openings") or [],
                [p["name"] for p in solids
                 if logistics.get("barrier_solids")
                 and matches(p, compile_rules(logistics.get("barrier_solids")))])

    surfaces = None
    if logistics.get("hardstand"):
        rules = compile_rules(logistics["hardstand"])
        surfaces = []
        for o in overlays:
            if o.get("footprint") and matches(o, rules):
                st = overlay_state.get(o["name"], {}).get("build")
                built = None if st in (None, "existing") else \
                    (by_id[st].ef if st in by_id else 10 ** 9)
                surfaces.append(([[(q[0], q[1]) for q in ln[:-1]] for ln in o["lines"]], built))
        for p in solids:
            if matches(p, rules) and not any(o.get("solid") == p["name"] for o in overlays):
                b = p["bbox"]
                st = part_state.get(p["name"], {}).get("build")
                built = None if st in (None, "existing") else \
                    (by_id[st].ef if st in by_id else 10 ** 9)
                surfaces.append(([[(b[0], b[1]), (b[3], b[1]), (b[3], b[4]), (b[0], b[4])]], built))

    def err(kind, text):
        checks.append({"level": "error", "check": kind, "text": text})

    for t in tasks:
        spec = t.delivery
        if not spec:
            continue
        door_id = spec.get("door")
        d = doors.get(door_id)
        if not d:
            err("delivery-plan", f"{t.id} delivers through door {door_id!r}, which "
                                 f"logistics.doors does not define")
            continue
        door_parts = [p for p in solids if matches(p, compile_rules(d.get("door")))]
        if not door_parts:
            err("delivery-plan", f"{t.id}: no solid in the model matches door {door_id}")
            continue
        db = _box([p["name"] for p in door_parts], named)
        along_x = (db[3] - db[0]) >= (db[4] - db[1])
        width = (db[3] - db[0]) if along_x else (db[4] - db[1])
        height = db[5] - db[2]
        door_names = {p["name"] for p in door_parts}
        up = [n for n in door_names if part_state[n].get("build") == "existing"
              or (part_state[n].get("build") in by_id
                  and by_id[part_state[n]["build"]].ef <= t.es)]
        if not up:
            err("delivery-plan", f"{t.id} delivers through {door_id} on {cal.date(t.es)}, "
                                 f"before the door is built")
        # the opening, a little either side of the wall, where the wall itself
        # is not an obstruction
        gap = [db[0] - 300, db[1] - 600, db[3] + 300, db[4] + 600] if along_x \
            else [db[0] - 600, db[1] - 300, db[3] + 600, db[4] + 300]

        names = [n for n, rec in part_state.items() if rec.get("build") == t.id]
        if spec.get("unit", "item") == "pallet":
            loads = []
            for g in spec.get("groups") or []:
                rx = re.compile(g)
                mine = [n for n in names if any(rx.search(e) for e in named[n]["path"])]
                if mine:
                    loads.append({"names": mine, "group": g, "unit": "pallet"})
            rest = [n for n in names if not any(n in ld["names"] for ld in loads)]
            if rest:
                loads.append({"names": rest, "group": "other", "unit": "pallet"})
        else:
            loads = [{"names": c, "unit": "item"} for c in _clusters(names, named)]
        inside = tuple(d.get("inside") or ((db[0] + db[3]) / 2, db[4] + 1000))
        if spec.get("unit", "item") == "item" and spec.get("order", "far_first") == "listed":
            rank = {}
            for n in names:
                rank[n] = next((i for i, r in enumerate(t.builds) if matches(named[n], [r])), 99)
            loads.sort(key=lambda ld: min(rank[n] for n in ld["names"]))
        if spec.get("unit", "item") == "item" and spec.get("order", "far_first") == "far_first":
            def far(ld):
                b = _box(ld["names"], named)
                return -(abs((b[0] + b[3]) / 2 - inside[0]) + abs((b[1] + b[4]) / 2 - inside[1]))
            loads.sort(key=far)

        truck = d.get("truck_at")
        facing = d.get("truck_facing", "east")
        if facing not in FACING:
            err("delivery-plan", f"door {door_id}: truck_facing is east, west, north or south")
            facing = "east"
        truck_in = [tuple(p) for p in d.get("truck_in") or []]
        if truck:
            tl, tw, th = TRUCK
            lengthwise_x = FACING[facing][1] == 0
            tr = _rect(truck[0], truck[1], tl, tw) if lengthwise_x \
                else _rect(truck[0], truck[1], tw, tl)
            blocked = site.hits(tr, t.es, 300, th, set(names)) + site.crossings(tr, t.es)
            if blocked:
                err("delivery-truck", f"{t.id}: the delivery truck's spot for {door_id} is "
                                      f"blocked by {', '.join(blocked)}")
            if truck_in and tuple(truck_in[-1]) != tuple(truck):
                err("delivery-plan", f"door {door_id}: truck_in must end at truck_at")
            met = set()
            for p0, p1 in zip(truck_in, truck_in[1:]):
                leg = [min(p0[0], p1[0]) - tw / 2, min(p0[1], p1[1]) - tw / 2,
                       max(p0[0], p1[0]) + tw / 2, max(p0[1], p1[1]) + tw / 2]
                met.update(site.hits(leg, t.es, 300, th, set(names)))
                met.update(site.crossings(leg, t.es))
            if met:
                err("delivery-truck", f"{t.id}: the truck's way in to {door_id} meets "
                                      f"{', '.join(sorted(met))}")
        outside = [tuple(p) for p in d.get("outside") or []]
        # a crane lifting on the same days: its spread and its module trucks
        # are no-go for the delivery truck and the forklift
        for c in tasks:
            cs = (crane_setups or {}).get(c.id)
            if not cs or c.ef <= t.es or c.es >= t.ef:
                continue
            zones = [("its outrigger spread", cs["outriggers"])] + \
                [("its module truck", r) for r in cs.get("trucks", [])]
            tag = f"{c.id} {(c.crane or {}).get('setup', '')}".strip()
            mine = []
            if truck:
                mine.append(("the delivery truck", tr))
                mine += [("the delivery truck's way in", [min(p0[0], p1[0]) - TRUCK[1] / 2,
                          min(p0[1], p1[1]) - TRUCK[1] / 2, max(p0[0], p1[0]) + TRUCK[1] / 2,
                          max(p0[1], p1[1]) + TRUCK[1] / 2])
                         for p0, p1 in zip(truck_in, truck_in[1:])]
            mine += [("the forklift", [min(p0[0], p1[0]) - FW / 2, min(p0[1], p1[1]) - FW / 2,
                                       max(p0[0], p1[0]) + FW / 2, max(p0[1], p1[1]) + FW / 2])
                     for p0, p1 in zip(outside, outside[1:])]
            met = sorted({(who, what) for who, r in mine for what, z in zones
                          if r[0] < z[2] and z[0] < r[2] and r[1] < z[3] and z[1] < r[3]})
            if met:
                err("delivery-crane", f"{t.id} runs on {cal.date(max(t.es, c.es))} while the "
                                      f"crane lifts at {tag}: "
                                      + "; ".join(f"{who} meets {what}" for who, what in met))
        # the forklift stays on the hardstand, built by the day, outside
        if surfaces is not None and outside:
            polys, late = [], set()
            for o, built in surfaces:
                if built is None or built <= t.es:
                    polys.extend(o)
                else:
                    late.add(built)
            off = _off_surface(outside, polys, FW / 2)
            if off:
                why = (f"; hardstand not built until {cal.date(min(late))}" if late else "")
                text = (f"{t.id}: from the truck to {door_id} the forklift leaves the "
                        f"hardstand at {off}{why}")
                if d.get("off_hardstand") and not late:
                    checks.append({"level": "warn", "check": "delivery-surface",
                                   "text": f"{text}: {d['off_hardstand']}"})
                else:
                    err("delivery-surface", text)
        aisles = spec.get("aisles") or []
        placed = set()                      # this task's loads already in place
        result = []
        for ld in loads:
            b = _box(ld["names"], named)
            if ld["unit"] == "pallet":
                hx, hy, top = PALLET[0] * 500, PALLET[1] * 500, PALLET[2] * 1000
                big = max((named[n] for n in ld["names"]),
                          key=lambda p: min(p["bbox"][3] - p["bbox"][0], p["bbox"][4] - p["bbox"][1]))
                bb = big["bbox"]
                fit_w = min(bb[3] - bb[0], bb[4] - bb[1])
                fit_h = bb[5] - bb[2]
                what = f"the largest {ld['group']} part, {big['label']}"
            else:
                hx, hy, top = (b[3] - b[0]) / 2 - 10, (b[4] - b[1]) / 2 - 10, b[5] - b[2]
                fit_w = min(b[3] - b[0], b[4] - b[1])
                fit_h = b[5] - b[2]
                what = named[ld["names"][0]]["label"]
            centre = ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2)
            if fit_w > width - 100 or fit_h + lift > height:
                err("delivery-door", f"{t.id}: {what} ({fit_w / 1000:.2f} m wide, "
                                     f"{fit_h / 1000:.2f} m high) does not fit through "
                                     f"{door_id} ({width / 1000:.2f} x {height / 1000:.2f} m)")
            inner = [inside]
            handoff = None
            if aisles:
                a = min(aisles, key=lambda a: abs(a["y"] - centre[1]))
                inner += [tuple(v) for v in a.get("via") or []]
                cur = inner[-1]
                hx_at = a.get("handoff_x")
                if hx_at is not None and ld["unit"] != "pallet":
                    inner += [(cur[0], a["y"]), (hx_at, a["y"])]
                    handoff = len(outside) + len(inner) - 1
                    inner += [(centre[0], a["y"]), centre]
                elif ld["unit"] == "pallet":
                    # the crate is set down in the aisle in front of its group
                    inner += [(cur[0], a["y"]), (centre[0], a["y"])]
                else:
                    inner += [(cur[0], a["y"]), (centre[0], a["y"]), centre]
            elif ld["unit"] == "pallet":
                inner += [(inside[0], centre[1] - (hy + (b[4] - b[1]) / 2 + 300)
                           if inside[1] < centre[1] else centre[1]),
                          (centre[0], centre[1] - (hy + (b[4] - b[1]) / 2 + 300))]
            else:
                inner += [(inside[0], centre[1]), centre]
            path = outside + inner
            skip = set(ld["names"]) | door_names
            hit, clash = set(), set()
            n_out = len(outside)
            legs = list(zip(path, path[1:]))
            narrow = max(min(hx, hy), FW / 2)
            for i, (pa, pb) in enumerate(legs):
                last = i == len(legs) - 1 and ld["unit"] != "pallet"
                skated = handoff is not None and i >= handoff
                ax, ay = (hx, hy) if last else \
                    ((min(hx, hy),) * 2 if skated else (narrow, narrow))
                leg = [min(pa[0], pb[0]) - ax, min(pa[1], pb[1]) - ay,
                       max(pa[0], pb[0]) + ax, max(pa[1], pb[1]) + ay]
                high = top + (0 if last else 50 if skated else lift)
                found = site.hits(leg, t.es, 300, high, skip)
                if last:
                    # a solid the model already puts where the load stands is
                    # a clash in the model, not a problem with the route
                    own = [b[0] + 10, b[1] + 10, b[3] - 10, b[4] - 10]
                    there = {h for h in found if _label_overlaps(named, h, own, b)}
                    clash.update(there)
                    found = [h for h in found if h not in there]
                # crossing the wall is fine where the load stays inside the
                # opening sideways; anywhere else the wall is in the way
                within = (leg[0] >= db[0] - 50 and leg[2] <= db[3] + 50) if along_x \
                    else (leg[1] >= db[1] - 50 and leg[3] <= db[4] + 50)
                if within:
                    found = [h for h in found if not _rect_in(named, h, gap)]
                hit.update(found)
                if i < n_out:
                    hit.update(site.crossings(leg, t.es))
                if i >= n_out - 1:
                    hit.update(named[n]["label"] for n in placed
                               if _overlap2(named[n]["bbox"], leg, high))
            if hit:
                err("delivery-route", f"{t.id}: carrying {what} from the truck through "
                                      f"{door_id} to its place, the forklift meets "
                                      f"{', '.join(sorted(hit))}")
            if clash:
                checks.append({"level": "warn", "check": "delivery-clash",
                               "text": f"{t.id}: the model puts {what} where "
                                       f"{', '.join(sorted(clash))} already stands"})
            placed.update(ld["names"])
            result.append({"names": ld["names"], "unit": ld["unit"],
                           "group": ld.get("group"), "path": [list(map(round, p)) for p in path],
                           "crate": ld["unit"] == "pallet", "handoff": handoff})
        out[t.id] = {"door": door_id, "truck_at": truck, "loads": result,
                     "truck_facing": facing, "truck_in": [list(q) for q in truck_in],
                     "note": d.get("note"),
                     "outside": [list(map(round, q)) for q in outside],
                     "door_box": [round(v) for v in db]}
    return checks, out


def _overlap2(b, r, high=1e9):
    return (b[0] < r[2] and r[0] < b[3] and b[1] < r[3] and r[1] < b[4]
            and b[5] > 300 and b[2] < high)


def _rect_in(named, label, gap):
    """The solid with this label lies across the door opening (the wall it is in)."""
    for p in named.values():
        if p["label"] == label:
            b = p["bbox"]
            if b[0] < gap[2] and gap[0] < b[3] and b[1] < gap[3] and gap[1] < b[4]:
                return True
    return False


def _label_overlaps(named, label, own, b):
    """A solid with this label overlaps the load's own place, in plan and height."""
    for p in named.values():
        if p["label"] == label:
            q = p["bbox"]
            if (q[0] < own[2] and own[0] < q[3] and q[1] < own[3] and own[1] < q[4]
                    and q[2] < b[5] and b[2] < q[5]):
                return True
    return False
