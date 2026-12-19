"""Cabling for a generated rack layout: rack placement for short cables, cable trays, media per link, structured
cabling, and checks (TOOLKIT.md section 10).

    from refarch import core, cabling
    layout = core.generate(request, catalogue)
    layout = cabling.optimise(layout, {"rules": rules_from_data_cabling_yaml})

Pure Python and the standard library, no file access, so the builder page can run it in Pyodide beside core.py.
`DEFAULT_RULES` mirrors data/cabling.yaml (the YAML carries the sources; `python3 tools/cabling_demo.py --check-rules`
compares the two). Run as a script for one layout:

    python3 tools/refarch/cabling.py out/<x>/layout.json [--rules data/cabling.yaml] [--structured auto|on|off]

What it does, in order:
  1. Index the cross-rack data links into rack-pair groups (fabric, speed, tier, reach limit).
  2. Placement: permute racks over the slots plan_hall made (rows, aisles, CDUs and busways stay), keeping pods,
     liquid racks in CDU rows within CDU capacity, and an optional row kW limit. Objective, lexicographic as in
     sd-dc/site-placement: links over reach, then sum(L) + w * sum(L^2) / L0 (the quadratic term stands in for the
     longest link), optionally plus a per-media cost. Start from the better of the generated order and a
     constructive placement (most-connected racks on the most central slots, then greedy), then simulated
     annealing (swaps and moves to free slots), then first-improvement descent. Deterministic for a seed.
  3. Trays: tiers stacked above each row (power busway lowest, then copper, then fibre), cross trays at the row ends
     and every N slots joining the rows; every cable routed (row tray, cross tray, row tray) with drops; tray width
     chosen per run from the fill of its fullest segment.
  4. Media per link: the first media in the preference list whose reach covers the routed length.
  5. Structured cabling (auto above the threshold in the rules, or forced): optical links between racks become
     cord - panel - trunk - panel - cord; trunks replace the individual cables in the trays.
  6. Checks: reach, tray fill, bend radius vs fitting radius, tier separation and spacing, clearances, patch panel
     RU, loss budget.
"""
import bisect
import math
import random

U_MM = 44.45
BIG = 1e9

# ---------------------------------------------------------------------------------------------------------- rules
# Mirrors data/cabling.yaml (sources there). Figures marked "assumption" in the YAML are not published values.
# BEGIN DEFAULT_RULES (generated from data/cabling.yaml by tools/cabling_demo.py --write-defaults)
DEFAULT_RULES = {'version': 'sd-dc/cabling-rules@0.1',
 'fabric_tech': {'ib': 'auto',
                 'ew': 'auto',
                 'conv': 'auto',
                 'stor': 'auto',
                 'inband': 'auto',
                 'eth': 'auto',
                 'oob': 'oob',
                 'nvlink': 'nvlink'},
 'default_speed_gbps': {'stor': 400, 'inband': 400, 'conv': 400, 'eth': 400},
 'media_preference': ['dac', 'acc', 'aec', 'aoc', 'mmf', 'smf'],
 'reach_use_frac': 0.9,
 'oob': {'channel_max_m': 100},
 'length': {'service_loop_mm': 500, 'slack': 0.1, 'plinth_mm': 100, 'round_m': 0.1},
 'tiers': {'power': {'type': 'busway', 'z_above_rack_mm': 300, 'depth_mm': 150},
           'copper': {'type': 'wire-basket', 'z_above_rack_mm': 750, 'lateral_from_front_frac': 0.35},
           'fibre': {'type': 'fibre-runner', 'z_above_rack_mm': 1160, 'lateral_from_front_frac': 0.15},
           'cross_every_racks': 8,
           'end_offset_mm': 300},
 'tray_types': {'wire-basket': {'fill_limit_pct': 50,
                                'max_parallel': 4,
                                'load_growth': 0.25,
                                'sizes': [{'width_mm': 102, 'depth_mm': 102, 'fitting_radius_mm': None},
                                          {'width_mm': 152, 'depth_mm': 102, 'fitting_radius_mm': None},
                                          {'width_mm': 203, 'depth_mm': 102, 'fitting_radius_mm': None},
                                          {'width_mm': 305,
                                           'depth_mm': 102,
                                           'fitting_radius_mm': None,
                                           'load_ratings': [[1219, 151.8],
                                                            [1524, 125.0],
                                                            [1829, 111.6],
                                                            [2134, 84.8]]},
                                          {'width_mm': 457, 'depth_mm': 102, 'fitting_radius_mm': None},
                                          {'width_mm': 610, 'depth_mm': 102, 'fitting_radius_mm': None},
                                          {'width_mm': 762, 'depth_mm': 102, 'fitting_radius_mm': None},
                                          {'width_mm': 914, 'depth_mm': 102, 'fitting_radius_mm': None}]},
                'fibre-runner': {'fill_limit_pct': 50,
                                 'max_parallel': 4,
                                 'sizes': [{'name': '2x2',
                                            'width_mm': 51,
                                            'depth_mm': 51,
                                            'area_mm2': 2195,
                                            'fitting_radius_mm': 51},
                                           {'name': '4x4',
                                            'width_mm': 102,
                                            'depth_mm': 102,
                                            'area_mm2': 11354,
                                            'fitting_radius_mm': None},
                                           {'name': '6x4',
                                            'width_mm': 152,
                                            'depth_mm': 102,
                                            'area_mm2': 15354,
                                            'fitting_radius_mm': None},
                                           {'name': '12x4',
                                            'width_mm': 305,
                                            'depth_mm': 102,
                                            'area_mm2': 32900,
                                            'fitting_radius_mm': None},
                                           {'name': '24x4',
                                            'width_mm': 610,
                                            'depth_mm': 102,
                                            'area_mm2': 63613,
                                            'fitting_radius_mm': 76}]}},
 'separation': {'power_data_min_mm': 300, 'tier_clear_min_mm': 300, 'access_above_top_mm': 300},
 'clearances': {'sprinkler_below_deflector_mm': 457, 'containment_roof_mm': 300, 'ceiling_mm': None},
 'structured': {'mode': 'auto',
                'auto': {'any': [{'metric': 'gpus', 'gt': 576}]},
                'patchable_media': ['mmf', 'smf'],
                'convert_aoc': True,
                'fabrics': ['ib', 'ew', 'conv', 'stor', 'inband', 'eth'],
                'mated_pairs_added': 2,
                'loss_per_mated_pair_db': 0.35,
                'fibre_loss_db_per_km': {'smf': 0.4, 'mmf': 3.0},
                'budget_db': {'smf': 3.0, 'mmf': 1.7},
                'trunk_fibres': [96, 144],
                'trunk_od_mm': {'96': 11.9, '144': 12.5},
                'trunk_kg_m': {'96': 0.111, '144': 0.122},
                'trunk_bend_radius_mm': {'96': 59.5, '144': 62.5},
                'link_fibres': 8,
                'panel_ports_per_ru': 72,
                'cord_slack_m': 1.0},
 'objective': {'max_weight': 1.0, 'quadratic_l0_m': 30.0, 'media_cost': None},
 'media': [{'tech': ['ib-xdr'],
            'speeds': [800, 1600],
            'media': 'acc',
            'form': '1.6T/800G OSFP LACC',
            'max_m': 2.5,
            'src': 'nv-interconnect'},
           {'tech': ['ib-xdr'],
            'speeds': [800, 1600],
            'media': 'aec',
            'form': '1.6T OSFP AEC (switch to switch)',
            'max_m': 3,
            'src': 'nv-interconnect'},
           {'tech': ['ib-xdr'],
            'speeds': [800, 1600],
            'media': 'smf',
            'form': 'OSFP 2xDR4 (MMS4A00 / MMS4C1x), MPO-12/APC',
            'max_m': 500,
            'src': 'nv-mms4a00'},
           {'tech': ['ib-ndr', 'eth-100g'],
            'speeds': [400, 800],
            'media': 'dac',
            'form': '800G/400G OSFP passive DAC',
            'max_m': 3,
            'src': 'nv-interconnect'},
           {'tech': ['ib-ndr', 'eth-100g'],
            'speeds': [400, 800],
            'media': 'acc',
            'form': '800G/400G OSFP LACC (MCA4J80)',
            'max_m': 5,
            'src': 'nv-mca4j80'},
           {'tech': ['eth-100g'],
            'speeds': [400, 800],
            'media': 'aec',
            'form': '800G OSFP AEC (Credo SPAN)',
            'max_m': 7.0,
            'src': 'credo-aec'},
           {'tech': ['eth-100g'],
            'speeds': [400, 800],
            'media': 'aoc',
            'form': '800G OSFP AOC (Jabil, 850 nm VCSEL)',
            'max_m': 50,
            'src': 'jabil-aoc'},
           {'tech': ['ib-ndr', 'eth-100g'],
            'speeds': [400, 800],
            'media': 'mmf',
            'form': 'OSFP 2xSR4 (MMA4Z00-NS), OM4',
            'max_m': 50,
            'src': 'nv-mma4z00'},
           {'tech': ['ib-ndr', 'eth-100g'],
            'speeds': [400, 800],
            'media': 'smf',
            'form': 'OSFP 2xDR4 (MMS4X00-NM), MPO-12/APC',
            'max_m': 500,
            'src': 'nv-mms4x00-nm'},
           {'tech': ['eth-200g'],
            'speeds': [800, 1600],
            'media': 'dac',
            'form': 'OSFP 224G passive DAC (TE)',
            'max_m': 1.3,
            'src': 'te-224g'},
           {'tech': ['eth-200g'],
            'speeds': [800, 1600],
            'media': 'acc',
            'form': 'OSFP 224G ACC (TE)',
            'max_m': 2.5,
            'src': 'te-224g'},
           {'tech': ['eth-200g'],
            'speeds': [1600],
            'media': 'smf',
            'form': 'OSFP 2xDR4 1.6T TRO (MMS4B10-XM)',
            'max_m': 500,
            'src': 'nv-mms4b10'},
           {'tech': ['eth-200g'],
            'speeds': [800],
            'media': 'smf',
            'form': '800G DR4 (200G/lane, IEEE 802.3dj 500 m objective)',
            'max_m': 500,
            'src': 'ieee-dj'}],
 'physical': {'dac': {'od_mm': 8.9, 'bend_radius_mm': 89, 'kg_m': None},
              'acc': {'od_mm': 8.9, 'bend_radius_mm': 89, 'kg_m': None},
              'acc@1600': {'od_mm': 11.5, 'bend_radius_mm': 90, 'kg_m': None},
              'acc@800': {'od_mm': 10.0, 'bend_radius_mm': 90, 'kg_m': None},
              'aec': {'od_mm': None, 'bend_radius_mm': None, 'kg_m': 0.08, 'od_fallback': 'dac'},
              'aoc': {'od_mm': 3.0, 'bend_radius_mm': 30, 'kg_m': 0.009},
              'smf': {'od_mm': 3.0, 'bend_radius_mm': 30, 'kg_m': 0.009, 'fibres': 8},
              'mmf': {'od_mm': 3.0, 'bend_radius_mm': 30, 'kg_m': 0.009, 'fibres': 8},
              'cat6a': {'od_mm': 6.22, 'bend_radius_mm': 25, 'kg_m': 0.043},
              'default': {'od_mm': 8.0, 'bend_radius_mm': None, 'kg_m': None}}}
