#!/usr/bin/env python3
"""site-placement: rule-checked placement of yard plant, driven entirely by configuration.

No site, vendor or rule value lives in this file. A project file names the JSON documents:

  site         boundary, buildings, openings, gates, fixed objects, overhead lines, named points
  catalogue    equipment types: body, plinth, height, tags, lift radius, ports, faces
  rules        the rule list. Every rule has an id, a kind (must | feasibility) and a type from RULE_TYPES
  connections  link kinds (cable make-up or pipe), unit costs, tray height
  ontology     optional. Classes of plant and the relations between them; links are generated from it.
               An IndustroML ontology document (meta.format "IndustroML-Ontology") or the legacy form
  layout       item positions, walls, zones, moved fixed objects, links          (evaluate)
  search       variables, derived expressions and a layout template             (search)

Usage:
  python3 placement.py evaluate project.json [--layout FILE] [--plot]
  python3 placement.py search   project.json [--search FILE] [--method anneal|descent|sweep] [--iters N] [--seed S]
  python3 placement.py links    project.json [--layout FILE]      # what the ontology connects to what
  python3 placement.py rules

Units are millimetres, X east, Y north. Rotations are multiples of 90 degrees.
A layout passes only if every rule of kind "must" and every rule of kind "feasibility" passes.
"""
import argparse
import collections
import copy
import csv
import itertools
import json
import math
import os
import random
import re
import sys
import time

import numpy as np
import shapely

import industroml_ontology
from scipy import ndimage
from scipy.optimize import linear_sum_assignment
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, unary_union

RULE_TYPES = {
    "inside_boundary": "select, margin. Every selected shape lies inside the boundary by the margin.",
    "no_overlap": "max_overhang. Plinths at ground do not overlap each other, fixed objects, buildings or solid zones; "
                  "moved fixed objects do not overlap anything; a stacked item overhangs its support by no more than max_overhang.",
    "clearance": "a, b, min | (min_from: height_of_a | height_of_b, floor), unless_walled, walled_min, include_stacked, stacked_fails, ignore_linked, tolerance. "
                 "Nearest distance between every pair drawn from selectors a and b.",
    "contained": "a, zone_tag, margin. Each a lies inside a zone carrying the tag, by the margin.",
    "face_zone": "a, face, depth, obstacles. The zone in front of a named face of each a is inside the boundary and free of the obstacles.",
    "opening_zone": "opening_tag, depth, obstacles. The ground in front of each tagged building opening, for the depth, is free of the obstacles.",
    "access_side": "zone_tag, width. A clear strip of the width runs along at least one side of each zone.",
    "route": "from, to, width, need (all | any), snap. A vehicle path of the width joins a 'from' gate to the 'to' points.",
    "crane": "base, travel_width, overhead_clear, gates, default_radius. An installation order exists in which every item is "
             "lifted from a standing the crane can drive to; removal is the reverse order.",
    "links_routed": "Every link in the layout finds a route.",
    "ontology": "view, relations. Every relation of the project ontology holds in the layout at its multiplicity: "
                "1:1 pairs off, the 'one' end of 1:N or N:1 exists for every member of the 'many' end, no member is left unconnected.",
    "stack": "allow [[upper tag, lower tag], ...]. Every stacked item is an allowed pair.",
}
EXPENSIVE = ("route", "crane")
_ROT = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def _natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def load(path):
    with open(path) as f:
        if str(path).lower().endswith((".yaml", ".yml")):
            import yaml   # only YAML files need PyYAML
            return yaml.safe_load(f)
        return json.load(f)


def expr(e, env):
    """Numbers pass through. A string starting with '=' is arithmetic over the variables."""
    if isinstance(e, str) and e.startswith("="):
        return eval(e[1:], {"__builtins__": {}}, dict(env, min=min, max=max, abs=abs, round=round))
    if isinstance(e, list):
        return [expr(x, env) for x in e]
    if isinstance(e, dict):
        return {k: expr(v, env) for k, v in e.items()}
    return e


class Item:
    """One placed catalogue item. x, y is the centre of the plinth; the body shares the centre."""

    def __init__(self, name, d, cat):
        self.name, self.type = name, d["type"]
        self.t = dict(cat[self.type], **d.get("size", {}))
        self.x, self.y, self.rot, self.on = d["x"], d["y"], int(d.get("rot", 0)) % 360, d.get("on")
        self.tags = set(self.t.get("tags", [])) | set(d.get("tags", []))
        self.group = d.get("group")             # ontology: members connect only within the same group
        self.indoors = bool(d.get("indoors"))   # stands inside a building: exempt from the building overlap test
        self.h, self.z0 = self.t["height"], 0.0
        self.body = self._rect(*self.t["body"])
        self.foot = self._rect(*self.t.get("plinth", self.t["body"]))

    def _rect(self, length, width):
        if self.rot in (90, 270):
            length, width = width, length
        return box(self.x - length / 2, self.y - width / 2, self.x + length / 2, self.y + width / 2)

    def local(self, dx, dy):
        c, s = _ROT[self.rot]
        return (self.x + dx * c - dy * s, self.y + dx * s + dy * c)

    def port(self, name):
        dx, dy, z = self.t["ports"][name]
        x, y = self.local(dx, dy)
        return (x, y, self.z0 + z)

    def face_zone(self, face, depth):
        """Rectangle of the given depth in front of a local face (+x, -x, +y, -y) of the body."""
        length, width = self.t["body"]
        if face[1] == "x":
            c = self.local((length / 2 + depth / 2) * (1 if face[0] == "+" else -1), 0)
            a, b = depth, width
        else:
            c = self.local(0, (width / 2 + depth / 2) * (1 if face[0] == "+" else -1))
            a, b = length, depth
        if self.rot in (90, 270):
            a, b = b, a
        return box(c[0] - a / 2, c[1] - b / 2, c[0] + a / 2, c[1] + b / 2)

    def lift_points(self):
        return [self.local(*p) for p in self.t.get("lift", {}).get("points", [[0, 0]])]

    @property
    def top(self):
        return self.z0 + self.h


class Grid:
    def __init__(self, bounds, cell):
        self.cell = cell
        # cell edges sit on multiples of the cell size, so a result does not shift with the boundary extent
        self.x0, self.y0 = (math.floor(bounds[0] / cell) - 2) * cell, (math.floor(bounds[1] / cell) - 2) * cell
        self.nx = int(math.ceil((bounds[2] - self.x0) / cell)) + 2
        self.ny = int(math.ceil((bounds[3] - self.y0) / cell)) + 2
        xs = self.x0 + (np.arange(self.nx) + 0.5) * cell
        ys = self.y0 + (np.arange(self.ny) + 0.5) * cell
        self.XX, self.YY = np.meshgrid(xs, ys, indexing="ij")

    def rect(self, b, grow=0.0):
        """Every cell the rectangle touches."""
        m = np.zeros((self.nx, self.ny), bool)
        i0 = max(0, int(math.floor((b[0] - grow - self.x0) / self.cell)))
        i1 = min(self.nx, int(math.ceil((b[2] + grow - self.x0) / self.cell)))
        j0 = max(0, int(math.floor((b[1] - grow - self.y0) / self.cell)))
        j1 = min(self.ny, int(math.ceil((b[3] + grow - self.y0) / self.cell)))
        m[i0:i1, j0:j1] = True
        return m

    def inside(self, poly):
        """Cells whose centre lies in the polygon."""
        return shapely.contains_xy(poly, self.XX.ravel(), self.YY.ravel()).reshape(self.nx, self.ny)

    def idx(self, x, y):
        return (min(self.nx - 1, max(0, int((x - self.x0) / self.cell))), min(self.ny - 1, max(0, int((y - self.y0) / self.cell))))