# END DEFAULT_RULES


def _merge(base, over):
    if not isinstance(base, dict) or not isinstance(over, dict):
        return over if over is not None else base
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base.get(k), v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def rules_from(options):
    r = _merge(DEFAULT_RULES, (options or {}).get("rules") or {})
    if (options or {}).get("trays"):
        r["tiers"] = _merge(r["tiers"], options["trays"])
    if (options or {}).get("objective"):
        r["objective"] = _merge(r["objective"], options["objective"])
    return r


# ---------------------------------------------------------------------------------------------------- media table

def _tech(rules, fabric):
    t = (rules.get("_fabric_tech") or {}).get(fabric) or (rules.get("fabric_tech") or {}).get(fabric) or "eth-100g"
    return "eth-100g" if t == "auto" else t


def resolve_tech(rules, layout):
    """fabric -> technology class (ib-xdr, ib-ndr, eth-100g, eth-200g, oob, nvlink); 'auto' reads the fabric's tech
    text in layout.fabric_roles."""
    out = {}
    texts = {}
    for v in (layout.get("fabric_roles") or {}).values():
        texts.setdefault(v.get("fabric"), []).append(v.get("tech") or "")
    fabrics = set(texts) | set(rules.get("fabric_tech") or {}) | {c.get("fabric") for c in layout.get("cables") or []}
    for f in fabrics:
        t = (rules.get("fabric_tech") or {}).get(f, "auto")
        if t == "auto":
            txt = " ".join(texts.get(f, [])).upper()
            if "XDR" in txt:
                t = "ib-xdr"
            elif "NDR" in txt or (f == "ib" and "INFINIBAND" in txt):
                t = "ib-ndr"
            elif "SN6" in txt or "1.6T" in txt or "SPECTRUM-6" in txt:
                t = "eth-200g"
            else:
                t = "ib-xdr" if f == "ib" else "eth-100g"
        out[f] = t
    return out


def _speed(rules, c):
    return c.get("speed_gbps") or (rules.get("default_speed_gbps") or {}).get(c.get("fabric")) or 400


def media_rows(rules, fabric, speed, allowed=None):
    """Media rows for a fabric and speed, in preference order; one row (the longest reach) per media type."""
    tech = _tech(rules, fabric)
    frac = float(rules.get("reach_use_frac") or 1.0)
    best = {}
    for m in rules.get("media") or []:
        if tech not in m.get("tech", [tech]) or speed not in m.get("speeds", [speed]):
            continue
        if allowed is not None and m["media"] not in allowed:
            continue
        cur = best.get(m["media"])
        if cur is None or (m.get("max_m") or 0) > (cur.get("max_m") or 0):
            best[m["media"]] = dict(m, use_m=round((m.get("max_m") or 0) * frac, 3))
    pref = rules.get("media_preference") or []
    return [best[k] for k in pref if k in best] + [v for k, v in best.items() if k not in pref]


def physical(rules, media, speed=None):
    ph = rules.get("physical") or {}
    p = dict(ph.get(f"{media}@{speed}") or ph.get(media) or {})
    fb = p.get("od_fallback")
    if p.get("od_mm") is None and fb:
        p["od_mm"] = (ph.get(fb) or {}).get("od_mm")
    return p


# ------------------------------------------------------------------------------------------------- hall geometry

class Hall:
    """Slots, tray tiers and tray distances for one layout's hall."""

    def __init__(self, layout, rules):
        self.L, self.rules = layout, rules
        h = layout["hall"]
        T = rules["tiers"]
        self.racks = {r["id"]: r for r in layout["racks"]}
        self.rows = h["rows"]
        self.row_by_id = {r["id"]: r for r in self.rows}
        self.plinth = rules["length"]["plinth_mm"]
        self.top = self.plinth + max(r["rack_u"] for r in layout["racks"]) * U_MM
        # slots: one per rack position, in row order
        self.slots = []
        for row in self.rows:
            for rid in row["racks"]:
                p = self.racks[rid]["position"]
                self.slots.append({"id": f"{row['id']}-{p['index']}", "row": row["id"], "index": p["index"],
                                   "x_mm": p["x_mm"], "y_mm": p["y_mm"], "w_mm": p["w_mm"], "d_mm": p["d_mm"],
                                   "front": p["front"], "rot_deg": p["rot_deg"], "pod": p.get("pod") or row.get("pod"),
                                   "cdus": list(row.get("cdus") or [])})
        for s in self.slots:
            s["cx"] = s["x_mm"] + s["w_mm"] / 2
            s["cy"] = s["y_mm"] + s["d_mm"] / 2
        self.tiers = {}
        for t in ("copper", "fibre"):
            spec = T[t]
            self.tiers[t] = {"tier": t, "kind": t, "type": spec["type"], "z_mm": round(self.top + spec["z_above_rack_mm"], 1),
                             "lateral_from_front_frac": spec["lateral_from_front_frac"],
                             "y_by_row": {row["id"]: round(self.tray_y(row, spec["lateral_from_front_frac"]), 1)
                                          for row in self.rows}}
        # cross trays: row ends plus every N slots (rack boundaries of the longest row)
        x0 = min(r["x0"] for r in self.rows)
        x1 = max(r["x1"] for r in self.rows)
        W = self.slots[0]["w_mm"] if self.slots else 600
        off = T.get("end_offset_mm", 300)
        xs = [x0 - off, x1 + off]
        k = int(T.get("cross_every_racks") or 0)
        if k > 0:
            x = x0 + k * W
            while x < x1 - W / 2:
                xs.append(x)
                x += k * W
        self.cross_x = sorted(set(round(v, 1) for v in xs))
        self.x_lo, self.x_hi = self.cross_x[0], self.cross_x[-1]
        self._H = {}

    def tray_y(self, row, frac):
        D = row["y1"] - row["y0"]
        return row["y0"] + frac * D if row["front"] == "N" else row["y1"] - frac * D

    def lateral(self, slot, tier):
        return abs(self.tiers[tier]["y_by_row"][slot["row"]] - slot["cy"])

    def horiz(self, sa, sb, tier):
        """Tray distance between the drop points of two slots on a tier, including the lateral offset from each rack
        centre to the tray (mm), and the cross tray used (None in-row)."""
        key = (sa["id"], sb["id"], tier)
        v = self._H.get(key)
        if v is not None:
            return v
        ya = self.tiers[tier]["y_by_row"][sa["row"]]
        yb = self.tiers[tier]["y_by_row"][sb["row"]]
        lat = self.lateral(sa, tier) + self.lateral(sb, tier)
        if sa["row"] == sb["row"]:
            v = (abs(sa["cx"] - sb["cx"]) + lat, None)
        else:
            best = None
            for c in self.cross_x:
                d = abs(sa["cx"] - c) + abs(c - sb["cx"])
                if best is None or d < best[0] - 1e-6:
                    best = (d, c)
            v = (best[0] + abs(ya - yb) + lat, best[1])
        self._H[key] = v
        self._H[(sb["id"], sa["id"], tier)] = v
        return v

    def dev_z(self, d):
        if d.get("location") == "hall" or not d.get("rack"):
            return None
        u, ru = d.get("u") or 0, d.get("ru") or 0
        if not ru:
            return self.plinth + self.racks[d["rack"]]["rack_u"] * U_MM / 2
        return self.plinth + (u - 1 + ru / 2) * U_MM


# ------------------------------------------------------------------------------------------------- link grouping

def _tier_of_media(media):
    return "copper" if media in ("dac", "acc", "aec", "cat6a", "copper") else "fibre"


def _default_tier(rules, c):
    tech = _tech(rules, c.get("fabric"))
    if tech == "oob" or (c.get("medium") or "").startswith("cat"):
        return "copper"
    return "fibre"


def _is_routable(c, devs):
    if c.get("kind") != "data":
        return False
    a, b = devs.get(c["a"]), devs.get(c["b"])
    return bool(a and b and a.get("rack") and b.get("rack"))


class Groups:
    """Cross-rack data cables grouped by (rack a, rack b, tier, reach limit, media thresholds)."""

    def __init__(self, layout, hall, rules, allowed):
        self.rules = rules
        devs = {d["id"]: d for d in layout["devices"]}
        loop = rules["length"]["service_loop_mm"]
        self.slack = 1 + rules["length"]["slack"]
        cost = (rules.get("objective") or {}).get("media_cost") or None
        g = {}
        self.same_rack = []
        for c in layout["cables"]:
            if not _is_routable(c, devs):
                continue
            a, b = devs[c["a"]], devs[c["b"]]
            if a["rack"] == b["rack"]:
                self.same_rack.append(c)
                continue
            tier = _default_tier(rules, c)
            tz = hall.tiers[tier]["z_mm"]
            const = (tz - hall.dev_z(a)) + (tz - hall.dev_z(b)) + 2 * loop
            rows = media_rows(rules, c["fabric"], _speed(rules, c), (allowed or {}).get(c["fabric"]))
            limit = max([m.get("use_m") or 0 for m in rows] or [BIG / 1000.0]) * 1000.0
            thr = tuple((m["use_m"] * 1000.0, float((cost or {}).get(m["media"], 0))) for m in rows) if cost else ()
            ra, rb = sorted((a["rack"], b["rack"]))
            key = (ra, rb, tier, limit, thr)
            e = g.get(key)
            if e is None:
                e = g[key] = {"a": ra, "b": rb, "tier": tier, "limit": limit, "thr": thr, "cs": []}
            e["cs"].append(const)
        self.groups = []
        for e in g.values():
            cs = sorted(e["cs"])
            e.update(n=len(cs), s1=sum(cs), s2=sum(x * x for x in cs), cs=cs)
            self.groups.append(e)
        self.by_rack = {}
        for i, e in enumerate(self.groups):
            self.by_rack.setdefault(e["a"], []).append(i)
            self.by_rack.setdefault(e["b"], []).append(i)
        self.degree = {r: sum(self.groups[i]["n"] for i in ix) for r, ix in self.by_rack.items()}


# -------------------------------------------------------------------------------------------------- objective

class Objective:
    def __init__(self, groups, hall, rules):
        self.G, self.hall = groups, hall
        o = rules.get("objective") or {}
        self.w = float(o.get("max_weight") or 0)
        self.l0 = float(o.get("quadratic_l0_m") or 30) * 1000.0
        self.k = groups.slack

    def group(self, e, sa, sb):
        """(over, energy, total_mm, max_mm) for one group with its racks at slots sa, sb."""
        H = self.hall.horiz(sa, sb, e["tier"])[0]
        k, n = self.k, e["n"]
        tot = k * (e["s1"] + n * H)
        sq = k * k * (e["s2"] + 2 * H * e["s1"] + n * H * H)
        over = n - bisect.bisect_right(e["cs"], e["limit"] / k - H)
        en = tot + self.w * sq / self.l0
        if e["thr"]:  # cost of the first media (preference order) whose reach covers each cable
            prev = 0
            for lim, cst in e["thr"]:
                within = bisect.bisect_right(e["cs"], lim / k - H)
                en += cst * 1000.0 * (within - prev)
                prev = within
        return over, en, tot, k * (e["cs"][-1] + H)

    def total(self, place):
        """place: rack -> slot. (over, energy, total_mm, max_mm)."""
        O = E = T = M = 0
        for e in self.G.groups:
            o, en, t, m = self.group(e, place[e["a"]], place[e["b"]])
            O += o
            E += en
            T += t
            M = max(M, m)
        return O, E, T, M

    def local(self, place, idx):
        O = E = 0.0
        for i in idx:
            e = self.G.groups[i]
            o, en, _, _ = self.group(e, place[e["a"]], place[e["b"]])
            O += o
            E += en
        return O * BIG + E


# -------------------------------------------------------------------------------------------------- placement

class Placement:
    def __init__(self, layout, hall, groups, rules, opts):
        self.L, self.hall, self.G, self.rules, self.opts = layout, hall, groups, rules, opts
        self.obj = Objective(groups, hall, rules)
        self.slot_by_id = {s["id"]: s for s in hall.slots}
        self.place0 = {}
        for r in layout["racks"]:
            p = r["position"]
            self.place0[r["id"]] = self.slot_by_id[f"{p['row']}-{p['index']}"]
        self.fixed = set(opts.get("fixed") or [])
        # liquid capacity per row (active CDUs x capacity)
        eq = layout.get("equipment") or {}
        red = int(((layout.get("request") or {}).get("hall") or {}).get("cdu_redundancy") or 0)
        self.row_cap = {}
        cdus = {c["id"]: c for c in layout["hall"].get("cdus") or []}
        for row in hall.rows:
            ids = row.get("cdus") or []
            if not ids:
                self.row_cap[row["id"]] = 0.0
                continue
            ce = eq.get(cdus[ids[0]]["equipment"]) or {}
            cap = ((ce.get("capacity") or {}).get("cooling_kw") or (ce.get("cooling") or {}).get("capacity_kw"))
            self.row_cap[row["id"]] = (max(1, len(ids) - red) * cap) if cap else BIG
        self.liq = {r["id"]: float((r.get("totals") or {}).get("to_liquid_kw") or 0) for r in layout["racks"]}
        self.kw = {r["id"]: float((r.get("totals") or {}).get("design_kw") or 0) for r in layout["racks"]}
        self.row_kw_max = opts.get("row_kw_max")
        self.cooling_rows = opts.get("cooling_rows", True)
        self.keep_pods = opts.get("keep_pods", True)

    # -- constraints
    def slot_ok(self, rack, slot):
        if rack in self.fixed and self.place0[rack]["id"] != slot["id"]:
            return False
        if self.keep_pods and (self.place0[rack].get("pod") != slot.get("pod")):
            return False
        if self.cooling_rows and self.liq[rack] > 0 and not slot["cdus"]:
            return False
        return True

    def rows_ok(self, place, rows):
        if not self.cooling_rows and self.row_kw_max is None:
            return True
        liq, kw = {}, {}
        for r, s in place.items():
            if s["row"] in rows:
                liq[s["row"]] = liq.get(s["row"], 0) + self.liq[r]
                kw[s["row"]] = kw.get(s["row"], 0) + self.kw[r]
        for row in rows:
            if self.cooling_rows and liq.get(row, 0) > self.row_cap.get(row, 0) + 1e-6:
                if liq.get(row, 0) > 0:
                    return False
            if self.row_kw_max is not None and kw.get(row, 0) > self.row_kw_max + 1e-6:
                return False
        return True

    def feasible(self, place):
        return all(self.slot_ok(r, s) for r, s in place.items()) and self.rows_ok(place, {s["row"] for s in self.hall.slots})

    # -- starts
    def constructive(self):
        hall, G = self.hall, self.G
        slots = hall.slots
        cent = {s["id"]: sum(hall.horiz(s, t, "fibre")[0] for t in slots) for s in slots}
        order = sorted(self.place0, key=lambda r: (r not in self.fixed, -G.degree.get(r, 0), r))
        place, used = {}, set()
        for r in order:
            if r in self.fixed:
                place[r] = self.place0[r]
                used.add(place[r]["id"])
        for r in order:
            if r in place:
                continue
            best = None
            for s in slots:
                if s["id"] in used or not self.slot_ok(r, s):
                    continue
                trial = dict(place)
                trial[r] = s
                if not self.rows_ok(trial, {s["row"]}):
                    continue
                cost = 0.0
                for i in G.by_rack.get(r, []):
                    e = G.groups[i]
                    other = e["b"] if e["a"] == r else e["a"]
                    if other in place:
                        cost += self.obj.local(trial, [i])
                key = (cost, cent[s["id"]], s["id"])
                if best is None or key < best[0]:
                    best = (key, s)
            if best is None:
                return None
            place[r] = best[1]
            used.add(best[1]["id"])
        return place if self.feasible(place) else None

    # -- search
    def run(self):
        o = self.opts
        method = o.get("method", "anneal")
        rnd = random.Random(o.get("seed", 1))
        racks = sorted(self.place0)
        p0 = dict(self.place0)
        before = self.obj.total(p0)
        starts = [("generated order", p0)]
        if method in ("anneal", "constructive"):
            pc = self.constructive()
            if pc:
                starts.append(("constructive", pc))
        scored = sorted(((self.obj.total(p)[0] * BIG + self.obj.total(p)[1], i, name, p)
                         for i, (name, p) in enumerate(starts)), key=lambda t: (t[0], t[1]))
        _, _, start_name, place = scored[0]
        place = dict(place)
        movable = [r for r in racks if r not in self.fixed]
        free = [s for s in self.hall.slots if s["id"] not in {p["id"] for p in place.values()}]
        iters = o.get("iters")
        if iters is None:
            iters = min(30000, 200 * len(racks))
        accepted = 0

        def delta_swap(r, s):
            idx = set(self.G.by_rack.get(r, [])) | set(self.G.by_rack.get(s, []))
            old = self.obj.local(place, idx)
            place[r], place[s] = place[s], place[r]
            new = self.obj.local(place, idx)
            place[r], place[s] = place[s], place[r]
            return new - old

        def can_swap(r, s):
            if not (self.slot_ok(r, place[s]) and self.slot_ok(s, place[r])):
                return False
            if place[r]["row"] == place[s]["row"]:
                return True
            place[r], place[s] = place[s], place[r]
            ok = self.rows_ok(place, {place[r]["row"], place[s]["row"]})
            place[r], place[s] = place[s], place[r]
            return ok

        def delta_move(r, slot):
            idx = set(self.G.by_rack.get(r, []))
            old = self.obj.local(place, idx)
            keep = place[r]
            place[r] = slot
            new = self.obj.local(place, idx)
            place[r] = keep
            return new - old

        def can_move(r, slot):
            if not self.slot_ok(r, slot):
                return False
            keep = place[r]
            place[r] = slot
            ok = self.rows_ok(place, {keep["row"], slot["row"]})
            place[r] = keep
            return ok

        if method == "anneal" and len(movable) > 1 and iters > 0:
            # temperature from the mean size of random swap deltas
            samp = []
            for _ in range(min(200, iters)):
                r, s = rnd.sample(movable, 2)
                d = delta_swap(r, s)
                if d < BIG / 2:
                    samp.append(abs(d))
            t0 = (sum(samp) / len(samp)) if samp else 1.0
            t0 = max(t0, 1.0) * float(o.get("temperature", 0.5))
            for n in range(iters):
                t = max(t0 * (1 - n / iters), 1e-9)
                if free and rnd.random() < 0.2:
                    r = rnd.choice(movable)
                    j = rnd.randrange(len(free))
                    slot = free[j]
                    if not can_move(r, slot):
                        continue
                    d = delta_move(r, slot)
                    if d <= 0 or rnd.random() < math.exp(-d / t):
                        free[j] = place[r]
                        place[r] = slot
                        accepted += 1
                    continue
                r, s = rnd.sample(movable, 2)
                if place[r]["id"] == place[s]["id"] or not can_swap(r, s):
                    continue
                d = delta_swap(r, s)
                if d <= 0 or rnd.random() < math.exp(-d / t):
                    place[r], place[s] = place[s], place[r]
                    accepted += 1
        # descent: first improvement over every pair, then moves to free slots
        passes = 0
        improved = method != "none"
        while improved and passes < int(o.get("descent_passes", 20)):
            improved = False
            passes += 1
            for i, r in enumerate(movable):
                for s in movable[i + 1:]:
                    if self.G.by_rack.get(r) is None and self.G.by_rack.get(s) is None:
                        continue
                    if place[r]["id"] == place[s]["id"] or not can_swap(r, s):
                        continue
                    if delta_swap(r, s) < -1e-6:
                        place[r], place[s] = place[s], place[r]
                        improved = True
                for j, slot in enumerate(free):
                    if can_move(r, slot) and delta_move(r, slot) < -1e-6:
                        free[j] = place[r]
                        place[r] = slot
                        improved = True
        if method == "none":
            place = dict(p0)
        after = self.obj.total(place)
        # never worse than the generated order
        if (after[0], after[1]) > (before[0], before[1]):
            place, after, start_name = dict(p0), before, "generated order (search did not improve)"
        return place, {"before": before, "after": after, "start": start_name, "iters": iters, "accepted": accepted,
                       "descent_passes": passes}