class Layout:
    pass


class Model:
    def __init__(self, project_path):
        self.dir = os.path.dirname(os.path.abspath(project_path))
        self.project = load(project_path)
        get = lambda k: load(os.path.join(self.dir, self.project[k]))
        self.site, self.cat, self.rules, self.conn = get("site"), get("catalogue")["types"], get("rules"), get("connections")
        self.onto = get("ontology") if self.project.get("ontology") else None
        if industroml_ontology.is_industroml(self.onto):
            self.onto = industroml_ontology.to_legacy(self.onto, self.site)
        if self.onto:
            for r in self.onto["relations"]:
                for end in ("from", "to"):
                    if r[end] not in self.onto["classes"]:
                        raise ValueError(f"ontology relation {r['from']} > {r['to']}: class '{r[end]}' is not defined")
                if r["multiplicity"] not in ("1:1", "1:N", "N:1", "N:M"):
                    raise ValueError(f"ontology relation {r['from']} > {r['to']}: multiplicity {r['multiplicity']}")
                if r.get("kind") and r["kind"] not in self.conn["kinds"]:
                    raise ValueError(f"ontology relation {r['from']} > {r['to']}: link kind '{r['kind']}' is not in connections")
        self.boundary = Polygon(self.site["boundary"])
        self.fence = self.boundary.exterior
        self.buildings = {b["name"]: (Polygon(b["polygon"]), set(b.get("tags", []))) for b in self.site.get("buildings", [])}
        self.grid = Grid(self.boundary.bounds, self.rules.get("grid_mm", 500))
        self.g_out = ~self.grid.inside(self.boundary)
        self.g_bld = np.zeros_like(self.g_out)
        for p, _ in self.buildings.values():
            self.g_bld |= self.grid.inside(p)
        self.tol = self.rules.get("tolerance", 0)
        self.plot_base = next((r["base"] for r in self.rules["rules"] if r["type"] == "crane"), None)

    # ------------------------------------------------------------------ layout geometry
    def build(self, layout):
        L = Layout()
        gap = self.rules.get("deck_gap", 0)
        L.items = {k: Item(k, v, self.cat) for k, v in layout["items"].items()}
        for it in L.items.values():
            if it.on:
                it.z0 = L.items[it.on].top + gap
        L.fixed = {}
        moves = layout.get("move_fixed", {})
        for f in self.site.get("fixed", []):
            if f["name"] in layout.get("remove_fixed", []):
                continue
            r, mv = list(f["rect"]), moves.get(f["name"])
            if mv is not None:
                r = list(mv) if len(mv) == 4 else [r[0] + mv[0], r[1] + mv[1], r[2] + mv[0], r[3] + mv[1]]
            L.fixed[f["name"]] = dict(shape=box(*r), h=f.get("height", 0), tags=set(f.get("tags", [])), moved=mv is not None, origin=box(*f["rect"]))
        L.zones = {z["name"]: dict(shape=box(*z["rect"]), tags=set(z.get("tags", [])), allow=set(z.get("allow_tags", []))) for z in layout.get("zones", [])}
        L.walls = [LineString([(w[0], w[1]), (w[2], w[3])]) for w in layout.get("walls", [])]
        L.late = set(layout.get("late", []))
        L.links = list(layout.get("links", []))
        L.onto = None
        if self.onto and layout.get("ontology_links", True):
            gen, L.onto = self.ontology_links(L)
            L.links += gen
        return L

    # ------------------------------------------------------------------ ontology: what connects to what
    def members(self, L, cls):
        """Members of an ontology class in this layout -> [(name, link reference prefix, (x, y), group, Item or None)].
        A class collects items by catalogue 'types' or 'tag', site 'points' and 'fixed' objects. 'match' (from an
        IndustroML ontology) takes items whose catalogue type has one of the 'kinds' and that carry every one of the 'labels'."""
        c, out = self.onto["classes"][cls], []
        match = lambda it, m: (not m["kinds"] or it.t.get("kind") in m["kinds"]) and set(m["labels"]) <= it.tags  # noqa: E731
        for k, it in L.items.items():
            if it.type in c.get("types", ()) or c.get("tag") in it.tags or any(match(it, m) for m in c.get("match", ())):
                out.append((k, k, (it.x, it.y), it.group, it))
        for k in c.get("points", ()):
            p = self.site["points"][k]
            at = p["at"] if isinstance(p, dict) else p
            out.append((k, "@" + k, (at[0], at[1]), p.get("group") if isinstance(p, dict) else None, None))
        for k in c.get("fixed", ()):
            if k in L.fixed:
                ct = L.fixed[k]["shape"].centroid
                out.append((k, "#" + k, (ct.x, ct.y), None, None))
        return sorted(out, key=lambda m: _natural(m[0]))

    @staticmethod
    def _pair(A, B, mult, how):
        """Pairs (i, j) between member lists A and B for a multiplicity read from -> to.
        Members that both carry a group connect only within it. 'nearest' minimises total rectilinear distance."""
        if not A or not B:
            return []
        ok = lambda a, b: a[3] is None or b[3] is None or a[3] == b[3]
        d = np.array([[abs(a[2][0] - b[2][0]) + abs(a[2][1] - b[2][1]) if ok(a, b) else np.inf for b in B] for a in A], float)
        if mult == "N:M":
            return [(i, j) for i in range(len(A)) for j in range(len(B)) if np.isfinite(d[i, j])]
        if mult == "1:N":
            return [(i, j) for j, i in Model._pair(B, A, "N:1", how)]
        if how == "order":
            if mult == "1:1":
                return [(i, i) for i in range(min(len(A), len(B))) if np.isfinite(d[i, i])]
            return [(i, i * len(B) // len(A)) for i in range(len(A))]
        big = 1e12
        cost = np.where(np.isfinite(d), d, big)
        if mult == "N:1" and how != "balanced":
            return [(i, int(cost[i].argmin())) for i in range(len(A)) if cost[i].min() < big]
        cap = 1 if mult == "1:1" else math.ceil(len(A) / len(B))   # balanced: no 'one' end takes more than its share
        rows, cols = linear_sum_assignment(np.repeat(cost, cap, axis=1))
        return sorted((int(i), int(j) // cap) for i, j in zip(rows, cols) if cost[i, j // cap] < big)

    def ontology_links(self, L):
        """Links generated from the ontology, and a report: per relation the pairs made and what does not hold."""
        links, report = [], []
        for c, v in self.onto["classes"].items():
            n = len(self.members(L, c))
            if n < v.get("min", 0):
                report.append(dict(relation=c, view="", multiplicity="", pairs=[], problems=[f"{c}: {n} present, {v['min']} or more needed"]))
        for r in self.onto["relations"]:
            A, B, mult = self.members(L, r["from"]), self.members(L, r["to"]), r["multiplicity"]
            rid = r.get("id", f"{r['from']} > {r['to']}" + (f" ({r['service']})" if r.get("service") else ""))
            pairs, bad = self._pair(A, B, mult, r.get("assign", "nearest")), []
            if not r.get("optional"):
                bad += [f"no {c}" for c, m in ((r["from"], A), (r["to"], B)) if not m]
            if A and B:
                na, nb = collections.Counter(i for i, _ in pairs), collections.Counter(j for _, j in pairs)
                one_a, one_b = mult[0] == "1", mult[2] == "1"   # each B has exactly one A; each A has exactly one B
                for i, a in enumerate(A):
                    if na[i] == 0 and not r.get("optional"):
                        bad.append(f"{a[0]} has no {r['to']}")
                    elif one_b and na[i] > 1:
                        bad.append(f"{a[0]} has {na[i]} {r['to']}")
                for j, b in enumerate(B):
                    if nb[j] == 0 and not r.get("optional"):
                        bad.append(f"{b[0]} has no {r['from']}")
                    elif one_a and nb[j] > 1:
                        bad.append(f"{b[0]} has {nb[j]} {r['from']}")
            if r.get("kind"):
                seen = collections.Counter()
                for i, j in pairs:
                    ends = []
                    for m, key, other in ((A[i], "from_port", B[j]), (B[j], "to_port", A[i])):
                        if m[4] is None:
                            ends.append(m[1])
                            continue
                        seen[(m[0], key)] += 1
                        port = r.get(key, "").format(n=seen[(m[0], key)], other=other[0])
                        if port not in m[4].t.get("ports", {}):
                            bad.append(f"{m[0]} ({m[4].type}) has no port '{port}'")
                            ends = None
                            break
                        ends.append(f"{m[1]}.{port}")
                    if ends:
                        links.append({"name": f"{A[i][0]} > {B[j][0]}" + (f" {r['service']}" if r.get("service") else ""), "kind": r["kind"],
                                      "from": ends[0], "to": ends[1], "relation": rid})
            report.append(dict(relation=rid, view=r.get("view", ""), multiplicity=mult, pairs=[[A[i][0], B[j][0]] for i, j in pairs], problems=bad))
        return links, report

    def select(self, L, sel):
        """Selector -> list of (label, shape, height, Item or None). A list of selectors is their union."""
        if isinstance(sel, list):
            return [x for s in sel for x in self.select(L, s)]
        out, geom = [], sel.get("geom", "body")
        for k, it in L.items.items():
            hit = it.type in sel.get("type", ()) or sel.get("tag") in it.tags or k in sel.get("name", ()) or sel.get("items") == "all"
            if not hit or sel.get("not_tag") in it.tags or (sel.get("level") == "ground" and it.on) or it.h < sel.get("min_height", 0):
                continue
            out.append((k, it.foot if geom == "plinth" else it.body, it.top, it))
        for k, f in L.fixed.items():
            hit = sel.get("fixed") == "all" or k in sel.get("fixed", ()) or sel.get("fixed_tag") in f["tags"] or (sel.get("moved") and f["moved"])
            if hit and sel.get("not_fixed_tag") not in f["tags"] and f["h"] >= sel.get("min_height", 0):
                out.append((k, f["shape"], f["h"], None))
        if sel.get("boundary"):
            out.append(("boundary", self.fence, 0, None))
        if "building" in sel:
            out += [(k, p, 0, None) for k, (p, tg) in self.buildings.items() if sel["building"] is True or sel["building"] in tg]
        if "opening_tag" in sel:
            out += [(o["name"], LineString([o["p1"], o["p2"]]), 0, None) for o in self.site.get("openings", []) if sel["opening_tag"] in o.get("tags", [])]
        if "zone_tag" in sel:
            out += [(k, z["shape"], 0, None) for k, z in L.zones.items() if sel["zone_tag"] in z["tags"]]
        if sel.get("overhead"):
            out += [(o["name"], LineString(o["points"]), 0, None) for o in self.site.get("overhead_lines", [])]
        if "service" in sel or "service_tag" in sel:
            out += [(o["name"], LineString(o["points"]), 0, None) for o in self.site.get("services", [])
                    if o["name"] in sel.get("service", ()) or sel.get("service_tag") in o.get("tags", [])]
        if sel.get("walls"):
            out += [(f"wall {i + 1}", w, 0, None) for i, w in enumerate(L.walls)]
        return out

    @staticmethod
    def walled(L, a, b):
        p, q = nearest_points(a, b)
        seg = LineString([p, q])
        return seg.length > 0 and any(seg.intersects(w) for w in L.walls)

    def obstacles(self, L, present=None, skip=()):
        """Ground obstacles for vehicles: buildings, fixed objects, solid zones, plinths of items at ground."""
        obs = [p for p, _ in self.buildings.values()]
        obs += [f["shape"] for k, f in L.fixed.items() if k not in skip]
        obs += [z["shape"] for z in L.zones.values() if "solid" in z["tags"] and self.occupied(L, z, present)]
        obs += [it.foot for k, it in L.items.items() if not it.on and not it.indoors and k not in skip and (present is None or k in present)]
        return obs

    @staticmethod
    def occupied(L, zone, present):
        """During the build sequence a solid zone is ground a crane may use until the first item is set in it."""
        return present is None or "always_solid" in zone["tags"] or any(zone["shape"].intersects(L.items[k].foot) for k in present)

    def corridor(self, L, width, present=None, skip=()):
        """Region the centre of a vehicle of the given width can occupy, as a list of connected polygons."""
        grown = unary_union([o.buffer(width / 2, quad_segs=16) for o in self.obstacles(L, present, skip)])
        free = self.boundary.buffer(-width / 2, quad_segs=16).difference(grown)
        parts = list(free.geoms) if hasattr(free, "geoms") else [free]
        return [p for p in parts if isinstance(p, Polygon) and not p.is_empty]

    @staticmethod
    def part_of(parts, pt, snap):
        best, p = None, Point(pt)
        for i, part in enumerate(parts):
            d = part.distance(p)
            if d <= snap and (best is None or d < best[0]):
                best = (d, i)
        return None if best is None else best[1]

    def point(self, name):
        for g in self.site.get("gates", []):
            if g["name"] == name:
                return tuple(g["at"])
        for o in self.site.get("openings", []):
            if o["name"] == name:
                return tuple(o.get("approach", [(o["p1"][0] + o["p2"][0]) / 2, (o["p1"][1] + o["p2"][1]) / 2]))
        p = self.site["points"][name]
        return tuple((p["at"] if isinstance(p, dict) else p)[:2])

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, layout, lazy=False):
        """lazy: when a cheaper 'must' rule has failed, the route and crane rules are not run and count as not met."""
        L, rows, extra = self.build(layout), [], {"lazy": lazy}
        rules = sorted([r for r in self.rules["rules"] if not r.get("off")], key=lambda r: r["type"] in EXPENSIVE)
        failed_must = False
        for r in rules:
            if lazy and failed_must and r["type"] in EXPENSIVE:
                ok, measured, detail = False, "not run: an earlier must rule failed", {"skipped": True}
            else:
                try:
                    ok, measured, detail = getattr(self, "r_" + r["type"])(L, r, extra)
                except Exception as e:  # a rule that cannot be evaluated is not met
                    ok, measured, detail = False, f"error: {type(e).__name__}: {e}", {}
            must = r["kind"] == "must"
            failed_must |= must and not ok
            rows.append(dict(id=r["id"], kind=r["kind"], type=r["type"], text=r.get("text", ""), source=r.get("source", ""),
                             required=r.get("required", r.get("min", r.get("width", ""))), measured=measured,
                             result="PASS" if ok else ("FAIL" if must else "MISS"), detail=detail))
        order = {r["id"]: i for i, r in enumerate(self.rules["rules"])}
        rows.sort(key=lambda x: order[x["id"]])
        links, cost = self.links(L)
        must = [x["id"] for x in rows if x["result"] == "FAIL"]
        feas = [x["id"] for x in rows if x["result"] == "MISS"]
        short = sum(x["detail"].get("shortfall", 0) for x in rows if x["result"] != "PASS")
        return dict(
            verdict="PASS" if not (must or feas) else "FAIL", must_failed=must, feasibility_not_met=feas, shortfall_mm=round(short),
            rows=rows, links=links, cost=cost, ontology=L.onto, install_order=extra.get("install_order"), lifts=extra.get("lifts"),
            geometry=dict(
                items={k: dict(type=i.type, body=list(i.body.bounds), plinth=list(i.foot.bounds), z0=i.z0, top=i.top, on=i.on) for k, i in L.items.items()},
                fixed={k: dict(rect=list(f["shape"].bounds), height=f["h"], moved=f["moved"]) for k, f in L.fixed.items()},
                zones={k: list(z["shape"].bounds) for k, z in L.zones.items()},
                walls=[list(w.coords[0]) + list(w.coords[1]) for w in L.walls]))

    # ------------------------------------------------------------------ rule types
    def r_inside_boundary(self, L, r, extra):
        inner = self.boundary.buffer(-r.get("margin", 0))
        bad = [k for k, s, _, _ in self.select(L, r["select"]) if not inner.contains(s)]
        return not bad, ", ".join(bad) or "all inside", {}

    def r_no_overlap(self, L, r, extra):
        bad, eps = [], r.get("min_area", 1)
        ground = [(k, i) for k, i in L.items.items() if not i.on]
        for n, (a, ia) in enumerate(ground):
            bad += [f"{a}/{b}" for b, ib in ground[n + 1:] if ia.foot.intersection(ib.foot).area > eps]
            bad += [f"{a}/{k}" for k, f in L.fixed.items() if ia.foot.intersection(f["shape"]).area > eps]
            bad += [f"{a}/{k}" for k, (p, _) in self.buildings.items() if not ia.indoors and ia.foot.intersection(p).area > eps]
            bad += [f"{a}/{k}" for k, z in L.zones.items() if "solid" in z["tags"] and not (z["allow"] & ia.tags) and ia.foot.intersection(z["shape"]).area > eps]
        for k, f in L.fixed.items():
            if not f["moved"]:
                continue
            bad += [f"{k}/{k2}" for k2, f2 in L.fixed.items() if k2 != k and (not f2["moved"] or k < k2) and f["shape"].intersection(f2["shape"]).area > eps
                    and not f["origin"].intersection(f2["origin"]).area > eps]  # objects that share ground as surveyed may keep doing so
            bad += [f"{k}/{b}" for b, (p, _) in self.buildings.items() if f["shape"].intersection(p).area > eps]
            bad += [f"{k}/{z}" for z, zz in L.zones.items() if "solid" in zz["tags"] and f["shape"].intersection(zz["shape"]).area > eps]
        over = r.get("max_overhang")
        for k, it in L.items.items():
            if it.on and over is not None and not L.items[it.on].foot.buffer(over, join_style=2).contains(it.body):
                bad.append(f"{k} overhangs {it.on}")
        return not bad, ", ".join(bad[:8]) or "none", {"shortfall": 2000 * len(bad)}

    def r_clearance(self, L, r, extra):
        A, B = self.select(L, r["a"]), self.select(L, r["b"])
        tol, worst, bad, short, seen = r.get("tolerance", self.tol), None, [], 0.0, set()
        linked = {frozenset((l["from"].split(".")[0], l["to"].split(".")[0])) for l in L.links} if r.get("ignore_linked") else set()
        for ka, sa, ha, ia in A:
            for kb, sb, hb, ib in B:
                if ka == kb or frozenset((ka, kb)) in seen or frozenset((ka, kb)) in linked:
                    continue
                direct = bool(ia and ib and (ia.on == kb or ib.on == ka))
                if direct and not r.get("stacked_fails"):
                    continue
                if not direct and not r.get("include_stacked") and ((ia and ia.on) or (ib and ib.on)):
                    continue
                seen.add(frozenset((ka, kb)))
                need = r["min"] if "min" in r else max(r.get("floor", 0), ha if r["min_from"] == "height_of_a" else hb)
                if r.get("unless_walled") and self.walled(L, sa, sb):
                    need = r.get("walled_min", 0)
                d = 0.0 if direct else sa.distance(sb)
                if worst is None or d - need < worst[0] - worst[3]:
                    p, q = nearest_points(sa, sb)
                    worst = (d, ka, kb, need, [p.x, p.y, q.x, q.y])
                if d < need - tol:
                    bad.append((d - need, f"{ka}-{kb} {d:,.0f}"))
                    short += need - d
        if worst is None:
            return True, "no pair", {}
        detail = dict(worst=round(worst[0], 1), pair=[worst[1], worst[2]], need=worst[3], line=worst[4], shortfall=short)
        return not bad, "; ".join(x[1] for x in sorted(bad)[:6]) or f"min {worst[0]:,.0f} ({worst[1]}-{worst[2]})", detail

    def r_contained(self, L, r, extra):
        zones = [s for _, s, _, _ in self.select(L, {"zone_tag": r["zone_tag"]})]
        m = r.get("margin", 0) - r.get("tolerance", self.tol)
        bad = [k for k, s, _, _ in self.select(L, r["a"]) if not any(z.buffer(-m, join_style=2).contains(s) for z in zones)]
        return not bad, ", ".join(bad) or "all contained", {"shortfall": 1000 * len(bad)}

    def r_face_zone(self, L, r, extra):
        bad, obs = [], self.select(L, r["obstacles"])
        for k, _, _, it in self.select(L, r["a"]):
            face = it.t.get("faces", {}).get(r["face"])
            for f in ([face] if isinstance(face, str) else face or []):
                zone = it.face_zone(f, r["depth"])
                hits = [ko for ko, so, _, io in obs if ko != k and not (io and (io.on == k or it.on == ko)) and zone.intersection(so).area > 1]
                hits += [] if self.boundary.contains(zone) else ["boundary"]
                hits += [b for b, (p, _) in self.buildings.items() if zone.intersection(p).area > 1]
                if hits:
                    bad.append(f"{k}: {', '.join(hits[:3])}")
        return not bad, "; ".join(bad[:6]) or "clear", {"shortfall": 1000 * len(bad)}

    def r_opening_zone(self, L, r, extra):
        bad, obs = [], self.select(L, r["obstacles"])
        solid = unary_union([p for p, _ in self.buildings.values()])
        for o in self.site.get("openings", []):
            if r["opening_tag"] not in o.get("tags", []):
                continue
            (x1, y1), (x2, y2) = o["p1"], o["p2"]
            ln = math.hypot(x2 - x1, y2 - y1)
            nx, ny = -(y2 - y1) / ln, (x2 - x1) / ln
            if solid.contains(Point((x1 + x2) / 2 + nx * 200, (y1 + y2) / 2 + ny * 200)):
                nx, ny = -nx, -ny
            d = r["depth"]
            zone = Polygon([(x1, y1), (x2, y2), (x2 + nx * d, y2 + ny * d), (x1 + nx * d, y1 + ny * d)])
            hits = [k for k, sh, _, it in obs if not (it and it.indoors) and zone.intersection(sh).area > 1]
            if hits:
                bad.append(f"{o['name']}: {', '.join(hits[:3])}")
        return not bad, "; ".join(bad[:6]) or "clear", {"shortfall": 1000 * len(bad)}

    def r_access_side(self, L, r, extra):
        res, w = [], r["width"]
        for k, s, _, _ in self.select(L, {"zone_tag": r["zone_tag"]}):
            obs = unary_union([o for o in self.obstacles(L) if not o.equals(s)])
            x0, y0, x1, y1 = s.bounds
            sides = (("south", box(x0, y0 - w, x1, y0)), ("north", box(x0, y1, x1, y1 + w)), ("west", box(x0 - w, y0, x0, y1)), ("east", box(x1, y0, x1 + w, y1)))
            res.append((k, next((n for n, st in sides if self.boundary.contains(st) and st.intersection(obs).area < 1), None)))
        bad = [k for k, side in res if side is None]
        return not bad, ", ".join(f"{k}: {side or 'no clear side'}" for k, side in res) or "no zone", {"shortfall": 1000 * len(bad)}

    def r_route(self, L, r, extra):
        snap = r.get("snap", 3000)

        def reach(width):
            parts = extra.setdefault(("corridor", width), self.corridor(L, width))
            got = {}
            for g in r["from"]:
                pg = self.part_of(parts, self.point(g), snap)
                for t in r["to"]:
                    if pg is not None and pg == self.part_of(parts, self.point(t), snap):
                        got.setdefault(t, []).append(g)
            return got
        got = reach(r["width"])
        ok = bool(got) if r.get("need", "all") == "any" else all(t in got for t in r["to"])
        widest = None
        if ok and r.get("report_width", True) and not extra.get("lazy"):
            lo, hi = r["width"], r["width"] + r.get("report_up_to", 4000)
            for _ in range(6):
                mid = (lo + hi) / 2
                g2 = reach(mid)
                if (bool(g2) if r.get("need", "all") == "any" else all(t in g2 for t in r["to"])):
                    lo = mid
                else:
                    hi = mid
            widest = int(lo // 10 * 10)
        short = 0
        if not ok:   # widest vehicle that would get through, so a search can tell a near miss from a blocked route
            lo, hi = 0.0, float(r["width"])
            for _ in range(5):
                mid = (lo + hi) / 2
                g2 = reach(mid) if mid > 0 else {}
                if (bool(g2) if r.get("need", "all") == "any" else all(t in g2 for t in r["to"])):
                    lo = mid
                else:
                    hi = mid
            short, widest = r["width"] - lo, int(lo // 10 * 10)
        txt = "; ".join(f"{t}: {'via ' + ', '.join(got[t]) if t in got else 'no route'}" for t in r["to"])
        note = f"; clear width {widest:,} or more" if ok and widest else (f"; about {widest:,} available" if not ok else "")
        return ok, txt + note, dict(via=got, width=widest, shortfall=short)

    def r_stack(self, L, r, extra):
        bad, stacked = [], []
        for k, it in L.items.items():
            if it.on:
                lower = L.items[it.on]
                stacked.append(f"{k} on {it.on} (top {it.top:,.0f})")
                if not any(u in it.tags and lo in lower.tags for u, lo in r.get("allow", [])):
                    bad.append(f"{k} on {it.on}")
        return not bad, "; ".join(bad or stacked) or "none", {"shortfall": 3000 * len(bad)}

    def r_ontology(self, L, r, extra):
        if L.onto is None:
            return False, "the project has no ontology, or the layout turns it off", {"shortfall": 3000}
        rows = [x for x in L.onto if (not r.get("view") or x["view"] in ("", r["view"])) and (not r.get("relations") or x["relation"] in r["relations"])]
        bad = [f"{x['relation']}: {p}" for x in rows for p in x["problems"]]
        n = sum(len(x["pairs"]) for x in rows)
        return not bad, "; ".join(bad) or f"{len(rows)} relations hold, {n} connections", {"shortfall": 3000 * len(bad)}

    def r_links_routed(self, L, r, extra):
        links, _ = self.links(L)
        miss = [x["name"] for x in links if x["length_m"] is None]
        return not miss, ", ".join(miss) or f"{len(links)} links routed", {"shortfall": 3000 * len(miss)}

    def r_crane(self, L, r, extra):
        """Peel items off the finished layout one at a time; the reverse is an installation order.
        Removing an item only frees space, so taking any liftable item first never blocks a later one."""
        gr, base = self.grid, r["base"]
        static = self.g_out | self.g_bld
        for k, f in L.fixed.items():
            if k not in L.late:
                static |= gr.rect(f["shape"].bounds)
        clear = r.get("overhead_clear", 0)
        for o in self.site.get("overhead_lines", []):
            static |= gr.inside(LineString(o["points"]).buffer(max(clear, 1)))
        nx, ny = int(math.ceil(base[0] / gr.cell)) + 1, int(math.ceil(base[1] / gr.cell)) + 1
        shapes = [np.ones((nx, ny), np.uint8), np.ones((ny, nx), np.uint8)]
        gates = [self.point(g) for g in r["gates"]]
        present = {k for k in L.items if k not in L.late}
        order, lifts = [], []
        while present:
            ob = static.copy()
            for k in present:
                if not L.items[k].on:
                    ob |= gr.rect(L.items[k].foot.bounds)
            for z in L.zones.values():
                if "solid" in z["tags"] and self.occupied(L, z, present):
                    ob |= gr.rect(z["shape"].bounds)
            free = (~ob).astype(np.uint8)
            stand = np.zeros(ob.shape, bool)
            for fp in shapes:
                stand |= ndimage.minimum_filter(free, footprint=fp, mode="constant", cval=0).astype(bool)
            parts = self.corridor(L, r["travel_width"], present=present, skip=L.late)
            gate_parts = {self.part_of(parts, g, r.get("snap", 3000)) for g in gates} - {None}
            sx, sy = gr.XX[stand], gr.YY[stand]
            if gate_parts and len(sx):
                drive = unary_union([parts[i] for i in gate_parts])
                keep = shapely.contains_xy(drive, sx, sy)
                sx, sy = sx[keep], sy[keep]
            else:
                sx = sy = np.array([])
            done = None
            for k in sorted(present):
                it = L.items[k]
                if not len(sx) or any(L.items[u].on == k for u in present):
                    continue
                radius = it.t.get("lift", {}).get("radius", r.get("default_radius", 20000))
                d = np.max([np.hypot(sx - lx, sy - ly) for lx, ly in it.lift_points()], axis=0)
                n = int(np.argmin(d))
                if d[n] <= radius:
                    done = dict(item=k, radius_m=round(float(d[n]) / 1000, 1), limit_m=radius / 1000, standing=[float(sx[n]), float(sy[n])])
                    break
            if done is None:
                break
            present.discard(done["item"])
            order.append(done["item"])
            lifts.append(done)
        order.reverse()
        lifts.reverse()
        extra["install_order"] = order + sorted(L.late)
        extra["lifts"] = lifts
        if present:
            return False, "no reachable standing for: " + ", ".join(sorted(present)), {"shortfall": 3000 * len(present)}
        return True, " > ".join(order), {}

    # ------------------------------------------------------------------ links: cable on tray, or pipe
    def end(self, L, ref):
        """'item.port', '@site point' or '#fixed object' -> ((x, y, z), owner names to unblock)"""
        if ref.startswith("@"):
            p = self.site["points"][ref[1:]]
            at = p["at"] if isinstance(p, dict) else p
            return (at[0], at[1], at[2] if len(at) > 2 else 0), [p["inside"]] if isinstance(p, dict) and p.get("inside") else []
        if ref.startswith("#"):
            f = L.fixed[ref[1:]]
            c = f["shape"].centroid
            return (c.x, c.y, f["h"]), [ref[1:]]
        name, port = ref.split(".")
        it = L.items[name]
        return it.port(port), [name] + ([it.on] if it.on else [])

    def links(self, L):
        gr, tz, standoff = self.grid, self.conn.get("tray_z", 0), self.conn.get("standoff", 0)
        avoid, stacked = self.conn.get("avoid", "plinth"), self.conn.get("avoid_stacked", False)
        own = {k: gr.rect((it.foot if avoid == "plinth" else it.body).bounds) for k, it in L.items.items() if (stacked or not it.on) and "tray_over" not in it.tags}
        own.update({k: gr.rect(f["shape"].bounds) for k, f in L.fixed.items() if "tray_ok" not in f["tags"]})
        own.update({n["name"]: gr.rect(n["rect"]) for n in self.site.get("no_tray", []) if n.get("name")})
        base = self.g_out.copy()
        for n in self.site.get("no_tray", []):
            if not n.get("name"):
                base |= gr.rect(n["rect"])
        zones = [(z["shape"], gr.rect(z["shape"].bounds)) for z in L.zones.values() if "no_tray" in z["tags"]]
        res, total = [], 0.0
        for l in L.links:
            kd = self.conn["kinds"][l["kind"]]
            (a, oa), (b, ob) = self.end(L, l["from"]), self.end(L, l["to"])
            if kd.get("route", "tray") == "direct":
                length = (abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])) / 1000
            else:
                blk = base.copy()
                for k, m in own.items():
                    if k not in oa + ob:
                        blk |= m
                for shape, m in zones:
                    inside = [k for k in oa + ob if k in L.items and shape.contains(L.items[k].body.centroid)]
                    if not inside:
                        blk |= m
                    else:  # a link may leave its own zone, keeping the standoff from the other items in it
                        for k, it in L.items.items():
                            if k not in inside and k in own and shape.intersects(it.body):
                                blk |= gr.rect(it.body.bounds, standoff)
                steps = self._wave(blk, gr.idx(a[0], a[1]), gr.idx(b[0], b[1]))
                top = max(tz, a[2], b[2])
                length = None if steps is None else (steps * gr.cell + (top - a[2]) + (top - b[2])) / 1000
            m_ = length or 0
            kg = m_ * kd.get("cores", 0) * kd.get("csa_mm2", 0) * kd.get("kg_per_mm2_m", 0)
            c = kg * kd.get("cost_per_kg", 0) + m_ * kd.get("cost_per_m", 0) * kd.get("count", 1)
            total += c
            res.append(dict(name=l.get("name", l["from"] + " > " + l["to"]), kind=l["kind"], length_m=None if length is None else round(length, 1),
                            conductor_kg=round(kg), cost=round(c)))
        by = collections.defaultdict(lambda: dict(n=0, m=0.0, conductor_t=0.0, cost=0.0))
        for x in res:
            b_ = by[x["kind"]]
            b_["n"] += 1
            b_["m"] += x["length_m"] or 0
            b_["conductor_t"] += x["conductor_kg"] / 1000
            b_["cost"] += x["cost"]
        by = {k: dict(n=v["n"], m=round(v["m"], 1), conductor_t=round(v["conductor_t"], 2), cost=round(v["cost"])) for k, v in by.items()}
        return res, dict(total=round(total), conductor_t=round(sum(x["conductor_kg"] for x in res) / 1000, 2), by_kind=by)

    @staticmethod
    def _wave(blk, s, t):
        """Shortest 4-connected path length in cells, or None."""
        free = ~blk
        free[s] = free[t] = True
        seen = np.zeros(blk.shape, bool)
        seen[s] = True
        front, n = seen.copy(), 0
        while front.any():
            if front[t]:
                return n
            nb = np.zeros_like(front)
            nb[1:, :] |= front[:-1, :]
            nb[:-1, :] |= front[1:, :]
            nb[:, 1:] |= front[:, :-1]
            nb[:, :-1] |= front[:, 1:]
            front = nb & free & ~seen
            seen |= front
            n += 1
        return None


# ---------------------------------------------------------------------- search
def render(spec, values):
    env = dict(values)
    for k, e in spec.get("derived", {}).items():
        env[k] = expr(e, env)
    return expr(copy.deepcopy(spec["layout"]), env), env


def score(res):
    """Lower is better: must rules failed, feasibility rules not met, total shortfall, cost."""
    return (len(res["must_failed"]), len(res["feasibility_not_met"]), res["shortfall_mm"], res["cost"]["total"])


class Log:
    """Every model tested is recorded: one CSV row and one JSON line holding the layout."""
    HEAD = ["test", "time", "name", "verdict", "must_failed", "feasibility_not_met", "shortfall_mm", "cost", "conductor_t", "rules_not_met", "variables"]

    def __init__(self, out):
        os.makedirs(out, exist_ok=True)
        self.csv, self.jsonl = os.path.join(out, "tested_log.csv"), os.path.join(out, "tested.jsonl")
        self.n = max(0, sum(1 for _ in open(self.csv)) - 1) if os.path.exists(self.csv) else 0

    def add(self, name, layout, res, values=None):
        self.n += 1
        tid, new = f"T{self.n:05d}", not os.path.exists(self.csv)
        with open(self.csv, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(self.HEAD)
            w.writerow([tid, time.strftime("%Y-%m-%d %H:%M:%S"), name, res["verdict"], len(res["must_failed"]), len(res["feasibility_not_met"]),
                        res["shortfall_mm"], res["cost"]["total"], res["cost"]["conductor_t"],
                        "; ".join(res["must_failed"] + res["feasibility_not_met"]), json.dumps(values or {})])
        with open(self.jsonl, "a") as f:
            f.write(json.dumps(dict(test=tid, variables=values, layout=layout)) + "\n")
        return tid


def search(model, spec, log, method="anneal", iters=300, seed=1, quiet=False):
    rnd, V = random.Random(seed), spec["variables"]
    penalty = spec.get("penalty", {})
    p_rule, p_mm = penalty.get("per_rule", 1e6), penalty.get("per_mm", 100)

    def clamp(k, x):
        d = V[k]
        st = d.get("step", 50)
        return min(d["max"], max(d["min"], round(x / st) * st))

    def valid(env):
        return all(expr(c, env) for c in spec.get("require", []))

    def run(v, name):
        lay, env = render(spec, v)
        if not valid(env):
            return None
        res = model.evaluate(lay, lazy=True)
        return score(res), res, lay, log.add(name, lay, res, v)

    def energy(sc):
        return sc[3] + p_rule * (sc[0] + sc[1]) + p_mm * sc[2]

    val = {k: d.get("start", d["choices"][0] if "choices" in d else d["min"]) for k, d in V.items()}
    first = run(val, "start")
    if first is None:
        raise SystemExit("the start values do not satisfy 'require'")
    cur, best = first[0], (first[0], dict(val), first[3])

    def consider(v, name):
        nonlocal best
        out = run(v, name)
        if out is None:
            return None
        if out[0] < best[0]:
            best = (out[0], dict(v), out[3])
            if not quiet:
                print(f"{out[3]}  must {out[0][0]}  feasibility {out[0][1]}  shortfall {out[0][2]:,} mm  cost {out[0][3]:,.0f}", flush=True)
        return out[0]

    if method == "sweep":
        axes = [d["choices"] if "choices" in d else list(np.arange(d["min"], d["max"] + 1e-9, d.get("sweep_step", d.get("step", 50)))) for d in V.values()]
        for n, combo in enumerate(itertools.product(*axes)):
            consider({k: (x.item() if hasattr(x, "item") else x) for k, x in zip(V, combo)}, f"sweep {n + 1}")
    if method == "anneal":
        t0 = spec.get("temperature", 0.03) * max(1.0, abs(cur[3]))
        for n in range(iters):
            v = dict(val)
            for k in rnd.sample(list(V), k=1 if rnd.random() < 0.7 else min(2, len(V))):
                d = V[k]
                v[k] = rnd.choice(d["choices"]) if "choices" in d else clamp(k, v[k] + rnd.choice([-1, 1]) * d.get("step", 50) * rnd.choice([1, 1, 2, 5, 20]))
            if v == val:
                continue
            sc = consider(v, f"anneal {n + 1}")
            if sc is None:
                continue
            de, t = energy(sc) - energy(cur), max(t0 * (1 - n / max(1, iters)), 1e-9)
            if de <= 0 or rnd.random() < math.exp(-de / t):
                val, cur = v, sc
    if method in ("anneal", "descent"):
        val, cur, improved, n = dict(best[1]), best[0], True, 0
        while improved and n < iters:
            improved = False
            for k, d in V.items():
                trials = [c for c in d["choices"] if c != val[k]] if "choices" in d else [clamp(k, val[k] + s * d.get("step", 50) * m) for m in (20, 5, 1) for s in (-1, 1)]
                for x in trials:
                    if x == val[k]:
                        continue
                    n += 1
                    sc = consider(dict(val, **{k: x}), f"descent {n}")
                    if sc is not None and sc < cur:
                        val, cur, improved = dict(val, **{k: x}), sc, True
                        break
    lay, _ = render(spec, best[1])
    return best[1], lay, model.evaluate(lay), best[2]


# ---------------------------------------------------------------------- drawing
def plot(model, res, path, title="", stage=None):
    """Plan to scale. Every object is named: on the object where it fits, otherwise by a letter listed in the key.
    stage=(first, last): draw the build at the end of lift 'last' and mark the lifts first..last with their crane standings."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, Polygon as MP, Rectangle
    b = model.boundary.bounds
    w, h = b[2] - b[0], b[3] - b[1]
    fig = plt.figure(figsize=(16, 16 * h / w + 2.6), dpi=130)
    ax = fig.add_axes([0.01, 0.24, 0.98, 0.72])
    ax.plot(*model.boundary.exterior.xy, color="#888", ls="--", lw=1.2)
    for name, (p, _) in model.buildings.items():
        ax.add_patch(MP(list(p.exterior.coords), closed=True, fc="#eeeeee", ec="#222", lw=1.4))
        c = p.representative_point()
        ax.text(c.x, c.y, name, ha="center", va="center", fontsize=7, color="#555")
    for o in model.site.get("openings", []):
        ax.plot([o["p1"][0], o["p2"][0]], [o["p1"][1], o["p2"][1]], color="#B5450A", lw=2.5, solid_capstyle="butt", zorder=4)
        ax.text((o["p1"][0] + o["p2"][0]) / 2, (o["p1"][1] + o["p2"][1]) / 2 + 500, o["name"], fontsize=4.5, ha="center", color="#B5450A")
    for g in model.site.get("gates", []):
        ax.plot(*g["at"], marker="^", color="#2A5A3D", ms=7)
        ax.text(g["at"][0], g["at"][1] + 900, g["name"], fontsize=5.5, ha="center", color="#2A5A3D")
    for o in model.site.get("overhead_lines", []):
        xs, ys = zip(*o["points"])
        ax.plot(xs, ys, color="#8A847A", ls="-.", lw=0.8)
    for o in model.site.get("services", []):
        xs, ys = zip(*o["points"])
        ax.plot(xs, ys, color="#5b6fa8", ls=(0, (4, 2)), lw=0.9, zorder=2)
        ax.text(xs[len(xs) // 2], ys[len(ys) // 2], " " + o["name"], fontsize=4.5, color="#5b6fa8", va="bottom")
    for nm, p in model.site.get("points", {}).items():
        if isinstance(p, dict) and p.get("show"):
            ax.plot(p["at"][0], p["at"][1], marker="D", color="#5b6fa8", ms=4, zorder=8, clip_on=False)
            ax.text(p["at"][0], p["at"][1] + 700, nm, fontsize=4.8, color="#5b6fa8", ha="center", zorder=8)
    g = res["geometry"]
    for k, v in g["zones"].items():
        ax.add_patch(Rectangle((v[0], v[1]), v[2] - v[0], v[3] - v[1], fc="#f3ead8", ec="#b5450a", lw=0.8))
        ax.text(v[0] + 150, v[3] - 150, k, fontsize=4.5, ha="left", va="top", color="#b5450a")
    key, letters = [], iter("abcdefghijklmnopqrstuvwxyz" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    for k, f in g["fixed"].items():
        v = f["rect"]
        ax.add_patch(Rectangle((v[0], v[1]), v[2] - v[0], v[3] - v[1], fc="#e6eeea" if f["moved"] else "#dddddd", ec="#2A5A3D" if f["moved"] else "#888", lw=0.6))
        cx, cy = (v[0] + v[2]) / 2, (v[1] + v[3]) / 2
        if (v[2] - v[0]) >= 420 * len(k) and (v[3] - v[1]) >= 1200:
            ax.text(cx, cy, k, ha="center", va="center", fontsize=4.5)
        else:
            ltr = next(letters, "?")
            key.append(f"{ltr} {k}" + (" (moved)" if f["moved"] else ""))
            ax.text(cx, cy, ltr, ha="center", va="center", fontsize=5, color="#1F1C1A", fontweight="bold", zorder=7,
                    bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="#888", lw=0.4))
    for w_ in g["walls"]:
        ax.plot([w_[0], w_[2]], [w_[1], w_[3]], color="k", lw=2.5)
    order = {k: n + 1 for n, k in enumerate(res.get("install_order") or [])}
    for k, v in g["items"].items():
        bb, pl, up = v["body"], v["plinth"], bool(v["on"])
        now = stage is not None and stage[0] <= order.get(k, 0) <= stage[1]
        if stage is not None and order.get(k, 0) > stage[1]:
            ax.add_patch(Rectangle((bb[0], bb[1]), bb[2] - bb[0], bb[3] - bb[1], fc="none", ec="#bbbbbb", lw=0.5, ls="--"))
            continue
        if (bb[2] - bb[0]) < 330 * (len(k) + 4) and (bb[3] - bb[1]) < 330 * (len(k) + 4):
            ltr = next(letters, "?")
            key.append(f"{ltr} {k}" + (f" ({order[k]})" if k in order else ""))
            ax.add_patch(Rectangle((bb[0], bb[1]), bb[2] - bb[0], bb[3] - bb[1], fc="#9db4a6", ec="#222", lw=0.8, zorder=3))
            ax.text((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2, ltr, ha="center", va="center", fontsize=5, fontweight="bold", zorder=7,
                    bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="#222", lw=0.4))
            continue
        if not up:
            ax.add_patch(Rectangle((pl[0], pl[1]), pl[2] - pl[0], pl[3] - pl[1], fc="none", ec="#999", lw=0.5, ls=":"))
        ax.add_patch(Rectangle((bb[0], bb[1]), bb[2] - bb[0], bb[3] - bb[1], fc="none" if up else ("#e8b48f" if now else "#9db4a6"), ec="#b5450a" if (up or now) else "#222",
                               lw=1.6 if now else 1, hatch="////" if up else None, zorder=5 if up else 3))
        label = k + (f" ({order[k]})" if k in order else "")
        ax.text((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2 + (700 if up else 0), label, ha="center", va="center", fontsize=5.5, zorder=6)
    stands = collections.defaultdict(list)
    for lf in res.get("lifts") or []:
        n_ = order.get(lf["item"], 0)
        if stage is not None and not (stage[0] <= n_ <= stage[1]):
            continue
        stands[tuple(lf["standing"])].append(str(n_))
        if stage is not None:
            bb = g["items"][lf["item"]]["body"]
            ax.plot([lf["standing"][0], (bb[0] + bb[2]) / 2], [lf["standing"][1], (bb[1] + bb[3]) / 2], color="#B5450A", lw=0.7, ls=":", zorder=8)
    for (x, y), nums in stands.items():
        ax.plot(x, y, marker="x", color="#B5450A", ms=6 if stage is not None else 4, zorder=8)
        ax.text(x + 350, y - 350, ",".join(nums), fontsize=5.5 if stage is not None else 4.2, color="#B5450A", ha="left", va="top", zorder=8)
        if stage is not None and model.plot_base:
            bx, by = model.plot_base
            ax.add_patch(Rectangle((x - bx / 2, y - by / 2), bx, by, fc="none", ec="#B5450A", lw=0.6, ls="--", zorder=8))
    n, notes = 0, []
    for r in res["rows"]:
        d = r.get("detail") or {}
        if stage is None and "line" in d and d["worst"] < 3 * max(d["need"], 1):
            n += 1
            x0, y0, x1, y1 = d["line"]
            col = "#2a5a3d" if r["result"] == "PASS" else "#b5450a"
            ax.annotate("", xy=(x0, y0), xytext=(x1, y1), arrowprops=dict(arrowstyle="<->", color=col, lw=0.9))
            ax.text((x0 + x1) / 2, (y0 + y1) / 2, str(n), fontsize=5, color="white", ha="center", va="center", bbox=dict(boxstyle="circle,pad=0.15", fc=col, ec="none"), zorder=9)
            notes.append(f"{n} {r['id']} {d['worst']:,.0f} / {d['need']:,.0f}")
    ax.set_xlim(b[0] - 0.02 * w, b[2] + 0.02 * w)
    ax.set_ylim(b[1] - 0.04 * h, b[3] + 0.04 * h)
    ax.set_aspect("equal")
    ax.axis("off")
    bad = ", ".join(res["must_failed"] + res["feasibility_not_met"])
    ax.set_title(f"{title}   {res['verdict']}{' (' + bad + ')' if bad else ''}   cost {res['cost']['total']:,.0f}   conductor {res['cost']['conductor_t']} t", fontsize=9, loc="left")
    handles = [
        Patch(fc="#9db4a6", ec="#222", label="Placed item (enclosure); bracket = installation order"),
        Patch(fc="none", ec="#999", ls=":", label="Plinth or slab"),
        Patch(fc="none", ec="#b5450a", hatch="////", label="Item on a frame over another"),
        Patch(fc="#dddddd", ec="#888", label="Existing object, as surveyed"),
        Patch(fc="#e6eeea", ec="#2A5A3D", label="Existing object, moved"),
        Patch(fc="#f3ead8", ec="#b5450a", label="Pad or zone"),
        Line2D([], [], color="#888", ls="--", label="Boundary"),
        Line2D([], [], color="k", lw=2.5, label="Wall"),
        Line2D([], [], color="#B5450A", lw=2.5, label="Building opening"),
        Line2D([], [], color="#8A847A", ls="-.", lw=0.8, label="Overhead line"),
        Line2D([], [], color="#5b6fa8", ls=(0, (4, 2)), lw=0.9, marker="D", ms=3, label="Underground service; connection point"),
        Line2D([], [], color="#2A5A3D", marker="^", ls="", label="Gate"),
        Line2D([], [], color="#B5450A", marker="x", ls="", label="Crane standing; numbers = lifts made from it"),
        Line2D([], [], color="#2a5a3d", marker="o", ls="-", lw=0.9, label="Worst pair of a clearance rule (key below)"),
    ]
    fig.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.01, 0.125), ncol=5, fontsize=5.5, frameon=False, handlelength=2.2, columnspacing=1.4)

    def wrap(items, per):
        return "\n".join("    ".join(items[i:i + per]) for i in range(0, len(items), per))
    text = "Objects marked by letter:  " + (wrap(key, 9) or "none")
    if stage is None:
        text += "\nClearances, measured / required (mm):\n" + (wrap(notes, 7) or "none within three times the requirement")
    else:
        text += f"\nBuild at the end of lift {stage[1]}. Orange: set in lifts {stage[0]} to {stage[1]}; dashed: crane outrigger base, and plant not yet set."
    fig.text(0.012, 0.005, text, fontsize=5.5, family="monospace", va="bottom")
    fig.savefig(path)
    plt.close(fig)


def report(res):
    for r in res["rows"]:
        print(f"{r['result']:5s} {r['kind'][:4]:4s} {r['id']:16s} {str(r['measured'])[:120]}")
    print(f"{res['verdict']}   cost {res['cost']['total']:,.0f}   conductor {res['cost']['conductor_t']} t")
    for k, v in res["cost"]["by_kind"].items():
        print(f"   {k:10s} {v['n']:3d} links {v['m']:8.1f} m {v['conductor_t']:7.2f} t {v['cost']:12,.0f}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("evaluate", "search", "links"):
        p = sub.add_parser(c)
        p.add_argument("project")
        p.add_argument("--layout")
        p.add_argument("--search")
        p.add_argument("--method", default="anneal", choices=["anneal", "descent", "sweep"])
        p.add_argument("--iters", type=int, default=300)
        p.add_argument("--seed", type=int, default=1)
        p.add_argument("--plot", action="store_true")
        p.add_argument("--out")
    sub.add_parser("rules")
    a = ap.parse_args(argv)
    if a.cmd == "rules":
        for k, v in RULE_TYPES.items():
            print(f"{k:16s} {v}")
        return 0
    m = Model(a.project)
    if a.cmd == "links":
        L = m.build(load(a.layout or os.path.join(m.dir, m.project["layout"])))
        for x in L.onto or []:
            print(f"{x['multiplicity']:4s} {x['view']:11s} {x['relation']}")
            for p, q in x["pairs"]:
                print(f"       {p} > {q}")
            for b in x["problems"]:
                print(f"     ! {b}")
        return 1 if any(x["problems"] for x in L.onto or []) else 0
    out = a.out or os.path.join(m.dir, m.project.get("out", "out"))
    log = Log(out)
    if a.cmd == "evaluate":
        path = a.layout or os.path.join(m.dir, m.project["layout"])
        lay, name = load(path), os.path.splitext(os.path.basename(path))[0].replace(".layout", "")
        res = m.evaluate(lay)
        tid = log.add(name, lay, res)
    else:
        spec = load(a.search or os.path.join(m.dir, m.project["search"]))
        name = spec.get("name", "best")
        values, lay, res, tid = search(m, spec, log, a.method, a.iters, a.seed)
        json.dump(lay, open(os.path.join(out, name + ".layout.json"), "w"), indent=1)
        json.dump(values, open(os.path.join(out, name + ".variables.json"), "w"), indent=1)
        print(f"best of {log.n} tests: {tid}")
    report(res)
    json.dump(res, open(os.path.join(out, name + ".result.json"), "w"), indent=1, default=str)
    if a.plot or a.cmd == "search":
        plot(m, res, os.path.join(out, name + ".png"), name)
    return 0 if res["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