def apply_placement(layout, hall, place):
    """Rewrite racks[].position, hall.rows[].racks and re-point busway feeds and CDU pipes of moved racks."""
    moved = []
    for r in layout["racks"]:
        s = place[r["id"]]
        p = r["position"]
        if (p["row"], p["index"]) != (s["row"], s["index"]):
            moved.append({"rack": r["id"], "from": {"row": p["row"], "index": p["index"]},
                          "to": {"row": s["row"], "index": s["index"]}})
        r["position"] = dict(p, row=s["row"], index=s["index"], x_mm=s["x_mm"], y_mm=s["y_mm"], w_mm=s["w_mm"],
                             d_mm=s["d_mm"], rot_deg=s["rot_deg"], front=s["front"], pod=s.get("pod"), slot=s["id"])
    for row in layout["hall"]["rows"]:
        row["racks"] = [r["id"] for r in sorted((r for r in layout["racks"] if r["position"]["row"] == row["id"]),
                                                key=lambda r: r["position"]["index"])]
    # busway and CDU re-pointing for racks that changed row
    devs = {d["id"]: d for d in layout["devices"]}
    rack_row = {r["id"]: r["position"]["row"] for r in layout["racks"]}
    bw = {(b["row"], b["side"]): b["id"] for b in layout["hall"].get("busways") or []}
    row_cdus = {row["id"]: list(row.get("cdus") or []) for row in layout["hall"]["rows"]}
    red = int(((layout.get("request") or {}).get("hall") or {}).get("cdu_redundancy") or 0)
    for row in layout["hall"]["rows"]:
        ids = row_cdus[row["id"]]
        active = ids[: max(1, len(ids) - red)] if ids else []
        for j, rid in enumerate(row["racks"]):
            if active:
                row.setdefault("_cdu", {})[rid] = active[j * len(active) // len(row["racks"])]
    for c in layout["cables"]:
        a, b = devs.get(c["a"]), devs.get(c["b"])
        if not a or not b:
            continue
        for x, y, end in ((a, b, "b"), (b, a, "a")):
            if not x.get("rack") or y.get("location") != "hall":
                continue
            row = rack_row[x["rack"]]
            if y.get("role") == "busway" and y.get("row") != row:
                nb = bw.get((row, y.get("side") or c.get("side")))
                if nb:
                    c[end] = nb
            elif y.get("role") == "cdu" and y.get("row") != row:
                hr = next(r for r in layout["hall"]["rows"] if r["id"] == row)
                nc = (hr.get("_cdu") or {}).get(x["rack"])
                if nc:
                    c[end] = nc
    for row in layout["hall"]["rows"]:
        row.pop("_cdu", None)
    return moved


def _pipe_lengths(layout, hall, rules):
    """Re-measure cables between a rack and a hall device (CDU pipes, busway feeds) with core's rule."""
    devs = {d["id"]: d for d in layout["devices"]}
    cdus = {c["id"]: c for c in layout["hall"].get("cdus") or []}
    loop, k = rules["length"]["service_loop_mm"], 1 + rules["length"]["slack"]
    tray_core = (((layout.get("request") or {}).get("hall") or {}).get("tray_above_rack_mm") or 300)
    for c in layout["cables"]:
        a, b = devs.get(c["a"]), devs.get(c["b"])
        if not a or not b:
            continue
        rk, hd = (a, b) if a.get("rack") else (b, a)
        if not rk.get("rack") or hd.get("location") != "hall":
            continue
        rack = hall.racks[rk["rack"]]
        top = hall.plinth + rack["rack_u"] * U_MM + tray_core
        z = hall.dev_z(rk)
        if hd.get("role") == "busway":
            L = top - z + loop
        elif hd["id"] in cdus:
            cd = cdus[hd["id"]]
            p = rack["position"]
            dx = abs(p["x_mm"] + p["w_mm"] / 2 - (cd["x_mm"] + cd["w_mm"] / 2))
            dy = abs(p["y_mm"] + p["d_mm"] / 2 - (cd["y_mm"] + cd["d_mm"] / 2))
            L = ((top - z) + dx + dy + (top - hall.plinth) + 2 * loop) * k
        else:
            continue
        c["length_m"] = _round_up(L / 1000.0, rules["length"]["round_m"])


def _round_up(m, step):
    return round(math.ceil(m / step - 1e-9) * step, 3)


# --------------------------------------------------------------------------------------------------- routing

class Router:
    """Routes cables over the tray graph and accumulates fill per segment."""

    def __init__(self, layout, hall, rules):
        self.L, self.hall, self.rules = layout, hall, rules
        self.seg = {}          # id -> segment dict
        self.x_stations = {}   # tier,row -> sorted xs
        for t in hall.tiers:
            for row in hall.rows:
                xs = set(hall.cross_x)
                for s in hall.slots:
                    if s["row"] == row["id"]:
                        xs.add(round(s["cx"], 1))
                self.x_stations[(t, row["id"])] = sorted(xs)
        self.row_order = [r["id"] for r in hall.rows]

    def _sid_row(self, tier, row, x0, x1):
        return f"{tier}:{row}:{x0:.0f}-{x1:.0f}"

    def _seg(self, sid, tier, run, row, x0, y0, x1, y1):
        s = self.seg.get(sid)
        if s is None:
            s = self.seg[sid] = {"id": sid, "tier": tier, "run": run, "row": row, "x0": x0, "y0": y0, "x1": x1,
                                 "y1": y1, "n": 0, "area_mm2": 0.0, "kg_m": 0.0, "by_fabric": {}, "cables": []}
        return s

    def path(self, tier, sa, sb):
        """Segment ids from slot a's drop to slot b's drop."""
        hall = self.hall
        out = []
        if sa["row"] == sb["row"]:
            out += self._along(tier, sa["row"], sa["cx"], sb["cx"])
            return out
        _, c = hall.horiz(sa, sb, tier)
        out += self._along(tier, sa["row"], sa["cx"], c)
        out += self._cross(tier, c, sa["row"], sb["row"])
        out += self._along(tier, sb["row"], c, sb["cx"])
        return out

    def _along(self, tier, row, xa, xb):
        xs = self.x_stations[(tier, row)]
        y = self.hall.tiers[tier]["y_by_row"][row]
        lo, hi = min(xa, xb), max(xa, xb)
        ids = []
        for i in range(len(xs) - 1):
            x0, x1 = xs[i], xs[i + 1]
            if x0 >= lo - 0.05 and x1 <= hi + 0.05:
                sid = self._sid_row(tier, row, x0, x1)
                self._seg(sid, tier, "row", row, x0, y, x1, y)
                ids.append(sid)
        return ids if xa <= xb else ids[::-1]

    def _cross(self, tier, x, ra, rb):
        ys = self.hall.tiers[tier]["y_by_row"]
        ia, ib = self.row_order.index(ra), self.row_order.index(rb)
        step = 1 if ib > ia else -1
        ids = []
        for i in range(ia, ib, step):
            r0, r1 = self.row_order[i], self.row_order[i + step]
            a, b = sorted((r0, r1), key=self.row_order.index)
            sid = f"{tier}:X{x:.0f}:{a}-{b}"
            self._seg(sid, tier, "cross", None, x, ys[a], x, ys[b])
            ids.append(sid)
        return ids

    def add(self, sids, item_id, fabric, od_mm, kg_m, count=1):
        """kg_m None = weight not published: counted in kg_unknown, not in kg_m."""
        area = math.pi / 4 * od_mm * od_mm * count
        for sid in sids:
            s = self.seg[sid]
            s["n"] += count
            s["area_mm2"] += area
            if kg_m is None:
                s["kg_unknown"] = s.get("kg_unknown", 0) + count
            else:
                s["kg_m"] += kg_m * count
            s["by_fabric"][fabric] = s["by_fabric"].get(fabric, 0) + count
            s["cables"].append(item_id)


# ---------------------------------------------------------------------------------------------------- media

def choose_media(rules, fabric, speed, length_m, allowed=None, structured=False):
    rows = media_rows(rules, fabric, speed, allowed)
    if structured:
        st = rules["structured"]
        rows = [m for m in rows if m["media"] in st["patchable_media"]] or rows
    for m in rows:
        if (m.get("use_m") or 0) >= length_m - 1e-9:
            return m, False
    if rows:
        return max(rows, key=lambda m: m.get("use_m") or 0), True
    return None, False


def _tray_choice(rules, ttype, need_area):
    """Smallest catalogue size whose usable area x fill limit covers the cables; side-by-side trays of the largest
    size when none does. Returns (size dict, parallel, fill limit)."""
    tt = rules["tray_types"][ttype]
    lim = tt["fill_limit_pct"] / 100.0
    sizes = tt["sizes"]

    def area(z):
        return z.get("area_mm2") or z["width_mm"] * z["depth_mm"]
    for z in sizes:
        if area(z) * lim >= need_area:
            return z, 1, lim
    big = sizes[-1]
    return big, int(math.ceil(need_area / (area(big) * lim))), lim


# ---------------------------------------------------------------------------------------------------- main call

def _metrics(lengths):
    return {"n": len(lengths), "total_m": round(sum(lengths), 1), "max_m": round(max(lengths), 1) if lengths else 0.0}


def _structured_decision(rules, layout, mode, routed_max_m):
    st = rules["structured"]
    if mode in ("on", True):
        return True, "forced on (request)", None
    if mode in ("off", False):
        return False, "forced off (request)", None
    racks = len(layout["racks"])
    su = (layout.get("sizing") or {}).get("su") or 0
    gpus = (layout.get("totals") or {}).get("gpus") or 0
    vals = {"racks": racks, "su": su, "gpus": gpus, "max_link_m": routed_max_m,
            "nodes": (layout.get("sizing") or {}).get("nodes") or 0}
    for r in (st.get("auto") or {}).get("any") or []:
        v = vals.get(r["metric"])
        if v is not None and v > r["gt"]:
            return True, f"auto: {r['metric']} {v:g} > {r['gt']:g}", {"rule": r, "value": v}
    return False, "auto: below every threshold (" + ", ".join(
        f"{r['metric']} {vals.get(r['metric'], 0):g} <= {r['gt']:g}" for r in (st.get("auto") or {}).get("any") or []) + ")", None


def optimise(layout, options=None):
    """Optimise rack placement for cabling, lay trays, route every cable, choose media, apply structured cabling
    when required and run the checks. Returns the same layout dict with the section 10 fields added."""
    options = options or {}
    rules = rules_from(options)
    rules["_fabric_tech"] = resolve_tech(rules, layout)
    popt = dict({"enabled": True, "method": "anneal", "seed": 1}, **(options.get("placement") or {}))
    allowed = options.get("media") or None
    hall = Hall(layout, rules)
    groups = Groups(layout, hall, rules, allowed)
    pl = Placement(layout, hall, groups, rules, popt if popt.get("enabled", True) else dict(popt, method="none"))
    order_before = {r["id"]: f"{r['position']['row']}-{r['position']['index']}" for r in layout["racks"]}
    place, info = pl.run()
    moved = apply_placement(layout, hall, place)
    hall = Hall(layout, rules)  # slots unchanged; racks re-read
    _pipe_lengths(layout, hall, rules)
    res = route_and_check(layout, hall, rules, options, allowed)
    ob = info["before"]
    oa = info["after"]
    layout["placement"] = {
        "objective": (f"lexicographic: data links over reach, then sum(L) + {pl.obj.w:g} x sum(L^2) / "
                      f"{pl.obj.l0 / 1000:g} m over cross-rack data links (L = routed length on the tier the link "
                      f"uses before media choice)" + ("; plus media cost" if (rules.get("objective") or {}).get(
                          "media_cost") else "")),
        "method": popt.get("method") if popt.get("enabled", True) else "none",
        "seed": popt.get("seed", 1), "iters": info["iters"], "accepted": info["accepted"], "start": info["start"],
        "before": {"total_m": round(ob[2] / 1000, 1), "max_m": round(ob[3] / 1000, 1), "over_reach": int(ob[0]),
                   "energy": round(ob[1] / 1000, 1), "order": order_before},
        "after": {"total_m": round(oa[2] / 1000, 1), "max_m": round(oa[3] / 1000, 1), "over_reach": int(oa[0]),
                  "energy": round(oa[1] / 1000, 1),
                  "order": {r["id"]: r["position"].get("slot") for r in layout["racks"]}},
        "moved": moved,
        "constraints": [c for c in (
            "racks stay in their pod" if pl.keep_pods else None,
            "racks with liquid load only in rows with CDUs, row liquid kW within active CDU capacity" if pl.cooling_rows else None,
            f"row design kW <= {pl.row_kw_max}" if pl.row_kw_max is not None else None,
            f"fixed: {sorted(pl.fixed)}" if pl.fixed else None) if c],
        "basis": ("totals here are before media choice and structured cabling, with unrounded lengths; "
                  "layout.cabling has the routed, rounded figures"),
    }
    return layout


def route_and_check(layout, hall, rules, options, allowed):
    layout.pop("structured", None)
    devs = {d["id"]: d for d in layout["devices"]}
    loop = rules["length"]["service_loop_mm"]
    k = 1 + rules["length"]["slack"]
    rstep = rules["length"]["round_m"]
    st = rules["structured"]
    router = Router(layout, hall, rules)
    slot = {r["id"]: next(s for s in hall.slots if s["id"] == r["position"].get("slot", f"{r['position']['row']}-{r['position']['index']}"))
            for r in layout["racks"]}
    checks = []
    # pass 1: lengths on the default tier, media choice, then the final tier
    data = []
    for c in layout["cables"]:
        if c.get("length_m_direct") is None and "length_m" in c:
            c["length_m_direct"] = c.get("length_m")
        if c.get("kind") == "nvlink":
            c.update(media="nvlink-copper", route=[], tier=None)
            a, b = devs.get(c["a"]), devs.get(c["b"])
            if a and b and a.get("rack") != b.get("rack"):
                checks.append({"check": "nvlink in rack", "status": "FAIL", "detail": f"{c['id']} spans racks"})
            continue
        if c.get("kind") == "power":
            c.setdefault("media", "power")
            continue
        if c.get("kind") == "pipe":
            c.setdefault("media", "pipe")
            continue
        if not _is_routable(c, devs):
            continue
        data.append(c)

    def measure(c, tier):
        a, b = devs[c["a"]], devs[c["b"]]
        if a["rack"] == b["rack"]:
            L = (abs(hall.dev_z(a) - hall.dev_z(b)) + 2 * loop) * k
            return _round_up(L / 1000.0, rstep), []
        sa, sb = slot[a["rack"]], slot[b["rack"]]
        tz = hall.tiers[tier]["z_mm"]
        H = hall.horiz(sa, sb, tier)[0]
        L = ((tz - hall.dev_z(a)) + H + (tz - hall.dev_z(b)) + 2 * loop) * k
        return _round_up(L / 1000.0, rstep), (sa, sb)

    for c in data:
        tier = _default_tier(rules, c)
        L, ends = measure(c, tier)
        if _tech(rules, c["fabric"]) == "oob":
            m = {"media": "cat6a", "form": "Cat6A U/UTP", "max_m": (rules.get("oob") or {}).get("channel_max_m", 100)}
            over = L > m["max_m"]
        else:
            m, over = choose_media(rules, c["fabric"], _speed(rules, c), L, (allowed or {}).get(c["fabric"]))
        if m and _tier_of_media(m["media"]) != tier and ends:
            tier = _tier_of_media(m["media"])
            L, ends = measure(c, tier)
            if _tech(rules, c["fabric"]) != "oob":
                m2, over = choose_media(rules, c["fabric"], _speed(rules, c), L, (allowed or {}).get(c["fabric"]))
                m = m2 or m
        c["_m"], c["_over"], c["_tier"], c["_ends"], c["length_m"] = m, over, tier, ends, L
    routed_max = max([c["length_m"] for c in data if c["_ends"]] or [0])
    on, reason, thr = _structured_decision(rules, layout, options.get("structured", st.get("mode", "auto")), routed_max)
    # structured: re-choose patchable media for optical cross-rack links in structured fabrics
    trunks = {}
    if on:
        for c in data:
            m = c["_m"]
            if not c["_ends"] or c["fabric"] not in st["fabrics"] or not m:
                continue
            if m["media"] in ("dac", "acc", "aec"):
                continue
            if m["media"] == "aoc" and not st.get("convert_aoc", True):
                continue
            m2, over = choose_media(rules, c["fabric"], _speed(rules, c), c["length_m"], (allowed or {}).get(c["fabric"]),
                                    structured=True)
            if m2 and m2["media"] in st["patchable_media"]:
                c["_m"], c["_over"], c["_tier"] = m2, over, "fibre"
                key = tuple(sorted((devs[c["a"]]["rack"], devs[c["b"]]["rack"])))
                trunks.setdefault(key, []).append(c)
    # route, write fields
    ph_cache = {}
    for c in data:
        m = c.pop("_m")
        over = c.pop("_over")
        tier = c.pop("_tier")
        ends = c.pop("_ends")
        c["media"] = m["media"] if m else None
        c["media_form"] = m.get("form") if m else None
        c["reach_m"] = m.get("max_m") if m else None
        c["over_reach"] = bool(over)
        c["tier"] = tier if ends else None
        if ends:
            c["route"] = router.path(tier, ends[0], ends[1])
        else:
            c["route"] = []
        c.pop("structured", None)
    if on:
        _structured(layout, hall, rules, router, trunks, devs, slot)
    # fill: individual cables (not those carried by trunks)
    for c in data:
        if not c["route"] or c.get("structured"):
            continue
        key = (c["media"], _speed(rules, c))
        ph = ph_cache.get(key)
        if ph is None:
            ph = ph_cache[key] = physical(rules, c["media"], _speed(rules, c)) or physical(rules, "default")
        router.add(c["route"], c["id"], c["fabric"], ph.get("od_mm") or 8.0, ph.get("kg_m"))
    trays = _trays(layout, hall, rules, router)
    # summary
    lens = [c["length_m"] for c in data if c["length_m"] is not None]
    mix, byf = {}, {}
    for c in data:
        mix[c["media"] or "none"] = mix.get(c["media"] or "none", 0) + 1
        f = byf.setdefault(c["fabric"], {"n": 0, "total_m": 0.0, "max_m": 0.0, "media": {}})
        f["n"] += 1
        f["total_m"] += c["length_m"]
        f["max_m"] = max(f["max_m"], c["length_m"])
        f["media"][c["media"] or "none"] = f["media"].get(c["media"] or "none", 0) + 1
    for f in byf.values():
        f["total_m"] = round(f["total_m"], 1)
    over_n = sum(1 for c in data if c.get("over_reach"))
    checks += _checks(layout, hall, rules, data, trays, over_n)
    lr = rules["length"]
    layout["cabling"] = {
        "rules_version": rules.get("version"),
        "length_rule": (f"data cable between racks: rise from the device to its tier's tray (underside "
                        f"{rules['tiers']['copper']['z_above_rack_mm']:g} mm copper / "
                        f"{rules['tiers']['fibre']['z_above_rack_mm']:g} mm fibre above the tallest rack top), along "
                        f"the row tray to a cross tray (row ends and every {rules['tiers']['cross_every_racks']} "
                        f"slots), across to the far row tray, along it, lateral offset rack centre to tray at each "
                        f"end, fall to the device, plus {lr['service_loop_mm']:g} mm service loop per end, x (1 + "
                        f"{lr['slack']:g}) slack, rounded up to {lr['round_m']:g} m; same rack: vertical distance + "
                        f"2 loops, x slack"),
        "media_mix": dict(sorted(mix.items())),
        "by_fabric": byf,
        "total_m": round(sum(lens), 1), "max_m": round(max(lens), 1) if lens else 0.0,
        "over_reach": over_n,
        "structured": on,
        "trays": {},
        "checks": checks,
    }
    for t in trays:
        if t["kind"] == "power":
            continue
        e = layout["cabling"]["trays"].setdefault(t["tier"], {"type": t["type"], "width_mm": 0, "parallel": 0,
                                                              "max_fill_pct": 0.0, "runs": 0})
        e["width_mm"] = max(e["width_mm"], t["width_mm"])
        e["parallel"] = max(e["parallel"], t["parallel"])
        e["max_fill_pct"] = max(e["max_fill_pct"], t["fill_pct"])
        e["runs"] += 1
    layout["trays"] = trays
    layout["tray_tiers"] = [dict(hall.tiers[t]) for t in ("copper", "fibre")] + [
        {"tier": "power", "kind": "power", "type": "busway",
         "z_mm": round(hall.top + rules["tiers"]["power"]["z_above_rack_mm"], 1),
         "note": "busway plan position from hall.busways"}]
    if not on:
        layout["structured"] = {"mode": "point-to-point", "reason": reason, "threshold": thr, "trunks": [],
                                "panels": [], "loss": None}
    else:
        layout["structured"]["reason"] = reason
        layout["structured"]["threshold"] = thr
    layout.setdefault("checks", [])
    layout["checks"] = [c for c in layout["checks"] if not str(c.get("check", "")).startswith("cabling:")]
    layout["checks"] += [dict(c, check="cabling: " + c["check"]) for c in checks]
    # totals per fabric
    if isinstance(layout.get("totals"), dict):
        tl = {}
        for c in layout["cables"]:
            tl[c["fabric"]] = tl.get(c["fabric"], 0) + (c.get("length_m") or 0)
        layout["totals"]["cable_length_m"] = {kk: round(v, 1) for kk, v in tl.items()}
    return layout


def _structured(layout, hall, rules, router, trunks, devs, slot):
    st = rules["structured"]
    loop = rules["length"]["service_loop_mm"]
    k = 1 + rules["length"]["slack"]
    rstep = rules["length"]["round_m"]
    sizes = sorted(st["trunk_fibres"])
    out_trunks, panel_f = [], {}
    worst = (0.0, None, None)

    def panel_z(rack_id):
        r = hall.racks[rack_id]
        ps = [s for s in r.get("slots") or [] if s.get("role") == "patch"]
        u = ps[0]["u"] if ps else r["rack_u"]
        return hall.plinth + (u - 0.5) * U_MM

    for n, ((ra, rb), cs) in enumerate(sorted(trunks.items())):
        fibres = 0
        for c in cs:
            fibres += physical(rules, c["media"], _speed(rules, c)).get("fibres") or st["link_fibres"]
        sa, sb = slot[ra], slot[rb]
        tz = hall.tiers["fibre"]["z_mm"]
        H = hall.horiz(sa, sb, "fibre")[0]
        length = _round_up(((tz - panel_z(ra)) + H + (tz - panel_z(rb)) + 2 * loop) * k / 1000.0, rstep)
        route = router.path("fibre", sa, sb)
        # split into trunks of catalogue sizes
        left, parts = fibres, []
        while left > 0:
            size = next((s for s in sizes if s >= left), sizes[-1])
            parts.append(size)
            left -= size
        for j, size in enumerate(parts):
            tid = f"TRK-{n + 1:04d}" + (f".{j + 1}" if len(parts) > 1 else "")
            od = float(st["trunk_od_mm"][str(size)])
            kg = float(st["trunk_kg_m"][str(size)])
            router.add(route, tid, cs[0]["fabric"], od, kg)
            out_trunks.append({"id": tid, "a_rack": ra, "b_rack": rb, "fibres": size, "od_mm": od,
                               "bend_radius_mm": (st.get("trunk_bend_radius_mm") or {}).get(str(size)),
                               "connector": "MPO (multi-fibre)", "length_m": length, "route": route,
                               "cables": [c["id"] for c in cs] if j == 0 else []})
        for r in (ra, rb):
            panel_f[r] = panel_f.get(r, 0) + fibres
        for c in cs:
            a, b = devs[c["a"]], devs[c["b"]]
            ca = _round_up((abs(panel_z(a["rack"]) - hall.dev_z(a)) + loop) * k / 1000.0 + st["cord_slack_m"], rstep)
            cb = _round_up((abs(panel_z(b["rack"]) - hall.dev_z(b)) + loop) * k / 1000.0 + st["cord_slack_m"], rstep)
            total_m = length + ca + cb
            fl = (st["fibre_loss_db_per_km"].get(c["media"]) or 0.4) * total_m / 1000.0
            pairs = int(st["mated_pairs_added"])
            loss = round(fl + pairs * st["loss_per_mated_pair_db"], 2)
            budget = st["budget_db"].get(c["media"])
            c["structured"] = {"trunk": f"TRK-{n + 1:04d}", "panel_a": f"{a['rack']}-PP", "panel_b": f"{b['rack']}-PP",
                               "cord_a_m": ca, "cord_b_m": cb, "trunk_m": length, "mated_pairs": pairs,
                               "loss_db": loss, "budget_db": budget}
            c["length_m"] = round(total_m, 1)
            c["over_reach"] = bool(c.get("over_reach") or (c.get("reach_m") and total_m > c["reach_m"]))
            if loss > worst[0]:
                worst = (loss, c["id"], budget)
    panels = []
    for r in sorted(panel_f):
        rack = hall.racks[r]
        f = panel_f[r]
        ports = len([1 for cs in trunks.values() for c in cs
                     if r in (devs[c["a"]]["rack"], devs[c["b"]]["rack"])])
        need = int(math.ceil(ports / float(st["panel_ports_per_ru"])))
        have = sum(s["ru"] for s in rack.get("slots") or [] if s.get("role") == "patch")
        free = (rack.get("totals") or {}).get("u_free", 0) + (rack.get("totals") or {}).get("u_blank_fill", 0)
        panels.append({"rack": r, "ports": ports, "fibres": f,
                       "ru_needed": need, "ru_patch_existing": have, "ru_free": free, "ok": need <= have + free})
    cords = sum(c["structured"]["cord_a_m"] + c["structured"]["cord_b_m"] for cs in trunks.values() for c in cs)
    layout["structured"] = {"mode": "structured", "trunks": out_trunks, "panels": panels,
                            "trunk_m_total": round(sum(t["length_m"] for t in out_trunks), 1),
                            "cord_m_total": round(cords, 1), "links": sum(len(cs) for cs in trunks.values()),
                            "loss": {"budget_db": worst[2], "worst_db": worst[0], "worst_cable": worst[1],
                                     "basis": (f"fibre loss x total length + {st['mated_pairs_added']} added mated "
                                               f"pairs x {st['loss_per_mated_pair_db']} dB")},
                            "path": "port -> cord -> rack panel -> trunk (fibre tier) -> rack panel -> cord -> port"}


def _span(rules, ttype, size, kg_m):
    """Longest published support span whose rated load covers the cable load plus growth (ported from sd-dc
    trays/tray.py choose_span); None when the size has no published ratings."""
    lr = size.get("load_ratings")
    if not lr:
        return None
    need = kg_m * (1 + float(rules["tray_types"][ttype].get("load_growth") or 0))
    ok = [sp for sp, r in lr if r >= need]
    return max(ok) if ok else 0


def _trays(layout, hall, rules, router):
    trays = []
    T = rules["tiers"]
    runs = {}
    for s in router.seg.values():
        key = (s["tier"], s["run"], s["row"] if s["run"] == "row" else s["x0"])
        runs.setdefault(key, []).append(s)
    for (tier, run, ref), segs in sorted(runs.items(), key=lambda kv: (kv[0][0], kv[0][1], str(kv[0][2]))):
        ttype = T[tier]["type"]
        need = max(s["area_mm2"] for s in segs)
        size, par, lim = _tray_choice(rules, ttype, need)
        w, depth = size["width_mm"], size["depth_mm"]
        cap = (size.get("area_mm2") or w * depth) * par
        if run == "row":
            segs.sort(key=lambda s: s["x0"])
            y = segs[0]["y0"]
            path = [[hall.x_lo, y], [hall.x_hi, y]]  # the tray runs the full row; segments list where cables are
            tid = f"T-{tier[0].upper()}-{ref}"
        else:
            segs.sort(key=lambda s: min(s["y0"], s["y1"]))
            ys = list(hall.tiers[tier]["y_by_row"].values())
            path = [[ref, min(ys)], [ref, max(ys)]]
            tid = f"T-{tier[0].upper()}-X{ref:.0f}"
        cabs = []
        seen = set()
        for s in segs:
            s["fill_pct"] = round(100.0 * s["area_mm2"] / cap, 1) if cap else None
            for cid in s["cables"]:
                if cid not in seen:
                    seen.add(cid)
                    cabs.append(cid)
        trays.append({"id": tid, "tier": tier, "kind": tier, "type": ttype, "size": size.get("name") or f"{w:g} mm",
                      "fitting_radius_mm": size.get("fitting_radius_mm"), "area_mm2": size.get("area_mm2") or w * depth,
                      "run": run, "row": ref if run == "row" else None, "width_mm": w, "depth_mm": depth, "parallel": par,
                      "z_mm": hall.tiers[tier]["z_mm"], "path": path,
                      "fill_pct": max(s["fill_pct"] for s in segs), "fill_limit_pct": round(lim * 100, 1),
                      "weight_kg_m": round(max(s["kg_m"] for s in segs), 2),
                      "weight_unknown_n": max(s.get("kg_unknown", 0) for s in segs),
                      "support_span_mm": _span(rules, ttype, size, max(s["kg_m"] for s in segs) / par), "cables": cabs,
                      "segments": [{kk: (round(v, 1) if isinstance(v, float) else v) for kk, v in s.items()
                                    if kk not in ("cables", "tier", "run", "row")} for s in segs]})
    for b in layout["hall"].get("busways") or []:
        trays.append({"id": f"T-P-{b['id']}", "tier": "power", "kind": "power", "type": "busway", "run": "row",
                      "row": b["row"], "width_mm": None, "depth_mm": rules["tiers"]["power"].get("depth_mm"),
                      "parallel": 1, "z_mm": round(hall.top + rules["tiers"]["power"]["z_above_rack_mm"], 1),
                      "path": [[b["x0"], b["y_mm"]], [b["x1"], b["y_mm"]]], "fill_pct": None, "fill_limit_pct": None,
                      "weight_kg_m": None, "cables": [], "segments": [], "busway": b["id"]})
    return trays


def _checks(layout, hall, rules, data, trays, over_n):
    out = []
    out.append({"check": "reach", "status": "OK" if not over_n else "FAIL",
                "detail": f"{len(data)} data links; {over_n} longer than the reach of any allowed media"})
    bad = [(t["id"], s["id"], s["fill_pct"]) for t in trays if t["kind"] != "power" for s in t["segments"]
           if s.get("fill_pct") is not None and s["fill_pct"] > t["fill_limit_pct"] + 1e-6]
    par = [t["id"] for t in trays if t.get("parallel", 1) > rules["tray_types"].get(t["type"], {}).get("max_parallel", 99)]
    out.append({"check": "tray fill", "status": "OK" if not bad else "FAIL",
                "detail": (f"{sum(len(t['segments']) for t in trays)} segments within their fill limit"
                           if not bad else f"{len(bad)} segments over limit, worst {max(bad, key=lambda x: x[2])}")})
    if par:
        out.append({"check": "tray parallel runs", "status": "WARN",
                    "detail": f"{len(par)} runs need more side-by-side trays than max_parallel: {par[:6]}"})
    # bend radius: cable minimum (installed) bend radius against the fitting radius of every tray it passes
    seg_tray = {sg["id"]: t for t in trays for sg in t["segments"]}
    br_bad, br_unknown = {}, 0
    items = [(c["media"], physical(rules, c["media"], _speed(rules, c)), c["route"]) for c in data
             if c.get("route") and not c.get("structured")]
    stc0 = layout.get("structured") or {}
    items += [(f"trunk {t['fibres']}F", {"bend_radius_mm": t.get("bend_radius_mm")}, t["route"])
              for t in stc0.get("trunks") or []]
    for media, ph, route in items:
        br = ph.get("bend_radius_mm") or ((ph.get("bend_radius_x_od") or 0) * (ph.get("od_mm") or 0))
        frs = [seg_tray[sid].get("fitting_radius_mm") for sid in route if sid in seg_tray]
        known = [f for f in frs if f]
        if not br or len(known) < len(frs):
            br_unknown += 1
        if br and known and br > min(known):
            k_ = (media, br, min(known))
            br_bad[k_] = br_bad.get(k_, 0) + 1
    det = ("; ".join(f"{n} {m} need {br:g} mm against {fr:g} mm fittings" for (m, br, fr), n in br_bad.items())
           if br_bad else "no routed cable or trunk needs more than the published fitting radius it passes")
    if br_unknown:
        det += (f"; {br_unknown} routes pass a tray whose fitting radius is not published or carry media without a "
                f"published bend radius (not checked)")
    out.append({"check": "bend radius", "status": "WARN" if br_bad else ("INFO" if br_unknown else "OK"), "detail": det})
    # separation and spacing
    T, S, C = rules["tiers"], rules["separation"], rules["clearances"]
    pz = hall.top + T["power"]["z_above_rack_mm"]
    p_top = pz + (T["power"].get("depth_mm") or 0)
    cz = hall.tiers["copper"]["z_mm"]
    fz = hall.tiers["fibre"]["z_mm"]
    cdep = max([t["depth_mm"] for t in trays if t["tier"] == "copper"] or [rules["tray_types"][T["copper"]["type"]]["sizes"][0]["depth_mm"]])
    fdep = max([t["depth_mm"] for t in trays if t["tier"] == "fibre"] or [rules["tray_types"][T["fibre"]["type"]]["sizes"][0]["depth_mm"]])
    gap_pc = min(cz, fz) - p_top
    out.append({"check": "power/data separation", "status": "OK" if gap_pc >= S["power_data_min_mm"] - 1e-6 else "FAIL",
                "detail": f"busway top {p_top:.0f} mm to lowest data tray underside {min(cz, fz):.0f} mm = {gap_pc:.0f} mm "
                          f"(min {S['power_data_min_mm']} mm)"})
    lo, hi = sorted([(cz, cdep, "copper"), (fz, fdep, "fibre")])
    gap = hi[0] - (lo[0] + lo[1])
    out.append({"check": "tier spacing", "status": "OK" if gap >= S["tier_clear_min_mm"] - 1e-6 else "FAIL",
                "detail": f"{lo[2]} tray top {lo[0] + lo[1]:.0f} mm to {hi[2]} tray underside {hi[0]:.0f} mm = "
                          f"{gap:.0f} mm (min {S['tier_clear_min_mm']} mm)"})
    roof = hall.top
    out.append({"check": "containment roof clearance",
                "status": "OK" if min(cz, fz) - roof >= C["containment_roof_mm"] - 1e-6 else "FAIL",
                "detail": f"cross trays over the aisles at {min(cz, fz):.0f} mm; containment roof taken at rack top "
                          f"{roof:.0f} mm; clearance {min(cz, fz) - roof:.0f} mm (min {C['containment_roof_mm']} mm)"})
    top = hi[0] + hi[1]
    if C.get("ceiling_mm"):
        need = top + S["access_above_top_mm"] + C["sprinkler_below_deflector_mm"]
        out.append({"check": "ceiling and sprinkler clearance", "status": "OK" if need <= C["ceiling_mm"] else "FAIL",
                    "detail": f"top tray {top:.0f} mm + access {S['access_above_top_mm']} + sprinkler "
                              f"{C['sprinkler_below_deflector_mm']} = {need:.0f} mm against deflector/ceiling "
                              f"{C['ceiling_mm']} mm"})
    else:
        out.append({"check": "ceiling and sprinkler clearance", "status": "INFO",
                    "detail": f"no ceiling height given; tiers need {top + S['access_above_top_mm'] + C['sprinkler_below_deflector_mm']:.0f} mm "
                              f"to the sprinkler deflector (top tray {top:.0f} + access {S['access_above_top_mm']} + "
                              f"{C['sprinkler_below_deflector_mm']} below deflector)"})
    stc = layout.get("structured")
    if stc and stc.get("mode") == "structured":
        badp = [p for p in stc["panels"] if not p["ok"]]
        out.append({"check": "patch panel RU", "status": "OK" if not badp else "FAIL",
                    "detail": f"{len(stc['panels'])} racks with panels; " + (
                        "all fit in patch + free U" if not badp else
                        f"{len(badp)} short: " + ", ".join(f"{p['rack']} needs {p['ru_needed']} U, has "
                                                            f"{p['ru_patch_existing']} + {p['ru_free']}" for p in badp[:5]))})
        lo_ = stc["loss"]
        nb = sum(1 for c in data if c.get("structured") and c["structured"]["budget_db"] is not None
                 and c["structured"]["loss_db"] > c["structured"]["budget_db"])
        out.append({"check": "loss budget", "status": "OK" if not nb else "FAIL",
                    "detail": f"worst {lo_['worst_db']} dB ({lo_['worst_cable']}) against {lo_['budget_db']} dB; "
                              f"{nb} links over budget"})
    return out


# -------------------------------------------------------------------------------------------- hall shape search

def shape_search(request, catalogue, options=None, racks_per_row=None):
    """Generate the layout for several row lengths (hall.racks_per_row) and return (best layout, table). Each
    candidate is optimised; the best has the fewest links over reach, then the lowest placement energy.

    hall.max_row_length_mm in the request still applies to every candidate (core.plan_hall takes the stricter of the
    count and the length), so no candidate's rows exceed it: a count the length cuts down is run once, at the split it
    actually gets, and its table row says `limited_by: max_row_length_mm`. Rows that still exceed the length (one rack
    plus its CDUs longer than the limit) are reported in `over_length` and rank after every candidate that fits."""
    from . import core  # noqa: local import keeps this module importable alone
    options = options or {}
    hall_req = dict(request.get("hall") or {})
    lmax = hall_req.get("max_row_length_mm")
    cands = racks_per_row or [None, 8, 10, 12, 14, 16]
    best, table, seen = None, [], {}
    for k in cands:
        req = dict(request, hall=dict(hall_req, racks_per_row=k))
        if options:  # the generator runs cabling.optimise itself; pass the options through the request
            req["cabling"] = _merge(dict(request.get("cabling") or {}), options)
        lay = core.generate(req, catalogue)
        if not lay.get("placement"):
            lay = optimise(lay, options)
        H = lay["hall"]
        split = tuple((x["pod"], x["racks_per_row"]) for x in H.get("row_split") or [])
        lengths = [r.get("length_mm") for r in H["rows"] if r.get("length_mm") is not None]
        longest = max(lengths) if lengths else None
        p = lay["placement"]["after"]
        row = {"racks_per_row": k, "racks_per_row_used": max((x["racks_per_row"] for x in H.get("row_split") or []), default=None),
               "limited_by": ",".join(sorted({x["constrained_by"] for x in H.get("row_split") or []})) or None,
               "rows": len(H["rows"]), "longest_row_m": round(longest / 1000, 2) if longest else None,
               "max_row_length_m": round(lmax / 1000, 2) if lmax else None,
               "over_length": sum(1 for x in lengths if lmax and x > lmax + 1e-6),
               "total_m": lay["cabling"]["total_m"], "max_m": lay["cabling"]["max_m"],
               "over_reach": lay["cabling"]["over_reach"], "energy": p["energy"], "area_m2": H["area_m2"]}
        if split and split in seen:
            row["same_as"] = seen[split]
            table.append(row)
            continue
        seen[split] = k if k is not None else "auto"
        table.append(row)
        key = (row["over_length"], row["over_reach"], row["energy"])
        if best is None or key < best[2]:
            best = (lay, row, key)
    for r in table:
        r["best"] = r is best[1]
    return best[0], table


# ---------------------------------------------------------------------------------------------------------- CLI

def _cli(argv):
    import argparse
    import json
    ap = argparse.ArgumentParser(description="optimise a layout.json for cabling (TOOLKIT.md section 10)")
    ap.add_argument("layout")
    ap.add_argument("--rules", help="data/cabling.yaml (needs PyYAML) or a JSON file")
    ap.add_argument("--structured", default=None, choices=["auto", "on", "off"])
    ap.add_argument("--no-placement", action="store_true")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--iters", type=int, default=None)
    ap.add_argument("--out", help="write the optimised layout here")
    a = ap.parse_args(argv)
    lay = json.load(open(a.layout))
    opts = {"placement": {"enabled": not a.no_placement, "seed": a.seed, "iters": a.iters}}
    if a.rules:
        txt = open(a.rules).read()
        if a.rules.endswith((".yaml", ".yml")):
            import yaml
            opts["rules"] = rules_section(yaml.safe_load(txt))
        else:
            opts["rules"] = json.loads(txt)
    if a.structured:
        opts["structured"] = a.structured
    lay = optimise(lay, opts)
    p, c = lay["placement"], lay["cabling"]
    print(json.dumps({"placement": {k: p[k] for k in ("before", "after", "start", "iters")}, "cabling":
                      {k: c[k] for k in ("total_m", "max_m", "over_reach", "media_mix", "trays", "structured")},
                      "checks": c["checks"]}, indent=1, default=str)[:6000])
    if a.out:
        json.dump(lay, open(a.out, "w"), indent=1)


def rules_section(doc):
    """data/cabling.yaml -> the rules dict optimise() takes (the YAML's `engine:` block plus its tables)."""
    eng = dict(doc.get("engine") or {})
    if "media" in doc:
        eng["media"] = [{kk: vv for kk, vv in m.items() if kk in ("tech", "speeds", "media", "form", "max_m", "min_m",
                                                                  "src")}
                        for m in doc["media"] if m.get("max_m") is not None and m.get("use", True)]
    if "physical" in doc:
        eng["physical"] = {k: {kk: vv for kk, vv in v.items() if kk in ("od_mm", "bend_radius_mm", "bend_radius_x_od",
                                                                      "kg_m", "fibres", "od_fallback")}
                           for k, v in doc["physical"].items()}
    return eng


if __name__ == "__main__":
    import sys
    _cli(sys.argv[1:])
