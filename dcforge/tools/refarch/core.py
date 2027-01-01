"""ref-arch generator core: generate(request, catalogue) -> layout dict (`sd-dc/rack-layout@0.2`).

Pure Python 3.9+ and the standard library; no file or network access, so the builder page can run this one file in
Pyodide against db/catalogue.json. The CLI (tools/refarch.py) builds the catalogue from YAML and wraps it.

catalogue: {"equipment": {id: item}, "seed": {id: item}, "architectures": {id: arch}}
    equipment = equipment@0.2 models (equipment/models/**) merged over the lean 0.1 seed items (catalogue/equipment),
    facts unwrapped; item["_prov"] keeps {dotted.path: {conf, src, note}} for the wrapped facts the power figures use.
    seed = the lean 0.1 items alone (for a project they are the workbook's Equipment Library).

request: see DEFAULTS and TOOLKIT.md section 3. Every figure in the layout carries a basis.
"""
import copy
import math
import re
from collections import Counter, defaultdict

SCHEMA = "sd-dc/rack-layout@0.2"
U_MM = 44.45

DEFAULTS = {
    "variant": None,
    "node": None,                  # equipment id of the GPU node; default: the architecture's
    "nodes": None,
    "sus": None,                   # scalable units (alternative to nodes): nodes = sus x the architecture's SU size
    "rack_kw": None,               # compute rack power limit; sets nodes per rack from pack_basis
    "nodes_per_rack": None,
    "bf3_mode": None,              # nic | dpu
    "pack_basis": "distribution",  # design | nameplate | distribution: the figure packed against the rack limit
    "library": "models",           # models (equipment@0.2 wins) | seed (lean items win: a workbook's own library)
    "nameplate_rule": "psu",       # psu: usable PSU capacity at the stated redundancy | catalogue: power.nameplate_kw
    "project": None,               # project overlay (templates.yaml content)
    "add_pdus": None,              # default: true without a project
    "power": {
        "distribution_factor": 1.125,
        "derating_default": 0.0,
        "derating_by_category": {},
        "derating_by_equipment": {},
        "dlc_capture_default": 0.8,
        # PSU redundancy assumed where the vendor gives the PSU count and rating but not the redundancy (e.g. HPE
        # XD685: 12 x 3000 W). N+N = half the PSUs carry the load (2+2 for four PSUs). None = count such items as 0 kW.
        "psu_redundancy_assumed": "N+N",
        # power trains (TOOLKIT A status): names, topology label, how racks are fed, per-train rating (kW, optional)
        "trains": ["A", "B"],
        "topology": "2N",          # 2N | N+1 | distributed-redundant | block-redundant | catcher (recorded label)
        "rack_feed": "dual",       # dual: each rack from two trains, pairs rotated to balance | from-trains: all trains
        "train_rating_kw": None,
        "busways_per_row_per_train": 1,
    },
    "rack_pdu": {"equipment": "servertech-c4g36rc-gsbd2eax", "min_per_rack": 2},
    "software": {"stack": {}},
    "extensions": None,
    "optimise": None,              # cabling.optimise (placement, trays, media, structured); default on (project: placement off)
    "overrides": [],               # [{target: equipment:<id>.<field> | device:<id>.<field> | rack:<id>.<field> | rule:<key>, value, note, by}]
    "thermal": {},                 # section 12: {optimise: bool, weights: {air, cable}, placement, supply_temp_c, ...}
    "thermal_runs": None,          # run registry (out/<x>/cfd/status.json runs[]) for thermal.attach
    "cabling": {},                 # passed to cabling.optimise: {rules, placement, structured: auto|on|off, media, trays, objective}            # architecture extension roles to add (e.g. ["cpu-sandbox"]); None = every sized one     # {layer: tool id} overrides the RA per layer; false omits the software block
    "manifold": {"equipment": "generic-rack-manifold-0u"},
    "hall": {
        "containment": None,       # hac | cac | open; default hac
        "racks_per_row": None,     # default: rows of at most 16
        "max_racks_per_row": 16,
        "max_row_length_mm": None, # physical row limit: racks + in-row CDUs + end clearances; stricter of this and the count wins
        "row_end_clearance_mm": None,  # per row end, inside the row length; None = 0 (allowance)
        "rack_w_mm": None,         # default: architecture facility.rack_w_mm, else 600
        "rack_d_mm": None,         # default: architecture facility.rack_d_mm, else 1200
        "cold_aisle_mm": 1200,
        "hot_aisle_mm": 1200,
        "perimeter_mm": 1200,
        "row_order": None,         # list of template ids / rack prefixes; default: pack order
        "cdu": "auto",             # auto | in-row | none
        "cdu_equipment": "supermicro-in-row-cdu-1p8mw",
        "cdu_redundancy": 1,       # spare CDUs per row (N+1)
        "tray_above_rack_mm": 300,
        "plinth_mm": 100,
        "service_loop_mm": 500,
        "slack": 0.10,
        "busways_per_row": 2,      # superseded by power.trains (one busway per train per row); kept for old requests
        "busway_lateral_from_front_frac": None,   # None: busways spread over the rack depth; else e.g. 0.8 (rear)
        "busway_spacing_mm": 150,
        "rack_frame": "generic-rack-frame-eia-48u",   # empty cabinet added to every non-rack-scale rack
        "floor": {"rating_kg_m2": None, "rating_kpa": None, "point_load_kg": None, "kind": None, "point_divisor": 3},
    },
    "facility": {
        "critical_other_nameplate_kw": 0.0,  # input: fire, security, monitoring, BMS nameplate
        "critical_other_factor": 0.67,
        "growth": 0.10,
        "peak_factor": 1.05,
        "ups_factor": 0.25,
        "floor_area_m2": None,               # default: hall extent from the floor plan
        "lighting_kw_per_m2": 0.00968,
        "liquid_plant_factor": 0.08,
        "air_plant_factor": 0.10,
        "service_factor": 1.25,
        "voltage_v": 400,
        "sqrt3": 1.73,
        "gen_whitespace_factor": 1.3,
        "gen_cooling_factor": 1.5,
    },
}

PDU_ROLES = ("rack-pdu", "rpdu")


class RefArchError(ValueError):
    pass


class NoCompliantItem(RefArchError):
    """The catalogue in use has no item that meets the request. Raised instead of widening the search: a
    single-vendor or otherwise filtered catalogue says what it lacks (PLAN.md section 0.1a)."""


def subset_catalogue(catalogue, vendors=None, categories=None):
    """A copy of the catalogue holding only these vendors (case-insensitive) and/or category prefixes: the build
    input for a single-vendor tool. What was left out is recorded in catalogue["subset"]["excluded"], so a later
    lookup can say an item exists but this build doesn't include it."""
    vs = {v.lower() for v in vendors} if vendors else None
    cs = tuple(categories) if categories else None
    out = dict(catalogue)
    excluded = {}
    for key in ("equipment", "seed"):
        keep = {}
        for eid, e in (catalogue.get(key) or {}).items():
            vendor_ok = vs is None or str(e.get("vendor") or "").lower() in vs
            cat_ok = cs is None or str(e.get("category") or "").startswith(cs)
            if vendor_ok and cat_ok:
                keep[eid] = e
            else:
                excluded[eid] = {"vendor": e.get("vendor"), "category": e.get("category"),
                                 "why": "vendor" if not vendor_ok else "category"}
        out[key] = keep
    out["subset"] = {"vendors": sorted(vendors) if vendors else None, "categories": list(cs) if cs else None,
                     "excluded": excluded}
    return out


def select_items(catalogue, category, vendor=None, test=None, need=None):
    """Items in this catalogue whose category starts with `category`, from `vendor` if given, passing `test` if
    given. Never empty: raises NoCompliantItem saying how far the search got (`need` describes `test`)."""
    pool = {**(catalogue.get("seed") or {}), **(catalogue.get("equipment") or {})}
    in_cat = [e for e in pool.values() if str(e.get("category") or "").startswith(category)]
    by_vendor = [e for e in in_cat if vendor is None or str(e.get("vendor") or "").lower() == vendor.lower()]
    ok = [e for e in by_vendor if test is None or test(e)]
    if ok:
        return sorted(ok, key=lambda e: e["id"])
    sub = catalogue.get("subset") or {}
    scope = (f" (this build holds only {', '.join(sub['vendors'])})" if sub.get("vendors") else "")
    elsewhere = [eid for eid, x in (sub.get("excluded") or {}).items()
                 if str(x.get("category") or "").startswith(category)
                 and (vendor is None or str(x.get("vendor") or "").lower() == vendor.lower())]
    if not in_cat:
        msg = f"no {category} item in this catalogue{scope}"
    elif not by_vendor:
        others = sorted({str(e.get("vendor")) for e in in_cat})
        msg = f"no {category} item from {vendor} in this catalogue{scope}; it has {category} from {', '.join(others)}"
    else:
        msg = (f"no {category} item{' from ' + vendor if vendor else ''} meets {need or 'the requirement'} in this "
               f"catalogue{scope}; {len(by_vendor)} checked")
    if elsewhere:
        msg += f"; left out of this build: {', '.join(sorted(elsewhere)[:5])}"
    raise NoCompliantItem(msg + ". The search was not widened.")


# ---------------------------------------------------------------- helpers

def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v is not None or k not in out:
            out[k] = v
    return out


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _get(d, path, default=None):
    for k in path.split("."):
        if not isinstance(d, dict):
            return default
        d = d.get(k)
    return default if d is None else d


def natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


def ranges(names):
    """['C01'..'C10','C12'] -> 'C01-C10, C12' (same prefix and width, consecutive numbers)."""
    parsed = []
    for n in names:
        m = re.match(r"^(.*?)(\d+)$", n)
        parsed.append((m.group(1), m.group(2)) if m else (n, None))
    out, i = [], 0
    while i < len(parsed):
        p, d = parsed[i]
        if d is None:
            out.append(p)
            i += 1
            continue
        j = i
        while (j + 1 < len(parsed) and parsed[j + 1][0] == p and parsed[j + 1][1] is not None
               and len(parsed[j + 1][1]) == len(d) and int(parsed[j + 1][1]) == int(parsed[j][1]) + 1):
            j += 1
        out.append(f"{p}{d}" if j == i else f"{p}{d}-{p}{parsed[j][1]}")
        i = j + 1
    return ", ".join(out)


def prov(e, path):
    """(conf, text) for a fact of an equipment item."""
    pv = (e.get("_prov") or {}).get(path)
    if pv:
        src = ",".join(pv.get("src") or [])
        return pv.get("conf") or "published", "; ".join(x for x in (pv.get("note"), f"src {src}" if src else None) if x)
    sec = path.split(".")[0]
    d = (e.get("_prov") or {}).get(sec + ".")
    if d:
        return d.get("conf") or "published", f"src {','.join(d.get('src') or [])}"
    return e.get("confidence") or "published", ""


# ---------------------------------------------------------------- power per equipment

def parse_active(count, red):
    """Active PSUs from count and a redundancy string: '2+2', 'N+N', 'N+1', '54 V: 4+2; 12 V: 1+1', '4+4 shelves'."""
    count = _num(count)
    if not count or red is None:
        return None, None
    s = str(red)
    groups = [(int(a), int(b)) for a, b in re.findall(r"(\d+)\s*\+\s*(\d+)", s)]
    if groups:
        if len(groups) > 1 and sum(a + b for a, b in groups) == count:
            return float(sum(a for a, _ in groups)), s
        a, b = groups[0]
        if a + b == count:
            return float(a), s
        if count % (a + b) == 0:
            return count * a / (a + b), s
        return None, None
    m = re.search(r"\bN\s*\+\s*(N|\d+)\b", s, re.I)
    if m:
        if m.group(1).upper() == "N":
            return count / 2, s
        return count - int(m.group(1)), s
    return None, None


def equipment_power(e, opts, arch_lf=None):
    """Per-item power figures (kW) with a basis each. opts = request['power'] plus nameplate_rule."""
    pw = e.get("power") or {}
    el = e.get("electrical") or {}
    cat = e.get("category") or ""
    basis = {}
    passive = cat.startswith(("it.passive", "cooling.manifold", "power.busbar", "power.rack_pdu", "power.busway")) or e.get("role") == "blank"
    if passive and not _num(pw.get("nameplate_kw")):
        z = {"nameplate_kw": 0.0, "max_demand_kw": None, "typical_kw": None, "derating": 0.0, "design_kw": 0.0,
             "distribution_kw": 0.0, "liquid_fraction": 0.0, "to_liquid_kw": 0.0, "to_air_kw": 0.0,
             "basis": {"nameplate_kw": "derived: passive item, no power draw"}}
        return z
    # nameplate: usable PSU capacity at the stated redundancy
    np_kw = None
    psu = el.get("psu") or pw.get("psu") or {}
    if opts.get("nameplate_rule", "psu") == "psu":
        active, red = parse_active(psu.get("count"), psu.get("redundancy"))
        rating = _num(psu.get("rating_w"))
        if active and rating:
            np_kw = active * rating / 1000.0
            conf, _ = prov(e, "electrical.psu.rating_w")
            basis["nameplate_kw"] = (f"derived: {active:g} active of {int(_num(psu.get('count')))} x {rating:g} W PSUs "
                                     f"({red}) [PSU facts {conf}]")
    if np_kw is None and _num(pw.get("nameplate_kw")) is None \
            and opts.get("psu_redundancy_assumed") and opts.get("nameplate_rule", "psu") == "psu":
        n, rating = _num(psu.get("count")), _num(psu.get("rating_w"))
        active, _ = parse_active(n, opts["psu_redundancy_assumed"]) if n and n >= 2 else (None, None)
        if active and rating:
            np_kw = active * rating / 1000.0
            ah = int(active)
            basis["nameplate_kw"] = (f"estimate: {active:g} active of {int(n)} x {rating:g} W PSUs, redundancy assumed "
                                     f"{opts['psu_redundancy_assumed']} ({ah}+{int(n) - ah}); "
                                     + (f"vendor says only {psu['redundancy']!r}" if psu.get("redundancy")
                                        else "vendor does not state it"))
    if np_kw is None:
        v = _num(pw.get("nameplate_kw"))
        conf, text = prov(e, "power.nameplate_kw")
        if v is None:
            np_kw = 0.0
            basis["nameplate_kw"] = f"not_published: {text or pw.get('basis') or 'no power figure in the catalogue'}"
        else:
            np_kw = v
            basis["nameplate_kw"] = f"{conf}: catalogue power.nameplate_kw ({pw.get('basis') or text or 'no basis given'})"
    # max demand: vendor-published maximum system power
    mx = _num(el.get("max_system_w"))
    mconf, mtext = prov(e, "electrical.max_system_w")
    max_kw = None
    if mx is not None and mconf in ("published", "quoted", "distributor"):
        max_kw = mx / 1000.0
        basis["max_demand_kw"] = f"{mconf}: vendor max system power {mx:g} W{'; ' + mtext if mtext else ''}"
    else:
        basis["max_demand_kw"] = ("not_published: " + (mtext or "no vendor maximum system power in the catalogue")
                                  if mx is None else f"{mconf} (not vendor-published): {mx:g} W; {mtext}")
    # typical
    ty = _num(el.get("typical_system_w"))
    tconf, ttext = prov(e, "electrical.typical_system_w")
    typ_kw = None
    if ty is not None:
        typ_kw = ty / 1000.0
        basis["typical_kw"] = f"{tconf}: vendor typical {ty:g} W{'; ' + ttext if ttext else ''}"
    elif _num(pw.get("typical_kw")) is not None:
        typ_kw = _num(pw.get("typical_kw"))
        c, t = prov(e, "power.typical_kw")
        basis["typical_kw"] = f"{c}: catalogue power.typical_kw{'; ' + t if t else ''}"
    else:
        basis["typical_kw"] = "not_published: no typical figure in the catalogue"
    # derating
    der = None
    byeq = opts.get("derating_by_equipment") or {}
    if e.get("id") in byeq:
        der = float(byeq[e["id"]])
        basis["derating"] = "estimate: request power.derating_by_equipment"
    elif max_kw is not None and np_kw:
        der = 1.0 - max_kw / np_kw
        basis["derating"] = f"derived: 1 - max demand {max_kw:g} / nameplate {np_kw:g} kW"
        if der < 0:
            basis["derating"] += f" = {der:.4f}, clamped to 0 (published maximum exceeds the PSU-derived nameplate)"
            der = 0.0
    else:
        bycat = opts.get("derating_by_category") or {}
        best = max((k for k in bycat if cat.startswith(k)), key=len, default=None)
        if best is not None:
            der = float(bycat[best])
            basis["derating"] = f"estimate: request power.derating_by_category[{best}]"
        else:
            der = float(opts.get("derating_default") or 0.0)
            basis["derating"] = (f"estimate: request default {der:g} (no published max demand; design = nameplate)"
                                 if not der else f"estimate: request power.derating_default {der:g}")
    design = np_kw * (1.0 - der)
    dist = np_kw * float(opts.get("distribution_factor", 1.125))
    basis["design_kw"] = f"derived: nameplate x (1 - derating {der:.4f})"
    basis["distribution_kw"] = f"derived: nameplate x {float(opts.get('distribution_factor', 1.125)):g}"
    # liquid capture
    cool = e.get("cooling") or {}
    lf = _num(cool.get("liquid_fraction"))
    method = str(cool.get("method") or e.get("cooling_variant") or "air").lower()
    if lf is not None:
        c, t = prov(e, "cooling.liquid_fraction")
        basis["to_liquid_kw"] = f"{c}: design x liquid fraction {lf:g}{'; ' + t if t else ''}"
    else:
        pct = _num(_get(e, "thermal.liquid.heat_to_liquid_pct"))
        if pct is not None:
            lf = pct / 100.0
            c, t = prov(e, "thermal.liquid.heat_to_liquid_pct")
            basis["to_liquid_kw"] = f"{c}: design x heat-to-liquid {pct:g} %{'; ' + t if t else ''}"
        elif method.startswith(("dlc", "hybrid", "liquid")) and not cat.startswith("cooling"):
            if arch_lf:
                lf = float(arch_lf)
                basis["to_liquid_kw"] = f"estimate: design x architecture facility.liquid_fraction {lf:g} (item fraction not published)"
            else:
                lf = float(opts.get("dlc_capture_default") or 0.0)
                basis["to_liquid_kw"] = f"estimate: design x request dlc_capture_default {lf:g} (item fraction not published)"
        else:
            lf = 0.0
            basis["to_liquid_kw"] = f"derived: cooling {method}, no heat to liquid"
    basis["to_air_kw"] = "derived: design - to_liquid"
    return {"nameplate_kw": np_kw, "max_demand_kw": max_kw, "typical_kw": typ_kw, "derating": der, "design_kw": design,
            "distribution_kw": dist, "liquid_fraction": lf, "to_liquid_kw": design * lf, "to_air_kw": design * (1 - lf),
            "basis": basis}


def _round_power(p):
    out = {}
    for k, v in p.items():
        out[k] = round(v, 4) if isinstance(v, float) else v
    return out


# ---------------------------------------------------------------- sizing (unchanged rules from 0.1)

def lookup(table, n):
    for row in table:
        key = row.get("su", row.get("nodes"))
        if key >= n:
            return row
    return None


def fabric_counts(fab, nodes, su_nodes, n_su):
    out = {"fabric": fab["id"], "rule": None}
    if fab.get("scaling"):
        row = lookup(fab["scaling"], n_su)
        if row:
            out.update({k: v for k, v in row.items() if k not in ("su", "nodes", "source")})
            out["rule"] = f"RA table row {row.get('su', row.get('nodes'))} SU"
            return out
    ports_per_node = fab.get("node_ports", 0)
    if fab.get("leaf_per_su"):
        leaves = fab["leaf_per_su"] * n_su
        out["rule"] = f"{fab['leaf_per_su']} leaf per SU x {n_su} SU"
    else:
        down = fab.get("leaf_downlinks")
        leaves = math.ceil(nodes * ports_per_node / down) if down else 0
        if fab.get("leaf_pairs"):
            leaves += leaves % 2
        out["rule"] = f"{nodes} nodes x {ports_per_node} ports / {down} downlinks per leaf"
    leaves = max(leaves, fab.get("min_leaf", 0))
    out["leaf"] = leaves
    if fab.get("spine_radix") and fab.get("leaf_uplinks") and leaves > fab.get("single_tier_max_leaf", 1):
        out["spine"] = max(math.ceil(leaves * fab["leaf_uplinks"] / fab["spine_radix"]), fab.get("min_spine", 0))
    else:
        out["spine"] = fab.get("min_spine", 0)
    return out


def size(arch, nodes, variant=None):
    su_nodes = arch["su"]["nodes"]
    n_su = math.ceil(nodes / su_nodes)
    fabrics = [f for f in arch["fabrics"] if not variant or f.get("variant") in (None, variant)]
    counts = {"gpu-node": nodes}
    detail = []
    for fab in fabrics:
        c = fabric_counts(fab, nodes, su_nodes, n_su)
        detail.append(c)
        for tier in ("leaf", "spine", "core", "agg"):
            if c.get(tier):
                role = fab["roles"][tier]
                counts[role] = counts.get(role, 0) + int(c[tier])
    for item in arch.get("fixed", []):
        q = item.get("qty", 0)
        if "per_su" in item:
            q = item["per_su"] * n_su
        if isinstance(q, dict):
            row = lookup(q["table"], n_su)
            q = row["qty"] if row else q["table"][-1]["qty"]
        counts[item["role"]] = counts.get(item["role"], 0) + int(q)
    return n_su, fabrics, counts, detail


def node_leaf_links(fab, n_nodes, n_leaves, su_nodes):
    """Every GPU-node-to-leaf link of one fabric as indices: yields (node index, node port, leaf index, leaf port,
    extra cable fields). The one place the leaf index math lives: Gen.wire_fabrics cables from it and the network
    racks (Gen.network_groups) group leaves by the SUs it says each leaf serves, so the two cannot drift.

    rail-optimised: nodes in blocks of G (block_nodes, else the SUs one leaf's downlinks hold); rail r of node `pos`
    in block `blk`, plane p -> leaf p * per_plane + blk * per_block + (r * G + pos) // leaf_downlinks.
    otherwise (leaf pairs): nodes split evenly over leaf pairs; node port p -> leaf 2 * pair + p % 2."""
    if not n_leaves or not n_nodes:
        return
    nports = fab.get("node_ports", 0) or 0
    if fab.get("topology") == "rail-optimised":
        rails, planes = nports, fab.get("planes", 1) or 1
        down = fab["leaf_downlinks"]
        n_round = math.ceil(n_nodes / su_nodes) * su_nodes
        G = fab.get("block_nodes") or min(max(su_nodes, (down // su_nodes) * su_nodes), n_round)
        per_block = math.ceil(G * rails / down)
        per_plane = n_leaves // planes
        for i in range(n_nodes):
            blk, pos = divmod(i, G)
            for r in range(rails):
                for p in range(planes):
                    li = p * per_plane + blk * per_block + (r * G + pos) // down
                    if li >= (p + 1) * per_plane:
                        continue
                    port = f"{fab['id']}{r + 1}" + (f".{p + 1}" if planes > 1 else "")
                    yield i, port, li, f"p{(r * G + pos) % down + 1}", {"rail": r + 1, "plane": p + 1 if planes > 1 else None}
    else:
        pairs = max(1, n_leaves // 2)
        per = math.ceil(n_nodes / pairs)
        nxt = Counter()
        for i in range(n_nodes):
            pair = min(i // per, pairs - 1)
            for p in range(nports):
                li = min(pair * 2 + (p % 2), n_leaves - 1)
                nxt[li] += 1
                yield i, f"{fab['id']}{p + 1}", li, f"p{nxt[li]}", {}


# ---------------------------------------------------------------- PSUs and PDU outlets

def psu_info(e):
    """PSU cord list of an item: ids (power_ports names where catalogued, else PSU1..n), feed side per cord, cord
    connector, active PSUs needed (from the redundancy)."""
    el = e.get("electrical") or {}
    psu = el.get("psu") if isinstance(el.get("psu"), dict) else ((e.get("power") or {}).get("psu") or {})
    n = int(_num(psu.get("count")) or 0)
    per = int(_num(psu.get("inlets_per_psu")) or 1)
    ports = [p for p in (e.get("power_ports") or []) if isinstance(p, dict) and p.get("name")]
    if ports and (not n or len(ports) == n * per):
        ids = [p["name"] for p in ports]
    else:
        cords = int(_num(psu.get("cords")) or 0)
        if not n:
            n = cords or 2
        if cords and cords > n:
            per = cords // n
        ids = [f"PSU{k + 1}" + (f".{j + 1}" if per > 1 else "") for k in range(n) for j in range(per)]
    inlet = str(psu.get("cord_connector") or psu.get("inlet") or (ports[0].get("type") if ports else "") or "")
    plug = "C20" if ("c20" in inlet.lower() or "C19" in inlet) else "C14" if ("c14" in inlet.lower() or "C13" in inlet) \
        else "C22" if "c22" in inlet.lower() else "C20"
    groups = psu.get("feed_groups") if isinstance(psu.get("feed_groups"), dict) else None
    if groups:
        side = {i: s for s, lst in groups.items() for i in lst}
        sides = [side.get(i, side.get(i.split(".")[0], "AB"[k % 2])) for k, i in enumerate(ids)]
        basis = f"vendor grouping: {psu.get('feed_groups_src') or 'catalogue electrical.psu.feed_groups'}"
    else:
        # all inlets of one PSU on the same feed (Supermicro MNL-2673: both inlets of a dual-input PSU must be
        # energised for main output), PSUs alternating A/B
        sides = ["AB"[(k // per) % 2] for k in range(len(ids))]
        basis = ("derived: PSUs alternating A/B by number" + (f", both inlets of each PSU on the same feed" if per > 1 else "")
                 + " (vendor feed grouping not in the catalogue)")
    active, red = parse_active(psu.get("count") or (len(ids) // per), psu.get("redundancy"))
    return {"per": per, "ids": ids, "sides": sides, "cords": [plug] * len(ids), "active": int(math.ceil(active * per)) if active else None,
            "redundancy": psu.get("redundancy"), "basis": basis, "inlet": inlet or None}


def busbar_fed(e):
    """An item powered from a DC rack busbar (no AC PSU cords): says so in its model/form/description and has no PSUs."""
    txt = " ".join(str(e.get(k) or "") for k in ("model", "form", "description")).lower()
    el = e.get("electrical") or {}
    psu = el.get("psu") if isinstance(el.get("psu"), dict) else ((e.get("power") or {}).get("psu") or {})
    n = _num((psu or {}).get("count"))
    return ("busbar" in txt or "dc bus" in txt) and not n and not e.get("category", "").startswith("power")


def cord_plug(inlet):
    return {"C20": "C19", "C14": "C13", "C22": "C21"}.get(inlet, "C19")


def accepts(outlet_type, inlet):
    t = str(outlet_type or "").lower()
    need = cord_plug(inlet).lower()
    if "hdot" in t or "4-in-1" in t or "hybrid" in t:
        return need in ("c13", "c19") or ("c21" in t and need == "c21")
    return need in t or (need == "c13" and "c15" in t)


def pdu_layout(e):
    """Outlets with branch and phase, branch ratings, voltage. Published counts are used; the outlet-to-branch and
    branch-to-phase maps are derived (even split, branches rotating L1/L2/L3) unless the model publishes them."""
    el = e.get("electrical") or {}
    po = [p for p in (e.get("power_outlets") or []) if isinstance(p, dict)]
    tot = int(_num(_get(el, "outlets.total")) or len(po) or 0)
    br = el.get("breakers") or {}
    nb = int(_num(br.get("count")) or 0)
    opb = int(_num(el.get("outlets_per_breaker")) or (tot // nb if nb and tot else 0))
    rating = _num(br.get("branch_rating_a")) or _num(br.get("rating_a"))
    phase_txt = str(el.get("phase") or "")
    vin = _num(el.get("input_v")) or (_num(str(el.get("input_v")).split("/")[0]) if el.get("input_v") else None)
    wye = "wye" in phase_txt
    three = "3ph" in phase_txt or "3" in phase_txt[:2]
    phases = ["L1", "L2", "L3"] if three else ["L1"]
    pairs = ["L1-L2", "L2-L3", "L3-L1"]
    v_ln = round(vin / 1.732) if (vin and wye) else vin
    out, branches = [], {}
    for b in range(1, nb + 1):
        ph = (phases[(b - 1) % 3] if wye else pairs[(b - 1) % 3]) if three else "L1"
        branches[b] = {"phase": ph, "rating_a": rating, "v": v_ln if wye or not three else vin}
    for k in range(tot):
        b = (k // opb + 1) if (opb and nb) else None
        typ = po[k].get("label") or po[k].get("type") if k < len(po) else (list((_get(el, "outlets.by_type") or {"?": 0}))[0])
        out.append({"n": k + 1, "type": typ, "branch": b, "phase": branches[b]["phase"] if b else (phases[k % len(phases)])})
    basis = (f"published: {tot} outlets, {nb} branches"
             + (f" ({rating:g} A)" if rating else "") + f", {phase_txt or 'phase not stated'}; derived: {opb} consecutive "
             f"outlets per branch, branches rotating {'/'.join(phases if wye else pairs)} (map not published)") if tot else \
        "not published: no outlet layout in the catalogue; cords not assigned to outlets"
    return {"outlets": out, "branches": branches, "phases": sorted({b["phase"] for b in branches.values()}) or phases,
            "v_ln": v_ln, "phase_rating_a": _num(el.get("rated_current_a")), "basis": basis}


# ---------------------------------------------------------------- provenance (uniform tags) and request overrides

CONF_ORDER = ["published", "vendor", "derived", "copied", "estimate", "allowance", "unpublished"]
_CONF_MAP = {"published": "published", "quoted": "vendor", "distributor": "vendor", "vendor": "vendor",
             "derived": "derived", "copied": "copied", "estimate": "estimate", "community": "estimate",
             "allowance": "allowance", "not_published": "unpublished", "unpublished": "unpublished", "user": "user",
             "catalogue": "published", "partial": "derived", "template": "published", "default": "allowance"}


def ptag(conf, src=None, note=None):
    """The one provenance shape: {conf, src, note}; conf in published|vendor|derived|copied|estimate|allowance|user|
    unpublished (no figure)."""
    c = _CONF_MAP.get(str(conf or "").split()[0].lower().rstrip(":"), "derived")
    out = {"conf": c}
    if src:
        out["src"] = src
    if note:
        out["note"] = str(note)[:300]
    return out


def ptag_basis(text):
    """'<conf>: text' basis strings -> tag."""
    t = str(text or "")
    head, _, rest = t.partition(":")
    head = head.strip().split(" ")[0].lower()
    return ptag(head if head in _CONF_MAP else "derived", None, t)


def pworst(tags):
    """Worst-of a list of tags with counts; 'user' anywhere is reported (user overrides never hide)."""
    cnt = Counter(t["conf"] for t in tags if t)
    if not cnt:
        return {"conf": "unpublished", "counts": {}}
    order = {c: i for i, c in enumerate(CONF_ORDER)}
    worst = max((c for c in cnt if c != "user"), key=lambda c: order.get(c, 2), default="user")
    out = {"conf": worst, "counts": dict(cnt)}
    if "user" in cnt:
        out["user_overrides"] = cnt["user"]
    return out


def _set_path(d, path, value):
    keys = path.split(".")
    for k in keys[:-1]:
        if not isinstance(d.get(k), dict):
            d[k] = {}
        d = d[k]
    d[keys[-1]] = value


# ---------------------------------------------------------------- generator

class Gen:
    def __init__(self, request, catalogue):
        self.req_in = dict(request or {})
        self.req = _merge(DEFAULTS, request or {})
        req = self.req
        self.cat = catalogue
        archs = catalogue.get("architectures") or {}
        if req.get("arch") not in archs:
            raise RefArchError(f"no architecture {req.get('arch')!r}; known: {', '.join(sorted(archs))}")
        import copy
        self.arch = copy.deepcopy(archs[req["arch"]])
        self.project = req.get("project")
        seed = catalogue.get("seed") or {}
        models = catalogue.get("equipment") or {}
        self.eq = {**models, **seed} if req["library"] == "seed" else {**seed, **models}
        self.override_log = []
        import copy as _copy
        for o in req.get("overrides") or []:
            tgt = str(o.get("target") or "")
            kind, _, rest = tgt.partition(":")
            rec = {"target": tgt, "value": o.get("value"), "note": o.get("note"), "by": o.get("by"), "conf": "user",
                   "applied": False}
            if kind == "equipment":
                eid, _, path = rest.partition(".")
                if eid in self.eq and path:
                    e2 = _copy.deepcopy(self.eq[eid])
                    _set_path(e2, path, o.get("value"))
                    e2.setdefault("_prov", {})[path] = {"conf": "user", "src": [o.get("by") or "request override"],
                                                       "note": o.get("note")}
                    self.eq[eid] = e2
                    rec["applied"] = True
            elif kind == "rule":
                _set_path(req, rest, o.get("value"))
                rec["applied"] = True
            self.override_log.append(rec)
        self.node_eq = req.get("node") or self.arch["node"]["default_equipment"]
        if self.node_eq not in self.eq:
            self.e(self.node_eq)   # says so if a subset left it out
            raise RefArchError(f"no equipment {self.node_eq!r}")
        self.su_def = su_definition(self.arch)
        if req.get("sus"):
            if req.get("nodes") and int(req["nodes"]) != int(req["sus"]) * self.su_def["su_nodes"]:
                raise RefArchError(f"give sus or nodes, not both ({req['sus']} SU x {self.su_def['su_nodes']} = "
                                   f"{int(req['sus']) * self.su_def['su_nodes']} != nodes {req['nodes']})")
            req["nodes"] = int(req["sus"]) * self.su_def["su_nodes"]
        if not req.get("nodes"):
            raise RefArchError("request needs sus (scalable units) or nodes (GPU nodes; NVL72: racks)")
        if req["pack_basis"] not in ("design", "nameplate", "distribution"):
            raise RefArchError("pack_basis must be design, nameplate or distribution")
        self.popts = dict(req["power"], nameplate_rule=req["nameplate_rule"])
        self.arch_lf = (self.arch.get("facility") or {}).get("liquid_fraction") or None
        self._pw = {}
        if req.get("add_pdus") is None:
            req["add_pdus"] = not self.project
        self.devices, self.cables, self.racks = [], [], []
        self.dev = {}
        self.checks = []

    # ---- equipment helpers
    def e(self, eid):
        if eid not in self.eq:
            gone = ((self.cat.get("subset") or {}).get("excluded") or {}).get(eid)
            if gone:
                raise NoCompliantItem(f"{eid!r} ({gone['vendor']}, {gone['category']}) is not in this build's "
                                      f"catalogue (subset by {gone['why']}). The search was not widened.")
            raise RefArchError(f"equipment {eid!r} not in the catalogue")
        return self.eq[eid]

    def ru(self, eid):
        return int(_num(self.e(eid).get("ru")) or 0)

    def power(self, eid):
        if eid not in self._pw:
            self._pw[eid] = equipment_power(self.e(eid), self.popts, self.arch_lf)
        return self._pw[eid]

    def pack_kw(self, eid):
        p = self.power(eid)
        return {"design": p["design_kw"], "nameplate": p["nameplate_kw"], "distribution": p["distribution_kw"]}[self.req["pack_basis"]]

    def weight(self, eid):
        return _num(self.e(eid).get("weight_kg")) or 0.0

    # ---- packing
    def rack_system(self):
        rs = (self.arch.get("node") or {}).get("rack_system")
        if rs and self.e(self.node_eq).get("category", "").startswith(("it.rack", "it.gpu_server.rack_scale")):
            return rs
        return None

    def compute_layout(self, counts):
        """Nodes per compute rack from the pack basis, the RU left and the architecture ceiling."""
        f = self.arch.setdefault("facility", {})
        req = self.req
        if req.get("rack_kw"):
            f["compute_rack_kw"] = req["rack_kw"]
        U = f.get("rack_u", 48)
        oob = self.arch.get("oob", {}).get("equipment", "nvidia-sn2201")
        top = [("generic-fibre-panel-1u-4cassette", "patch"), (oob, "oob-leaf")]
        extra = [(x["equipment"], x["role"]) for x in f.get("compute_rack_extra", [])]
        if self.rack_system():
            self.npr, self.npr_rule = 1, "rack-scale node: one per rack"
            return
        overhead = sum(self.pack_kw(x) for x, _ in top + extra)
        top_ru = sum(self.ru(x) for x, _ in top + extra)
        nru = max(1, self.ru(self.node_eq))
        by_ru = (U - top_ru) // nru
        npk = self.pack_kw(self.node_eq)
        limit = f.get("compute_rack_kw")
        if req.get("nodes_per_rack"):
            self.npr = int(req["nodes_per_rack"])
            self.npr_rule = "request nodes_per_rack"
        elif limit:
            by_kw = math.floor((limit - overhead) / npk + 1e-9) if npk > 0 else by_ru
            ceiling = by_ru if req.get("rack_kw") else min(by_ru, f.get("nodes_per_rack", by_ru))
            self.npr = max(1, min(by_kw, by_ru, ceiling))
            self.npr_rule = (f"min(by power: ({limit:g} - {overhead:.3f} overhead) / {npk:.3f} kW {req['pack_basis']} "
                             f"per node = {by_kw}, by RU: {by_ru}, architecture ceiling: {ceiling})")
            if npk <= 0:
                self.npr_rule += "; node power not published, packed by RU only"
        else:
            self.npr = max(1, min(by_ru, f.get("nodes_per_rack", by_ru)))
            self.npr_rule = "architecture nodes_per_rack (no rack power limit)"

    def auto_templates(self, counts):
        arch, f = self.arch, self.arch.get("facility", {})
        U = f.get("rack_u", 48)
        top = [{"u": U, "ru": 1, "equipment": "generic-fibre-panel-1u-4cassette", "role": "patch"}]
        oob = arch.get("oob", {}).get("equipment", "nvidia-sn2201")
        extra = f.get("compute_rack_extra", [])
        out = []

        def rack(prefix, i, slots, title, limit=None, zero_u=None):
            return {"id": prefix, "title": title, "rack_u": U, "quantity": 1, "derating": None, "dlc_capture": None,
                    "power_limit_kw": limit, "cabinets": {"cluster": [f"{prefix}{i:02d}"]}, "slots": slots,
                    "zero_u": list(zero_u or f.get("zero_u", {}).get(prefix, []))}

        nodes = counts.get("gpu-node", 0)
        rs = self.rack_system()
        if rs:
            for i in range(nodes):
                slots = list(top)
                for it in rs["items"]:
                    for u in it["u"]:
                        slots.append({"u": u, "ru": self.ru(it["equipment"]) or 1, "equipment": it["equipment"],
                                      "role": it["role"], "in_system": True})
                out.append(rack("C", i + 1, slots, f"compute, 1 x {self.e(self.node_eq).get('model')}",
                                f.get("compute_rack_kw"),
                                [dict(z, in_system=True) for z in rs.get("zero_u", [])]))
        else:
            npr, nru = self.npr, self.ru(self.node_eq)
            for i in range(math.ceil(nodes / npr)):
                slots = top + [{"u": U - 1, "ru": 1, "equipment": oob, "role": "oob-leaf"}]
                u = U - 1
                for x in extra:
                    u -= x["ru"]
                    slots.append({"u": u, "ru": x["ru"], "equipment": x["equipment"], "role": x["role"]})
                for _ in range(min(npr, nodes - i * npr)):
                    u -= nru
                    slots.append({"u": u, "ru": nru, "equipment": self.node_eq, "role": "gpu-node"})
                out.append(rack("C", i + 1, slots, f"compute, {npr} x {self.e(self.node_eq).get('model')}",
                                f.get("compute_rack_kw")))

        # workload extensions (e.g. VR RA: one MGX Vera C2 sandbox chassis per compute tray, 18 per rack)
        self.ext_counts, self.ext_notes = {}, []
        sel = self.req.get("extensions")
        n_comp = len(out)
        for x in arch.get("extensions") or []:
            if sel is not None and x["role"] not in sel:
                continue
            if not x.get("per_rack"):
                self.ext_notes.append({"role": x["role"], "status": "not sized",
                                       "basis": x.get("ratio") or "count not published"})
                continue
            n = int(x["per_rack"]) * n_comp
            self.ext_counts[x["role"]] = n
            ru_x = self.ru(x["equipment"]) or 1
            per = int(x.get("per_ext_rack") or x["per_rack"])
            per = max(1, min(per, (U - 2) // ru_x))
            for i in range(math.ceil(n / per)):
                slots = top + [{"u": U - 1, "ru": 1, "equipment": oob, "role": "oob-leaf"}]
                u = U - 1
                for _ in range(min(per, n - i * per)):
                    u -= ru_x
                    slots.append({"u": u, "ru": ru_x, "equipment": x["equipment"], "role": x["role"]})
                out.append(rack("X", i + 1, slots, f"{x['role']}: {per} x {self.e(x['equipment']).get('model')}"))
            self.ext_notes.append({"role": x["role"], "status": "added", "count": n, "racks": math.ceil(n / per),
                                   "basis": f"{x.get('ratio')} ({x.get('rack') or ''})"})

        def pack_items(items, cap):
            """Greedy top-down packing of (role, equipment, slot extras) under the rack's U and kW cap (an item larger
            than the cap still gets a rack of its own). Returns one slot list per rack."""
            items, racks_ = list(items), []
            while items:
                slots = top + [{"u": U - 1, "ru": 1, "equipment": oob, "role": "oob-leaf"}]
                u, kw_sum = U - 1, self.pack_kw(oob)
                placed = 0
                while items:
                    role, eid, xtra = items[0]
                    r = self.ru(eid)
                    if u - r < 1 or (placed and kw_sum + self.pack_kw(eid) > cap):
                        break
                    u -= r
                    kw_sum += self.pack_kw(eid)
                    slots.append(dict({"u": u, "ru": r, "equipment": eid, "role": role}, **xtra))
                    items.pop(0)
                    placed += 1
                racks_.append(slots)
            return racks_

        def fill(prefix, title, roles, cap):
            items = []
            for role in roles:
                eid = arch.get("role_equipment", {}).get(role)
                items += [(role, eid, {})] * counts.get(role, 0)
            for i, slots in enumerate(pack_items(items, cap), 1):
                out.append(rack(prefix, i, slots, title, cap))

        ncap = f.get("network_rack_kw", 30)
        k = 0
        for g in self.network_groups(counts, lambda items: len(pack_items(items, ncap)) == 1):
            parts = pack_items(g["items"], ncap)
            for j, slots in enumerate(parts, 1):
                k += 1
                mine = [s_ for s_ in slots if s_.get("role_index") is not None]
                sus = sorted({x for s_ in mine for x in g["sus_of"].get((s_["role"], s_["role_index"]), ())})
                fids = [x for x in g["fabrics"] if any(s_["role"] in g["fabric_roles"][x] for s_ in mine)]
                title, ttitle = self.network_title(g, fids, j, len(parts))
                t = rack("N", k, slots, title, ncap)
                t["type_title"] = ttitle
                t["network"] = {"tier": g["tier"], "scope": g["scope"], "group": g["group"], "su": g.get("su"),
                                "sus": sus, "fabrics": fids,
                                "roles": dict(Counter(s_["role"] for s_ in mine)),
                                "part": j, "parts": len(parts), "basis": g["basis"]}
                out.append(t)
        fill("M", "management and storage", [x["role"] for x in arch.get("fixed", [])], f.get("mgmt_rack_kw", 25))
        return out

    @staticmethod
    def network_title(g, fids, part=1, parts=1):
        """(title, type_title) of a network rack: tier, scope, the fabrics racked in it, part k of n of its group."""
        fw = list(dict.fromkeys(g["fword"][f_] for f_ in fids))
        fab = f"{' + '.join(fw)} fabric{'s' if len(fw) > 1 else ''}"
        T = {"leaf": "Leaf", "spine": "Spine", "core": "Core", "mixed": "Network"}[g["tier"]]
        if g["scope"] == "su":
            t, tt = f"{T} · SU {g['su']} ({fab})", f"{T} · one SU ({fab})"
        elif g["scope"] == "pod":
            ps = g["pod_sus"]
            t, tt = f"{T} · SUs {ps[0]}-{ps[-1]} ({fab})", f"{T} · one pod of {len(ps)} SUs ({fab})"
        elif g.get("all"):
            tiers = " + ".join(dict.fromkeys(x["tier"] for x in g["members"]))
            t = tt = f"{T} · all switches ({tiers}; {fab})"
        elif g["tier"] == "leaf":
            t = tt = f"{T} · cluster ({fab})"
        else:
            t = tt = f"{T} · {fab}"
        return (t + (f" · {part} of {parts}" if parts > 1 else "")), tt

    def network_groups(self, counts, fits_one=None):
        """Switches grouped into network racks by tier and scope (TOOLKIT section 4, racks[].network).

        Each leaf's SUs come from node_leaf_links, the same index math wire_fabrics cables from. A rail-optimised
        block that spans several SUs (block_nodes, or the SUs one leaf's downlinks hold) is a pod: every leaf whose
        SUs fall inside one pod is racked with that pod. Other leaves serving one SU go to that SU; a leaf pair that
        straddles an SU boundary goes to the SU holding most of its node links (racks[].network.sus lists every SU
        served). Leaves with no node links (e.g. storage-only leaves) are cluster leaves; spines and cores are
        cluster-wide. When every switch fits one rack (fits_one), one rack holds them all (group "all", scope
        cluster, tier mixed unless every switch has the same tier).
        Returns groups in rack order (SU and pod leaf groups by first SU, cluster leaves, spines, cores), each with
        items [(role, equipment, {role_index})] in fabric order then index order."""
        arch = self.arch
        variant = self.req.get("variant")
        fabs = [fb for fb in arch["fabrics"] if not (variant and fb.get("variant") not in (None, variant))]
        n_nodes = int(counts.get("gpu-node", 0))
        sn = int(arch["su"]["nodes"])
        words = {"inband": "in-band", "ns": "north-south"}
        fword = {fb["id"]: words.get(fb.get("role"), fb.get("role") or fb["id"]) for fb in fabs}
        forder = {fb["id"]: i for i, fb in enumerate(fabs)}
        tier_order = {"leaf": 0, "spine": 1, "core": 2}
        sw, seen, pods = [], set(), set()
        for fb in fabs:
            for tier in ("leaf", "spine", "core"):
                role = (fb.get("roles") or {}).get(tier)
                if not role or role in seen or not counts.get(role):
                    continue
                seen.add(role)
                n = int(counts[role])
                links = [Counter() for _ in range(n)]
                if tier == "leaf":
                    for i, _p, li, _lp, _x in node_leaf_links(fb, n_nodes, n, sn):
                        links[li][i // sn + 1] += 1
                    if fb.get("topology") == "rail-optimised":
                        pods.update(frozenset(c) for c in links if c)
                eid = arch.get("role_equipment", {}).get(role)
                for k in range(n):
                    sw.append({"tier": tier, "role": role, "index": k, "fabric": fb["id"], "eq": eid, "links": links[k]})
        # a pod = one rail-optimised block: the SU sets of its leaves overlap, so merge overlapping sets
        merged = []
        for P in sorted(pods, key=lambda x: (min(x), len(x))):
            hit = [m for m in merged if m & P]
            for m in hit:
                merged.remove(m)
            merged.append(frozenset(P.union(*hit)))
        pods = merged
        groups = {}

        def grp(key, **kw):
            if key not in groups:
                groups[key] = dict(kw, members=[])
            return groups[key]

        for x in sw:
            S = frozenset(x["links"])
            if x["tier"] != "leaf":
                g = grp((2, tier_order[x["tier"]], 0), tier=x["tier"], scope="cluster", group=x["tier"])
            elif not S:
                g = grp((1, 0, 0), tier="leaf", scope="cluster", group="leaf-cluster")
            else:
                inside = sorted((P for P in pods if S <= P), key=lambda P: (len(P), min(P)))
                if inside and len(inside[0]) > 1:
                    P = inside[0]
                    g = grp((0, min(P), len(P)), tier="leaf", scope="pod", group=f"leaf-pod-{min(P)}-{max(P)}", pod_sus=sorted(P))
                else:
                    home = min(S) if len(S) == 1 else max(sorted(S), key=lambda su: x["links"][su])
                    g = grp((0, home, 1), tier="leaf", scope="su", group=f"leaf-su-{home}", su=home)
            g["members"].append(x)
        out = []
        for key in sorted(groups):
            g = groups[key]
            g["members"].sort(key=lambda x: (forder[x["fabric"]], tier_order[x["tier"]], x["index"]))
            out.append(g)
        all_items = [(x["role"], x["eq"], {"role_index": x["index"]}) for g in out for x in g["members"]]
        if len(out) > 1 and fits_one and fits_one(all_items):
            members = [x for g in out for x in g["members"]]
            tiers = list(dict.fromkeys(x["tier"] for x in members))
            out = [{"tier": tiers[0] if len(tiers) == 1 else "mixed", "scope": "cluster", "group": "all", "all": True,
                    "members": members}]
        for g in out:
            m = g["members"]
            fids = sorted({x["fabric"] for x in m}, key=forder.get)
            g["fword"] = fword
            g["fabrics"] = fids
            g["fabric_roles"] = {f_: {x["role"] for x in m if x["fabric"] == f_} for f_ in fids}
            g["items"] = [(x["role"], x["eq"], {"role_index": x["index"]}) for x in m]
            g["sus_of"] = {(x["role"], x["index"]): sorted(x["links"]) for x in m}
            g["basis"] = ("derived: switches racked by tier and scope; a leaf's SUs from the fabric wiring rule "
                          "(node_leaf_links), racks packed top-down under facility.network_rack_kw and the rack U")
        return out

    def new_device(self, role, equipment, rack_id, u, ru, **kw):
        did = kw.pop("id", None)
        if not did:
            did = f"{rack_id}-U{u + ru - 1:02d}" if ru else f"{rack_id}-{role}-{sum(1 for d in self.devices if d['rack'] == rack_id and d['role'] == role and not d['ru']) + 1}"
        d = {"id": did, "role": role, "equipment": equipment, "rack": rack_id, "u": u, "ru": ru}
        d.update(kw)
        self.devices.append(d)
        self.dev[did] = d
        return d

    def pack(self, counts):
        project = self.project
        templates = (project or {}).get("templates") or self.arch.get("rack_templates")
        auto = False
        if not templates:
            templates = self.auto_templates(counts)
            auto = True
        placed = Counter()
        rs = self.rack_system()

        def instantiate(t, rack_id, pod=None):
            rack = {"id": rack_id, "template": t["id"], "title": t.get("title"), "rack_u": t.get("rack_u", 42),
                    "pod": pod, "derating": t.get("derating"), "dlc_capture": t.get("dlc_capture"),
                    "power_limit_kw": t.get("power_limit_kw"), "slots": [], "zero_u": []}
            for k_ in ("network", "type_title"):
                if t.get(k_) is not None:
                    rack[k_] = copy.deepcopy(t[k_])
            system = None
            if rs and any(s.get("in_system") for s in t["slots"]):
                system = self.new_device("gpu-node", self.node_eq, rack_id, 0, 0, id=f"{rack_id}-SYS", system=True,
                                         children=[])
                placed["gpu-node"] += 1
            for s in t["slots"]:
                role = s["role"]
                eid = s.get("equipment") or self.role_equipment(role)
                r = s.get("ru") or self.ru(eid)
                slot = {"u": s["u"], "ru": r, "equipment": eid, "role": role}
                counted = role in counts
                if counted and placed[role] >= counts[role] and not project and auto is False:
                    slot = {"u": s["u"], "ru": r, "equipment": "blank-1u", "role": "blank", "note": f"unfilled {role} slot"}
                elif role == "blank" or self.e(eid).get("category", "").startswith("it.passive"):
                    pass
                else:
                    extra = {}
                    if s.get("in_system") and system:
                        extra = {"parent": system["id"]}
                    child = bool(extra)
                    if s.get("role_index") is not None:
                        extra["role_index"] = s["role_index"]
                        slot["role_index"] = s["role_index"]
                    d = self.new_device(role, eid, rack_id, s["u"], r, **extra)
                    slot["device"] = d["id"]
                    if child:
                        system["children"].append(d["id"])
                    if counted:
                        placed[role] += 1
                rack["slots"].append(slot)
            for z in t.get("zero_u", []):
                for _ in range(z.get("qty", 1)):
                    extra = {"parent": system["id"]} if (z.get("in_system") and system) else {}
                    d = self.new_device(z["role"], z["equipment"], rack_id, 0, 0, **extra)
                    if extra:
                        system["children"].append(d["id"])
                    rack["zero_u"].append({"equipment": z["equipment"], "role": z["role"], "device": d["id"],
                                           "counted_in_sheet": z.get("counted_in_sheet", True)})
            if system:
                rack["system"] = system["id"]
            self.racks.append(rack)
            return rack

        if project or auto:
            for t in templates:
                names = []
                for pod, lst in (t.get("cabinets") or {}).items():
                    names += [(n, pod if project else None) for n in (lst or [])]
                if len(names) < t["quantity"]:
                    names += [(f"{t['id']}-{i + 1:02d}", None) for i in range(len(names), t["quantity"])]
                for n, pod in names[: t["quantity"]]:
                    instantiate(t, n, pod)
        else:
            for t in templates:
                prim = t["primary"]
                per = sum(1 for s in t["slots"] if s["role"] == prim)
                need = max(0, counts.get(prim, 0) - placed[prim])
                n = math.ceil(need / per) if per else t.get("quantity", 0)
                if t.get("quantity") is not None and not per:
                    n = t["quantity"]
                for i in range(n):
                    instantiate(t, f"{t.get('prefix', t['id'])}{i + 1:02d}")
        return placed

    def role_equipment(self, role):
        if role == "gpu-node":
            return self.node_eq
        for src in (self.project or {}).get("role_equipment", {}), self.arch.get("role_equipment", {}):
            if role in src:
                return src[role]
        raise RefArchError(f"no equipment for role {role}")

    def fill_blanks(self):
        """Every free U gets a blanking panel: 2U where the gap allows, else 1U, from the top down."""
        for r in self.racks:
            occ = set()
            for s in r["slots"]:
                occ.update(range(s["u"], s["u"] + s["ru"]))
            u = r["rack_u"]
            new = []
            while u >= 1:
                if u in occ:
                    u -= 1
                    continue
                if u - 1 >= 1 and (u - 1) not in occ:
                    new.append({"u": u - 1, "ru": 2, "equipment": "blank-2u", "role": "blank", "fill": True})
                    u -= 2
                else:
                    new.append({"u": u, "ru": 1, "equipment": "blank-1u", "role": "blank", "fill": True})
                    u -= 1
            r["slots"] = sorted(r["slots"] + new, key=lambda s: -s["u"])

    def add_rack_infra(self):
        """0U rack PDUs (A/B, sized on distribution kW) and a 0U manifold where the rack has liquid-cooled items and
        the template has none. Rack-scale systems bring their own busbar and manifolds."""
        pdu_eq = self.req["rack_pdu"]["equipment"]
        man_eq = (self.arch.get("facility") or {}).get("manifold") or self.req["manifold"]["equipment"]
        for r in self.racks:
            devs = [self.dev[s["device"]] for s in r["slots"] if s.get("device")]
            has_pdu = any(self.e(z["equipment"]).get("category", "").startswith("power.rack_pdu") for z in r["zero_u"]) or \
                any(self.e(d["equipment"]).get("category", "").startswith("power.rack_pdu") for d in devs)
            cord_devs = [d for d in devs if self.powered(d) and not d.get("parent")]
            if self.req["add_pdus"] and not has_pdu and cord_devs:
                dist = sum(self.power(d["equipment"])["distribution_kw"] for d in cord_devs)
                cap = _num(_get(self.e(pdu_eq), "capacity.power_kw")) or _num(_get(self.e(pdu_eq), "electrical.rating_kw")) or 0
                per_side = max(1, math.ceil(dist / cap)) if cap else 1
                lay = pdu_layout(self.e(pdu_eq))
                cords = [psu_info(self.e(d["equipment"])) for d in cord_devs]
                need = Counter(s_ for ci in cords for s_ in ci["sides"])
                if lay["outlets"]:
                    per_side = max(per_side, *(math.ceil(n_ / len(lay["outlets"])) for n_ in need.values()))
                n = max(int(self.req["rack_pdu"]["min_per_rack"]), 2 * per_side)
                for k in range(n):
                    d = self.new_device("rack-pdu", pdu_eq, r["id"], 0, 0, side="AB"[k % 2])
                    r["zero_u"].append({"equipment": pdu_eq, "role": "rack-pdu", "device": d["id"], "added": True,
                                        "basis": f"derived: {per_side} per side x 2 (A/B) for {dist:.2f} kW distribution / {cap:g} kW per PDU"})
            liquid = [d for d in devs if self.power(d["equipment"])["liquid_fraction"] > 0]
            has_man = any(self.e(z["equipment"]).get("category", "").startswith("cooling.manifold") for z in r["zero_u"])
            if liquid and not has_man and not self.project:
                d = self.new_device("dlc-manifold", man_eq, r["id"], 0, 0)
                r["zero_u"].append({"equipment": man_eq, "role": "dlc-manifold", "device": d["id"], "added": True})

    def powered(self, d):
        e = self.e(d["equipment"])
        cat = e.get("category", "")
        if d.get("system") or d.get("location") == "hall":
            return False
        if cat.startswith(("it.passive", "cooling.manifold", "power.busbar", "power.rack_pdu")) or d["role"] == "blank":
            return False
        if cat.startswith(("it.", "power.power_shelf")):
            return True
        return self.power(d["equipment"])["nameplate_kw"] > 0

    # ---- wiring
    def cable(self, kind, a, ap, b, bp, speed=None, medium=None, fabric=None, **kw):
        c = {"id": f"CBL-{len(self.cables) + 1:05d}", "kind": kind, "fabric": fabric, "a": a, "a_port": ap,
             "b": b, "b_port": bp, "speed_gbps": speed, "medium": medium, "length_m": None}
        c.update(kw)
        self.cables.append(c)
        return c

    def role_devices(self, role):
        """Devices of a role in fabric index order: network racks record each switch's index in its role
        (role_index) because they rack leaves by SU, not in index order; project templates keep device order."""
        l = [d for d in self.devices if d["role"] == role]
        return sorted(l, key=lambda d: d["role_index"] if d.get("role_index") is not None else len(l) + 10**6)

    def wire_fabrics(self, fabrics, su_nodes):
        nodes = [d for d in self.devices if d["role"] == "gpu-node"]
        for fab in fabrics:
            roles = fab["roles"]
            leaves = self.role_devices(roles.get("leaf")) if roles.get("leaf") else []
            spines = self.role_devices(roles.get("spine")) if roles.get("spine") else []
            if not leaves:
                continue
            sp = fab.get("node_port_speed_gbps")
            rail = fab.get("topology") == "rail-optimised"
            lsp = fab.get("plane_link_speed_gbps", sp) if rail else sp
            for i, port, li, lport, kw in node_leaf_links(fab, len(nodes), len(leaves), su_nodes):
                self.cable("data", nodes[i]["id"], port, leaves[li]["id"], lport, lsp, fab.get("medium"), fab["id"], **kw)
            if spines:
                up = fab.get("leaf_uplinks", 0)
                planes = fab.get("planes", 1)
                lpp, spp = len(leaves) // planes, len(spines) // planes
                per = up // spp if spp else 0
                for li, lf in enumerate(leaves):
                    p = li // lpp
                    k = 0
                    for sj in range(spp):
                        s_ = spines[p * spp + sj]
                        for j in range(per):
                            self.cable("data", lf["id"], f"up{k + 1}", s_["id"], f"p{(li % lpp) * per + j + 1}",
                                       fab.get("uplink_speed_gbps", fab.get("plane_link_speed_gbps", sp)),
                                       fab.get("medium"), fab["id"])
                            k += 1

    def wire_storage(self, fabrics):
        """Storage nodes to the storage fabric's leaves (else the converged / in-band fabric), ports round-robin."""
        fab = next((f for f in fabrics if f.get("role") == "storage"), None) or \
            next((f for f in fabrics if f.get("role") in ("converged", "inband")), None)
        if not fab:
            return
        leaves = self.role_devices((fab.get("roles") or {}).get("leaf"))
        nodes = [d for d in self.devices if d["role"] == "storage-node"]
        if not leaves or not nodes:
            return
        k = 0
        for d in nodes:
            e = self.e(d["equipment"])
            ports = [x for x in e.get("ports") or [] if x.get("fabric_role") in ("converged", "storage")]
            n = int(sum(_num(x.get("count")) or 0 for x in ports)) or 2
            spd = max([_num(x.get("speed_gbps")) or 0 for x in ports] or [0]) or None
            for j in range(n):
                lf = leaves[k % len(leaves)]
                k += 1
                self.cable("data", d["id"], f"stor{j + 1}", lf["id"], f"s{k}", spd, fab.get("medium"), fab["id"])

    def remap_system_ports(self, fabrics):
        """Rack-scale nodes are wired as one device; move each port to its tray (port k -> tray ceil(k / per_tray))."""
        rs = self.rack_system()
        if not rs:
            return
        pm = rs.get("port_map") or {}
        fab_role = {f["id"]: f.get("role") for f in fabrics}
        child_role = rs.get("tray_role", "compute-tray")
        trays = {d["id"]: [c for c in d["children"] if self.dev[c]["role"] == child_role]
                 for d in self.devices if d.get("system")}
        for c in self.cables:
            for end in ("a", "b"):
                did = c[end]
                if did not in trays:
                    continue
                per = pm.get(fab_role.get(c["fabric"]) or "")
                if not per:
                    continue
                m = re.match(r"^([A-Za-z-]+?)(\d+)(\..*)?$", c[end + "_port"])
                if not m:
                    continue
                k = int(m.group(2))
                t = trays[did][(k - 1) // per]
                c[end] = t
                c[end + "_port"] = f"{m.group(1)}{(k - 1) % per + 1}{m.group(3) or ''}"
                c["via_system"] = did

    def wire_oob(self, bf3_mode):
        oob_role = self.arch.get("oob", {}).get("leaf_role", "oob-leaf")
        rack_oob = defaultdict(list)
        for d in self.devices:
            if d["role"] == oob_role:
                rack_oob[d["rack"]].append(d)
        nport = Counter()

        def oob_port(rack_id):
            sws = rack_oob.get(rack_id)
            if not sws:
                return None, None
            # spread over the rack's OOB switches: least-used first, within each switch's 1G port count
            for sw in sorted(sws, key=lambda x: nport[x["id"]]):
                cap = sum(int(_num(p.get("count")) or 0) for p in self.e(sw["equipment"]).get("ports", [])
                          if p.get("fabric_role") in ("oob", "access") and (_num(p.get("speed_gbps")) or 0) <= 1) or 48
                if nport[sw["id"]] < cap:
                    nport[sw["id"]] += 1
                    return sw["id"], f"p{nport[sw['id']]}"
            sw = sws[-1]
            nport[sw["id"]] += 1
            return sw["id"], f"p{nport[sw['id']]}"

        for d in self.devices:
            if d["role"] == oob_role or d.get("system") or d.get("location") == "hall" or not self.powered(d):
                continue
            e = self.e(d["equipment"])
            # IT items: one BMC/management port each (port lists often omit it); other powered items (power shelves,
            # in-rack CDUs) only when their port list names an oob port
            if not e.get("category", "").startswith("it.") and not any(
                    x.get("fabric_role") == "oob" for x in e.get("ports") or []):
                continue
            sw, p = oob_port(d["rack"])
            if not sw:
                continue
            self.cable("data", d["id"], "bmc", sw, p, 1, "cat6a", "oob")
            if bf3_mode == "dpu" and (d["role"] == "gpu-node" or d.get("parent")):
                cards = sum((_num(x.get("count")) or 0) for x in e.get("ports", [])
                            if x.get("fabric_role") == "converged" and "BlueField" in str(x.get("nic", "")))
                cards = int(cards // 2) or (1 if any(x.get("group") == "dpu-oob" for x in e.get("ports", [])) else 0)
                for k in range(cards):
                    sw, p = oob_port(d["rack"])
                    self.cable("data", d["id"], f"dpu{k}-oob", sw, p, 1, "cat6a", "oob")

    def wire_power(self):
        pdus = defaultdict(list)
        busbar = {}
        for d in self.devices:
            cat = self.e(d["equipment"]).get("category", "")
            if cat.startswith("power.rack_pdu"):
                pdus[d["rack"]].append(d)
            if cat.startswith("power.busbar"):
                busbar[d["rack"]] = d
        outlet = Counter()
        cord_devs = defaultdict(list)
        self.busbar_unmodelled = []
        for d in self.devices:
            if not self.powered(d):
                continue
            e = self.e(d["equipment"])
            cat = e.get("category", "")
            if d.get("parent") and d["rack"] in busbar and not cat.startswith("it.network.switch.ethernet"):
                bb = busbar[d["rack"]]
                outlet[bb["id"]] += 1
                if cat.startswith("power.power_shelf"):
                    self.cable("power", d["id"], "dc-out", bb["id"], f"shelf{outlet[bb['id']]}", None, "busbar clip",
                               "busbar")
                else:
                    self.cable("power", d["id"], "busbar", bb["id"], f"tap{outlet[bb['id']]}", None, "busbar clip",
                               "busbar")
                continue
            if busbar_fed(e):
                self.busbar_unmodelled.append(d["id"])
                continue
            if not pdus.get(d["rack"]):
                continue
            cord_devs[d["rack"]].append(d)
        self.power_dist = self.cable_psus(pdus, cord_devs)

    # ---- power trains
    def assign_trains(self):
        """Each rack's feed trains. dual: two trains per rack, the pair chosen (per pod) to keep every train's load
        equal (2 trains: always the pair); from-trains: every train. PDU k of a rack takes the rack's train k mod n."""
        P = self.req["power"]
        T = list(P.get("trains") or ["A", "B"])
        self.trains = T
        mode = P.get("rack_feed") or "dual"
        pairs = []
        if len(T) >= 2:
            # round-robin rounds (circle method): each round is a perfect matching, so the cycle is balanced
            L = T + ([None] if len(T) % 2 else [])
            m = len(L)
            for rd in range(m - 1):
                for i in range(m // 2):
                    a, b = L[i], L[m - 1 - i]
                    if a and b:
                        pairs.append(tuple(sorted((a, b), key=T.index)))
                L = [L[0]] + [L[-1]] + L[1:-1]
        load = defaultdict(float)
        self.rack_trains = {}
        for r in self.racks:
            pod = r.get("pod") or "cluster"
            kw_ = r["totals"]["design_kw"]
            if mode == "from-trains" or len(T) < 2:
                tr = list(T)
            else:
                best = min(range(len(pairs)), key=lambda i: (max(load[(pod, t)] for t in pairs[i]),
                                                             sum(load[(pod, t)] for t in pairs[i]), i))
                tr = list(pairs[best])
                pairs.append(pairs.pop(best))   # rotate so ties take the next pair
            for t in tr:
                load[(pod, t)] += kw_ / len(tr)
            self.rack_trains[r["id"]] = tr
            r["power_trains"] = tr
            k = 0
            for z in r["zero_u"]:
                if self.e(z["equipment"]).get("category", "").startswith("power.rack_pdu"):
                    d = self.dev[z["device"]]
                    d["feed_slot"] = d.get("side") or "AB"[k % 2]
                    d["side"] = tr[k % len(tr)]
                    d["train"] = d["side"]
                    k += 1
            for s_ in r["slots"]:
                d = self.dev.get(s_.get("device"))
                if d and self.e(d["equipment"]).get("category", "").startswith("power.rack_pdu"):
                    d["side"] = d["train"] = tr[k % len(tr)]
                    k += 1

    def cable_psus(self, pdus, cord_devs):
        """PSU cords to PDU outlets. Each PSU goes to its feed side (the vendor's grouping where the catalogue has it,
        else alternating A/B); within a side, to the PDU with the least load, on the least-loaded phase with a free
        outlet that takes the cord. Then per-phase and per-branch loads, normal and with either feed lost."""
        dist = {"pdus": [], "devices": [], "checks": [], "rule": (
            "PSU to feed side: vendor grouping (electrical.psu.feed_groups) where catalogued, else alternating "
            "A/B by PSU number; within a side: least-loaded PDU, then least-loaded branch and phase with a free outlet that "
            "takes the cord; load per cord = device design kW / cords (normal), / surviving cords (one feed lost)")}
        dist["trains"] = list(self.trains)
        dist["topology"] = self.req["power"].get("topology")
        dist["rack_feed"] = self.req["power"].get("rack_feed")
        self.train_dev = []          # (pod, row-later, rack, {train: cords}, cords, design kW) per device
        for rid, devs in cord_devs.items():
            plist = pdus[rid]
            rtr = self.rack_trains.get(rid) or list(self.trains)
            side_of = {p["id"]: (p.get("side") or rtr[k % len(rtr)]) for k, p in enumerate(plist)}
            lay = {p["id"]: pdu_layout(self.e(p["equipment"])) for p in plist}
            used = defaultdict(set)
            load = defaultdict(float)                       # (pdu, phase) -> kW normal
            fail = defaultdict(float)                       # (pdu, phase) -> kW with the other feed lost
            bload, bfail = defaultdict(float), defaultdict(float)
            for d in devs:
                e = self.e(d["equipment"])
                pi = psu_info(e)
                dkw = self.dp[d["id"]]["design_kw"]
                n = len(pi["ids"])
                # PSU feed: vendor/alternating slot A/B -> the rack's first/second train; with more trains per rack,
                # PSUs (all inlets of one PSU together) rotate over the rack's trains
                if len(rtr) <= 2:
                    sides = [rtr[(ord(x) - 65) % len(rtr)] for x in pi["sides"]]
                else:
                    sides = [rtr[(k // pi["per"]) % len(rtr)] for k in range(len(pi["ids"]))]
                cnt = Counter(sides)
                rec = {"device": d["id"], "equipment": d["equipment"], "psus": n, "active_needed": pi["active"],
                       "redundancy": pi["redundancy"], "grouping_basis": pi["basis"], "trains": dict(cnt),
                       "feed_loss": {}}
                for lost in sorted(cnt, key=lambda t: self.trains.index(t) if t in self.trains else 99):
                    surv = n - cnt[lost]
                    ok = pi["active"] is None or surv >= pi["active"]
                    rec["feed_loss"][lost] = {"surviving_psus": surv, "ok": ok if pi["active"] else None}
                    if pi["active"] and not ok:
                        dist["checks"].append({"check": f"feed {lost} loss {d['id']}", "status": "WARN",
                                               "detail": f"train {lost} lost: {surv} PSUs left, {pi['active']} needed "
                                                         f"({pi['redundancy']})"})
                dist["devices"].append(rec)
                self.train_dev.append((d["rack"], dict(cnt), n, dkw))
                for psu_id, side, cord in zip(pi["ids"], sides, pi["cords"]):
                    cand = [p for p in plist if side_of[p["id"]] == side] or plist
                    best = None
                    for p in sorted(cand, key=lambda p: sum(v for (q, _), v in load.items() if q == p["id"])):
                        L = lay[p["id"]]
                        if not L["outlets"]:
                            best = (p, None)
                            break
                        free = [o for o in L["outlets"] if o["n"] not in used[p["id"]] and accepts(o["type"], cord)]
                        if free:
                            o = min(free, key=lambda o: (bload[(p["id"], o["branch"])], load[(p["id"], o["phase"])], o["n"]))
                            best = (p, o)
                            break
                    if best is None:
                        dist["checks"].append({"check": f"outlets {rid}", "status": "SHORT",
                                               "detail": f"no free outlet for {d['id']} {psu_id} ({cord}) on train {side}"})
                        continue
                    p, o = best
                    kw_n = dkw / max(1, n)
                    # worst single-train loss for this cord: another train of the device lost
                    kw_f = max([dkw / max(1, n - cnt[x]) for x in cnt if x != side] or [kw_n])
                    ph = o["phase"] if o else None
                    br = o["branch"] if o else None
                    load[(p["id"], ph)] += kw_n
                    fail[(p["id"], ph)] += kw_f
                    if br is not None:
                        bload[(p["id"], br)] += kw_n
                        bfail[(p["id"], br)] += kw_f
                    if o:
                        used[p["id"]].add(o["n"])
                    self.cable("power", d["id"], psu_id, p["id"], f"o{o['n']}" if o else "outlet", None,
                               f"{cord_plug(cord)}-{cord} cord", "power", psu=psu_id, pdu=p["id"],
                               outlet=o["n"] if o else None, outlet_type=o["type"] if o else None, branch=br, phase=ph,
                               side=side_of[p["id"]], cord=f"{cord_plug(cord)}-{cord}", load_kw=round(kw_n, 4),
                               load_kw_feed_loss=round(kw_f, 4))
            for p in plist:
                L = lay[p["id"]]
                phs = sorted({ph for (q, ph) in load if q == p["id"]} | set(L["phases"]), key=str)
                v = L["v_ln"]
                per = {str(ph): {"kw": round(load[(p["id"], ph)], 3), "kw_feed_loss": round(fail[(p["id"], ph)], 3),
                                 "a": round(load[(p["id"], ph)] * 1000 / v, 2) if v else None,
                                 "a_feed_loss": round(fail[(p["id"], ph)] * 1000 / v, 2) if v else None}
                       for ph in phs if ph is not None}
                vals = [x["kw"] for x in per.values()]
                imb = round((max(vals) - min(vals)) / max(vals), 4) if vals and max(vals) > 0 else 0.0
                brs = []
                for b, info in sorted(L["branches"].items()):
                    ia = bload[(p["id"], b)] * 1000 / (info["v"] or 1)
                    ib = bfail[(p["id"], b)] * 1000 / (info["v"] or 1)
                    brs.append({"branch": b, "phase": info["phase"], "rating_a": info["rating_a"], "a": round(ia, 2),
                                "a_feed_loss": round(ib, 2)})
                    if info["rating_a"] and ib > info["rating_a"]:
                        dist["checks"].append({"check": f"branch {p['id']} {b}", "status": "WARN",
                                               "detail": f"{ib:.1f} A with one feed lost > {info['rating_a']} A branch rating"})
                rated = L["phase_rating_a"]
                for ph, x in per.items():
                    if rated and x["a_feed_loss"] and x["a_feed_loss"] > rated:
                        dist["checks"].append({"check": f"phase {p['id']} {ph}", "status": "WARN",
                                               "detail": f"{x['a_feed_loss']:.1f} A with one feed lost > {rated} A rated"})
                dist["pdus"].append({"device": p["id"], "rack": rid, "equipment": p["equipment"], "side": side_of[p["id"]],
                                     "outlets_used": len(used[p["id"]]), "outlets": len(L["outlets"]) or None,
                                     "phases": per, "imbalance": imb, "branches": brs, "phase_rating_a": rated,
                                     "v_ln": v, "layout_basis": L["basis"], "train": side_of[p["id"]]})
        return dist

    def train_loads(self):
        """Per-train kW (cluster, per pod, per row), normal and with each single train lost; busway phase loads."""
        pd = getattr(self, "power_dist", None)
        if pd is None:
            return []
        T = list(self.trains)
        rack_by = {r["id"]: r for r in self.racks}
        loc = lambda rid: ((rack_by[rid].get("pod") or "cluster"), (rack_by[rid].get("position") or {}).get("row"))
        items = list(self.train_dev)
        # rack-scale systems (busbar-fed) draw from their rack's trains through the power shelves
        for r in self.racks:
            if r.get("system"):
                tr = self.rack_trains.get(r["id"]) or T
                items.append((r["id"], {t: 1 for t in tr}, len(tr), r["totals"]["design_kw"]))
        def tally(lost):
            out = defaultdict(float)
            for rid, cnt, n, dkw in items:
                pod, row = loc(rid)
                c_lost = cnt.get(lost, 0) if lost else 0
                for t, c in cnt.items():
                    if t == lost:
                        continue
                    share = dkw * c / max(1, n - c_lost)
                    for key in (("cluster", t), ("pod", pod, t), ("row", row, t)):
                        out[key] += share
            return out
        normal = tally(None)
        losses = {x: tally(x) for x in T}
        rating = _num(self.req["power"].get("train_rating_kw"))
        pick = lambda d_, scope: {k[-1] if scope == "cluster" else f"{k[1]}:{k[-1]}": round(v, 2)
                                  for k, v in sorted(d_.items(), key=str) if k[0] == scope}
        res = {"rating_kw": rating, "rating_basis": "request power.train_rating_kw" if rating else
               "no train rating in the request: report only",
               "normal": {"cluster": pick(normal, "cluster"), "pod": pick(normal, "pod"), "row": pick(normal, "row")},
               "n_minus_1": {}}
        checks = []
        for x, d_ in losses.items():
            cl = pick(d_, "cluster")
            worst_t = max(cl, key=cl.get) if cl else None
            res["n_minus_1"][x] = {"cluster": cl, "pod": pick(d_, "pod"), "row": pick(d_, "row"),
                                   "worst_train": worst_t, "worst_kw": cl.get(worst_t) if worst_t else None}
            if rating:
                for k, v in d_.items():
                    if k[0] == "pod" and v > rating:
                        checks.append({"check": f"train {k[-1]} with {x} lost", "status": "WARN",
                                       "detail": f"pod {k[1]}: {v:.1f} kW > train rating {rating:g} kW"})
        vals = list(res["normal"]["cluster"].values())
        res["imbalance"] = round((max(vals) - min(vals)) / max(vals), 4) if vals and max(vals) > 0 else 0.0
        # busway phase loads: the PDUs on each busway (tap-offs)
        bw = defaultdict(lambda: defaultdict(float))
        pdu_bw = {c["a"]: c["b"] for c in self.cables if c.get("fabric") == "feed"}
        for p in pd["pdus"]:
            b = pdu_bw.get(p["device"])
            if b:
                for ph, x in (p.get("phases") or {}).items():
                    bw[b][ph] += x["kw"]
        busways = []
        for b, phs in sorted(bw.items()):
            v_ = list(phs.values())
            busways.append({"busway": b, "train": self.dev[b].get("side") if b in self.dev else None,
                            "phases_kw": {k: round(v, 2) for k, v in sorted(phs.items())}, "kw": round(sum(v_), 2),
                            "imbalance": round((max(v_) - min(v_)) / max(v_), 4) if v_ and max(v_) > 0 else 0.0})
        pd["train_loads"] = res
        pd["busways"] = busways
        pd["checks"] += checks
        return checks

    def wire_nvlink(self):
        rs = self.rack_system()
        if not rs:
            return
        sw_role = rs.get("nvlink_switch_role", "nvlink-switch-tray")
        tray_role = rs.get("tray_role", "compute-tray")
        lanes = rs.get("nvlink_links_per_pair")
        for sysd in [d for d in self.devices if d.get("system")]:
            kids = [self.dev[c] for c in sysd["children"]]
            trays = [k for k in kids if k["role"] == tray_role]
            sws = [k for k in kids if k["role"] == sw_role]
            for i, t in enumerate(trays):
                for j, s in enumerate(sws):
                    self.cable("nvlink", t["id"], f"nvl{j + 1}", s["id"], f"t{i + 1}", None,
                               rs.get("nvlink_medium", "NVLink copper spine (cable cartridge)"), "nvlink",
                               links=lanes)

    def wire_liquid(self):
        by_rack = defaultdict(list)
        for d in self.devices:
            by_rack[d["rack"]].append(d)
        for r in self.racks:
            devs = by_rack[r["id"]]
            mans = [d for d in devs if self.e(d["equipment"]).get("category", "").startswith("cooling.manifold")]
            if not mans:
                continue
            liquid = [d for d in devs if not d.get("system") and self.power(d["equipment"])["liquid_fraction"] > 0
                      and not self.e(d["equipment"]).get("category", "").startswith("cooling")]
            cdus_in_rack = [d for d in devs if self.e(d["equipment"]).get("category", "").startswith("cooling.cdu.in_rack")]
            n = Counter()
            for d in liquid:
                for k, side in enumerate(("supply", "return")):
                    m = mans[k % len(mans)]
                    n[(m["id"], side)] += 1
                    self.cable("pipe", m["id"], f"{side}{n[(m['id'], side)]}", d["id"], f"lq-{side}", None, "coolant (TCS)",
                               "liquid", flow=side)
            for k, m in enumerate(mans):
                if cdus_in_rack:
                    cdu = cdus_in_rack[k % len(cdus_in_rack)]["id"]
                else:
                    cdu = self.rack_cdu.get(r["id"])
                if not cdu:
                    continue
                sides = ("supply", "return") if len(mans) == 1 else (("supply",) if k % 2 == 0 else ("return",))
                for side in sides:
                    self.cable("pipe", cdu, f"tcs-{side}-{r['id']}", m["id"], f"header-{side}", None, "coolant (TCS)",
                               "liquid", flow=side)

    def wire_feeds(self):
        """PDU inputs and power-shelf AC inputs to the tap-offs of their train's busway in the rack's row."""
        tap = Counter()
        for r in self.racks:
            row = (r.get("position") or {}).get("row")
            if row is None:
                continue
            feeders = [d for d in self.devices if d["rack"] == r["id"] and (
                self.e(d["equipment"]).get("category", "").startswith("power.rack_pdu") or
                self.e(d["equipment"]).get("category", "").startswith("power.power_shelf"))]
            rtr = self.rack_trains.get(r["id"]) or list(self.trains)
            shelves = [d for d in feeders if self.e(d["equipment"]).get("category", "").startswith("power.power_shelf")]
            for k, d in enumerate(feeders):
                if d in shelves:
                    # shelves split into contiguous groups, one per rack train (top half / bottom half for 2 trains)
                    side = rtr[min(len(rtr) - 1, shelves.index(d) * len(rtr) // max(1, len(shelves)))]
                    d["train"] = side
                else:
                    side = d.get("side") or rtr[k % len(rtr)]
                bw = self.busway.get((row, side))
                if not bw:
                    continue
                tap[bw] += 1
                self.cable("power", d["id"], "input", bw, f"t{tap[bw]}", None, "tap-off unit + cord", "feed", side=side)

    # ---- totals
    def device_power(self, d, rack):
        p = dict(self.power(d["equipment"]))
        p["basis"] = dict(p["basis"])
        if d.get("parent") and self.rack_system():
            z = {k: 0.0 for k in ("nameplate_kw", "design_kw", "distribution_kw", "to_liquid_kw", "to_air_kw")}
            p.update(z)
            p["max_demand_kw"] = None
            p["typical_kw"] = None
            p["basis"] = {"nameplate_kw": "derived: inside the rack-scale system; counted in the system's rack figure"}
            return p
        if rack.get("derating") is not None:
            der = float(rack["derating"])
            p["derating"] = der
            p["design_kw"] = p["nameplate_kw"] * (1 - der)
            p["basis"]["derating"] = f"published: template derating {der:g} applied to every item (project overlay)"
            p["basis"]["design_kw"] = f"derived: nameplate x (1 - {der:g})"
        if rack.get("dlc_capture") is not None:
            lf = float(rack["dlc_capture"])
            p["liquid_fraction"] = lf
            p["basis"]["to_liquid_kw"] = f"published: template DLC capture {lf:g} applied to every item (project overlay)"
        p["to_liquid_kw"] = p["design_kw"] * p["liquid_fraction"]
        p["to_air_kw"] = p["design_kw"] - p["to_liquid_kw"]
        return p

    def rack_totals(self, rack):
        devs = [d for d in self.devices if d["rack"] == rack["id"] and d.get("location") != "hall"]
        S = defaultdict(float)
        max_known, max_unknown, typ_known, typ_unknown = 0.0, [], 0.0, []
        for d in devs:
            p = self.dp[d["id"]]
            for k in ("nameplate_kw", "design_kw", "distribution_kw", "to_liquid_kw", "to_air_kw"):
                S[k] += p[k]
            if p["nameplate_kw"] > 0:
                if p["max_demand_kw"] is None:
                    max_unknown.append(d["equipment"])
                else:
                    max_known += p["max_demand_kw"]
                if p["typical_kw"] is None:
                    typ_unknown.append(d["equipment"])
                else:
                    typ_known += p["typical_kw"]
        name, design, dist = S["nameplate_kw"], S["design_kw"], S["distribution_kw"]
        n_pw = sum(1 for d in devs if self.dp[d["id"]]["nameplate_kw"] > 0)
        # weights: a rack-scale system counts as one item (its whole-rack weight), not as the sum of its trays
        in_sys = {d["id"] for d in devs if d.get("parent")}
        wt_items = [s_["equipment"] for s_ in rack["slots"] if s_.get("device") not in in_sys] + \
            [d["equipment"] for d in devs if d.get("system")]
        n_slot = len(wt_items)
        wt_unknown = [x for x in wt_items if _num(self.e(x).get("weight_kg")) is None]
        kg = sum(self.weight(x) for x in wt_items)
        z_items = [z["equipment"] for z in rack["zero_u"] if z.get("device") not in in_sys]
        z_unknown = [x for x in z_items if _num(self.e(x).get("weight_kg")) is None]
        kg_zero = sum(self.weight(x) for x in z_items)
        used = sum(s["ru"] for s in rack["slots"])
        blanked = sum(s["ru"] for s in rack["slots"] if s["role"] == "blank" and not s.get("fill"))
        fill = sum(s["ru"] for s in rack["slots"] if s.get("fill"))
        occ, clash = set(), []
        for s in rack["slots"]:
            for u in range(s["u"], s["u"] + s["ru"]):
                if u in occ or u < 1 or u > rack["rack_u"]:
                    clash.append(u)
                occ.add(u)
        lim = rack.get("power_limit_kw")
        pb = self.req["pack_basis"]
        packed = {"design": design, "nameplate": name, "distribution": dist}[pb]
        warn = []
        if lim and name > lim:
            warn.append(f"nameplate {name:.2f} kW > limit {lim} kW")
        if lim and dist > lim:
            warn.append(f"distribution sizing {dist:.2f} kW > limit {lim} kW")
        unpub = sorted({d["equipment"] for d in devs if self.powered(d) and not d.get("parent")
                        and d["power"]["nameplate_kw"] == 0})
        if unpub:
            warn.append(f"power not published for {', '.join(unpub)} (counted as 0 kW)")
        uniq = lambda xs: sorted(set(xs))
        return {
            "nameplate_kw": round(name, 4), "design_kw": round(design, 4), "distribution_kw": round(dist, 4),
            # a sum over items is reported only when every powered item has the figure; otherwise null, with the
            # partial sum and its coverage beside it
            "max_demand_kw": None if (max_unknown or not n_pw) else round(max_known, 4),
            "max_demand_kw_partial": round(max_known, 4) if max_unknown and max_known else None,
            "max_demand_coverage": f"{n_pw - len(max_unknown)} of {n_pw} items",
            "max_demand_unpublished": uniq(max_unknown),
            "typical_kw": None if (typ_unknown or not n_pw) else round(typ_known, 4),
            "typical_kw_partial": round(typ_known, 4) if typ_unknown and typ_known else None,
            "typical_coverage": f"{n_pw - len(typ_unknown)} of {n_pw} items",
            "typical_unpublished": uniq(typ_unknown),
            "weight_coverage": f"{n_slot - len(wt_unknown)} of {n_slot} items",
            "weight_unpublished": uniq(wt_unknown),
            "derating": round(1 - design / name, 4) if name else 0.0,
            "to_liquid_kw": round(S["to_liquid_kw"], 4), "to_air_kw": round(S["to_air_kw"], 4),
            "power_limit_kw": lim, "pack_basis": pb, "packed_kw": round(packed, 4),
            "basis": {
                "nameplate_kw": "derived: sum of item nameplates (usable PSU capacity at stated redundancy)",
                "max_demand_kw": ("derived: sum of published item maxima (all items published)" if not max_unknown else
                                  f"partial: {n_pw - len(max_unknown)} of {n_pw} items publish a maximum; total null, "
                                  f"partial sum in max_demand_kw_partial"),
                "typical_kw": ("derived: sum of item typicals (all items published)" if not typ_unknown else
                               f"partial: {n_pw - len(typ_unknown)} of {n_pw} items publish a typical; total null, "
                               f"partial sum in typical_kw_partial"),
                "weight_kg": ("derived: sum of item weights (a rack-scale system counts as its whole-rack weight)"
                              if not wt_unknown else f"partial: {n_slot - len(wt_unknown)} of {n_slot} items publish a "
                              f"weight; total null, partial sum in weight_kg_partial"),
                "derating": "derived: 1 - design / nameplate (weighted over items)",
                "design_kw": "derived: sum of item design loads",
                "distribution_kw": f"derived: nameplate x {self.req['power']['distribution_factor']:g}",
            },
            "weight_kg": None if wt_unknown else round(kg, 2),
            "weight_kg_partial": round(kg, 2) if wt_unknown else None,
            "weight_kg_incl_0u": None if (wt_unknown or z_unknown) else round(kg + kg_zero, 2),
            "weight_kg_incl_0u_partial": round(kg + kg_zero, 2) if (wt_unknown or z_unknown) else None,
            "weight_0u_unpublished": uniq(z_unknown),
            **self.rack_weights(rack, devs, wt_items, z_items, wt_unknown, z_unknown),
            "u_used": used, "u_blanked": blanked, "u_blank_fill": fill, "u_free": rack["rack_u"] - len(occ),
            "fit": ("RU CLASH " + ",".join(map(str, sorted(set(clash))))) if clash else
                   ("OVER LIMIT (design)" if lim and design > lim else "OK"),
            "warnings": warn,
        }


    def op_weight(self, eid):
        """Operating weight (with coolant) where published/estimated, else the dry weight; None when neither."""
        e = self.e(eid)
        w = (_get(e, "physical.weight") or {}) if isinstance(_get(e, "physical.weight"), dict) else {}
        op = _num(w.get("operating_kg"))
        return op if op is not None else _num(e.get("weight_kg"))

    def rack_weights(self, rack, devs, wt_items, z_items, wt_unknown, z_unknown):
        """Whole-rack weight: items + 0U items + empty frame (a rack-scale system's published weight includes its frame),
        dry and operating (with coolant where the item publishes an operating weight)."""
        system = next((d for d in devs if d.get("system")), None)
        frame_eq = self.req["hall"].get("rack_frame")
        if system:
            se = self.e(system["equipment"])
            inc = bool(_get(se, "physical.weight.includes_frame")) or bool(_num(_get(se, "physical.weight.rack_empty_kg")))
            frame_kg, frame_basis = 0.0, ("in the rack-scale system's weight" if inc else
                                          "rack-scale system: frame not added (system weight basis does not say)")
        elif frame_eq and frame_eq in self.eq:
            frame_kg = _num(self.e(frame_eq).get("weight_kg")) or 0.0
            frame_basis = f"{frame_eq}: {frame_kg:g} kg"
        else:
            frame_kg, frame_basis = 0.0, "no frame"
        items = wt_items + z_items
        unknown = wt_unknown + z_unknown
        dry = sum(self.weight(x) for x in items) + frame_kg
        op_unknown = [x for x in items if self.op_weight(x) is None]
        op = sum(self.op_weight(x) or 0.0 for x in items) + frame_kg
        liquid_no_op = sorted({x for x in items if self.power(x)["liquid_fraction"] > 0 and
                               _num(_get(self.e(x), "physical.weight.operating_kg")) is None})
        n = len(items)
        r2 = lambda v: round(v, 1)
        return {
            "weight_frame_kg": r2(frame_kg), "weight_frame_basis": frame_basis,
            "weight_rack_kg": None if unknown else r2(dry), "weight_rack_kg_partial": r2(dry) if unknown else None,
            "weight_operating_kg": None if op_unknown else r2(op),
            "weight_operating_kg_partial": r2(op) if op_unknown else None,
            "weight_operating_basis": ("items' operating weight (with coolant) where published or estimated, else dry"
                                       + (f"; coolant not included for {', '.join(liquid_no_op)}" if liquid_no_op else "")
                                       + (f"; partial: {n - len(op_unknown)} of {n} items" if op_unknown else "")),
        }

    def floor_loads(self):
        """Floor load per rack (own footprint and bay incl. half of each adjacent aisle), per rack type and per row."""
        h = self.req["hall"]
        fl = h.get("floor") or {}
        div = float(fl.get("point_divisor") or 3)
        rating = _num(fl.get("rating_kg_m2")) or ((_num(fl.get("rating_kpa")) or 0) * 1000 / 9.80665 or None)
        point_rating = _num(fl.get("point_load_kg"))
        bay_d = lambda r: r["position"]["d_mm"] + (h["cold_aisle_mm"] + h["hot_aisle_mm"]) / 2
        checks = []
        for r in self.racks:
            pos = r.get("position")
            t = r["totals"]
            if not pos:
                continue
            w = t["weight_operating_kg"]
            wp = w if w is not None else t["weight_operating_kg_partial"]
            fp = pos["w_mm"] * pos["d_mm"] / 1e6
            bay = pos["w_mm"] * bay_d(r) / 1e6
            sysd = next((d for d in self.devices if d["rack"] == r["id"] and d.get("system")), None)
            rr_src = self.e(sysd["equipment"]) if sysd else self.e(h["rack_frame"]) if h.get("rack_frame") in self.eq else {}
            rack_rating = _num(_get(rr_src, "physical.floor_load.rack_rating_kg"))
            t["floor"] = {
                "footprint_m2": round(fp, 3), "bay_m2": round(bay, 3),
                "kg_m2": round(w / fp, 0) if w is not None else None,
                "kg_m2_partial": round(wp / fp, 0) if w is None and wp else None,
                "kg_m2_bay": round(w / bay, 0) if w is not None else None,
                "kg_m2_bay_partial": round(wp / bay, 0) if w is None and wp else None,
                "point_load_kg": round(w / div, 0) if w is not None else None,
                "point_load_kg_partial": round(wp / div, 0) if w is None and wp else None,
                "partial_basis": (None if w is not None else
                                  "partial: some items have no published weight (see weight_unpublished, "
                                  "weight_0u_unpublished); figures are lower bounds"),
                "point_divisor": div, "rack_rating_kg": rack_rating,
                "basis": (f"operating weight / rack footprint ({pos['w_mm']:g} x {pos['d_mm']:g} mm); bay adds half of the "
                          f"cold and hot aisles; point load = total / {div:g} (NVIDIA DG-11301-001 Table 17 uses /3)"),
            }
            f = t["floor"]
            if rating and f["kg_m2"] and f["kg_m2"] > rating:
                checks.append({"check": f"floor: rack {r['id']}", "status": "WARN",
                               "detail": f"{f['kg_m2']:g} kg/m2 on its footprint > floor rating {rating:g} kg/m2 "
                                         f"(bay {f['kg_m2_bay']:g})"})
            if point_rating and f["point_load_kg"] and f["point_load_kg"] > point_rating:
                checks.append({"check": f"floor: rack {r['id']} point load", "status": "WARN",
                               "detail": f"{f['point_load_kg']:g} kg per foot > {point_rating:g} kg"})
            if rack_rating and w and w > rack_rating:
                checks.append({"check": f"floor: rack {r['id']} frame rating", "status": "WARN",
                               "detail": f"operating {w:g} kg > rack static rating {rack_rating:g} kg"})
        for row in self.hall["rows"]:
            rs = [r for r in self.racks if r["id"] in row["racks"]]
            ws = [r["totals"]["weight_operating_kg"] for r in rs]
            area = (row["x1"] - row["x0"]) * (row["y1"] - row["y0"] + (h["cold_aisle_mm"] + h["hot_aisle_mm"]) / 2) / 1e6
            known = sum(w for w in ws if w is not None)
            row["weight_operating_kg"] = None if any(w is None for w in ws) else round(known, 1)
            row["weight_operating_kg_partial"] = round(known, 1) if any(w is None for w in ws) else None
            row["weight_coverage"] = f"{sum(1 for w in ws if w is not None)} of {len(ws)} racks"
            row["kg_m2_row"] = round(known / area, 0) if area and row["weight_operating_kg"] is not None else None
            row["kg_m2_row_partial"] = round(known / area, 0) if area and row["weight_operating_kg"] is None else None
            row["floor_basis"] = "row operating weight / row length x (rack depth + half of each adjacent aisle); CDUs not included"
        self.hall["floor"] = {"rating_kg_m2": rating, "point_load_kg": point_rating, "kind": fl.get("kind"),
                              "point_divisor": div, "status": "checked" if (rating or point_rating) else
                              "report only (no floor rating in the request)"}
        return checks


    def bom_counts(self):
        bom = Counter(s["equipment"] for r in self.racks for s in r["slots"])
        bom.update(z["equipment"] for r in self.racks for z in r["zero_u"])
        bom.update(d["equipment"] for d in self.devices if d.get("system") or d.get("location") == "hall")
        fr = self.req["hall"].get("rack_frame")
        if fr and fr in self.eq:
            bom.update(fr for r in self.racks if not r.get("system"))
        return bom

    # ---- hall
    def plan_hall(self):
        h = self.req["hall"]
        f = self.arch.get("facility") or {}
        node = self.e(self.node_eq)
        env = node.get("envelope_mm") or {}
        rack_scale = node.get("category", "").startswith(("it.rack", "it.gpu_server.rack_scale"))
        W = h["rack_w_mm"] or f.get("rack_w_mm") or (_num(env.get("w")) if rack_scale and _num(env.get("w")) else 600)
        D = h["rack_d_mm"] or f.get("rack_d_mm") or (max(1200, _num(env.get("d")) or 0) if rack_scale else 1200)
        liquid_racks = {d["rack"] for d in self.devices if d.get("rack") and not d.get("system")
                        and self.power(d["equipment"])["liquid_fraction"] > 0
                        and not self.e(d["equipment"]).get("category", "").startswith("cooling")}
        has_liquid = bool(liquid_racks)
        cont = h["containment"] or "hac"
        P, CA, HA = h["perimeter_mm"], h["cold_aisle_mm"], h["hot_aisle_mm"]
        order = list(self.racks)
        if h.get("row_order"):
            key = {k: i for i, k in enumerate(h["row_order"])}
            order.sort(key=lambda r: key.get(r["template"], key.get(re.sub(r"\d+$", "", r["id"]), len(key))))
        pods = []
        for r in order:
            pod = r.get("pod") or "cluster"
            if not pods or pods[-1][0] != pod:
                pods.append((pod, []))
            pods[-1][1].append(r)
        cdu_mode = h["cdu"]
        in_rack_cdu = any(self.e(d["equipment"]).get("category", "").startswith("cooling.cdu.in_rack") for d in self.devices)
        if cdu_mode == "auto":
            cdu_mode = "in-row" if (has_liquid and not in_rack_cdu) else "none"
        cdu_eq = h["cdu_equipment"]
        cdu_cap = None
        if cdu_mode == "in-row":
            ce = self.e(cdu_eq)
            cdu_cap = _num(_get(ce, "capacity.cooling_kw")) or _num(_get(ce, "cooling.capacity_kw"))
            cdu_w = _num((ce.get("envelope_mm") or {}).get("w")) or 1200
        rows, aisles, cdus = [], [], []
        self.rack_cdu = {}
        self.busway = {}
        self.busway_geom = {}
        self.hall_checks = []
        y = P + CA
        k = 0
        max_x = 0
        Lmax = _num(h.get("max_row_length_mm"))
        clr = _num(h.get("row_end_clearance_mm")) or 0.0

        def n_cdus(chunk):
            """In-row CDUs a row needs: its heat to liquid over one CDU's capacity, plus the spares (0 without liquid)."""
            if cdu_mode != "in-row" or not any(r["id"] in liquid_racks for r in chunk):
                return 0, 0.0
            lq_ = sum(r["totals"]["to_liquid_kw"] for r in chunk)
            return (max(1, math.ceil(lq_ / cdu_cap)) if cdu_cap else 1) + int(h["cdu_redundancy"]), lq_

        def row_len(chunk):
            return 2 * clr + len(chunk) * W + n_cdus(chunk)[0] * (cdu_w if cdu_mode == "in-row" else 0)

        split = []
        for pod, rs in pods:
            by_count = h["racks_per_row"] or math.ceil(len(rs) / math.ceil(len(rs) / h["max_racks_per_row"]))
            src = "racks_per_row" if h["racks_per_row"] else "max_racks_per_row"
            per = by_count

            def fits(n):
                return all(row_len(rs[i:i + n]) <= Lmax + 1e-6 for i in range(0, len(rs), n))

            if Lmax and not fits(per):
                # the count rule's split is too long: fewest rows whose even split keeps every row (racks + in-row
                # CDUs + both end clearances) within the length; one rack per row when even that does not fit
                n_rows = math.ceil(len(rs) / by_count)
                while True:
                    per = math.ceil(len(rs) / n_rows)
                    if per <= 1 or fits(per):
                        break
                    n_rows += 1
                src = "max_row_length_mm"
            split.append({"pod": pod, "racks": len(rs), "racks_per_row": per, "rows": math.ceil(len(rs) / per),
                          "count_rule": by_count, "constrained_by": src})
            for i in range(0, len(rs), per):
                chunk = rs[i:i + per]
                rid = chr(ord("A") + k) if k < 26 else f"R{k + 1}"
                front = "N" if k % 2 == 0 else "S"
                x = P + clr
                for j, r in enumerate(chunk):
                    r["position"] = {"row": rid, "index": j + 1, "x_mm": x, "y_mm": y, "w_mm": W, "d_mm": D,
                                     "rot_deg": 0 if front == "N" else 180, "front": front, "pod": pod}
                    x += W
                row_cdus = []
                n_cdu, lq = n_cdus(chunk)
                if n_cdu:
                    for c in range(n_cdu):
                        cid = f"CDU-{rid}{c + 1}"
                        cdus.append({"id": cid, "row": rid, "x_mm": x, "y_mm": y, "w_mm": cdu_w, "d_mm": D,
                                     "front": front, "equipment": cdu_eq,
                                     "basis": (f"derived: ceil({lq:.1f} kW row heat to liquid / {cdu_cap or 0:g} kW) + "
                                               f"{h['cdu_redundancy']} spare") + (
                                         "; row heat to liquid unknown (item power not published), minimum 1"
                                         if lq <= 0 else "")})
                        row_cdus.append(cid)
                        x += cdu_w
                    active = row_cdus[: max(1, len(row_cdus) - int(h["cdu_redundancy"]))]
                    for j, r in enumerate(chunk):
                        self.rack_cdu[r["id"]] = active[j * len(active) // len(chunk)]
                x_end = x
                x += clr
                max_x = max(max_x, x)
                bws = []
                trains = list(self.req["power"].get("trains") or ["A", "B"])
                nb = len(trains)
                lat = h.get("busway_lateral_from_front_frac")
                for k_s, s in enumerate(trains):
                    bid = f"BW-{rid}{s}"
                    self.busway[(rid, s)] = bid
                    if lat is None:
                        yy = y + D * (k_s + 1) / (nb + 1)
                    else:
                        off = (k_s - (nb - 1) / 2) * float(h.get("busway_spacing_mm") or 150)
                        f_ = float(lat) * D + off
                        yy = y + f_ if front == "N" else y + D - f_
                    self.busway_geom[bid] = {"x0": P, "x1": x, "y_mm": round(yy, 1)}
                    bws.append(bid)
                length = x - P
                rows.append({"id": rid, "pod": pod, "racks": [r["id"] for r in chunk], "cdus": row_cdus, "busways": bws,
                             "front": front, "aisle_front": "cold", "x0": P, "x1": x, "y0": y, "y1": y + D,
                             "length_mm": round(length, 1),
                             "length_parts": {"racks_mm": len(chunk) * W, "cdus_mm": round(x_end - P - clr - len(chunk) * W, 1),
                                              "end_clearance_mm": 2 * clr}})
                if Lmax and length > Lmax + 1e-6:
                    self.hall_checks.append({"check": f"hall: row {rid} length", "status": "FAIL",
                                             "detail": f"{length / 1000:.2f} m (racks {len(chunk)} x {W:g} mm + "
                                                       f"{len(row_cdus)} in-row CDUs + 2 x {clr:g} mm end clearance) > "
                                                       f"max_row_length_mm {Lmax:g}: one rack and its CDUs do not fit"})
                y += D
                if k % 2 == 0:
                    aisles.append({"id": f"HA{k // 2 + 1}", "kind": "hot", "x0": P, "y0": y, "x1": None, "y1": y + HA,
                                   "contained": cont == "hac", "rows": [rid]})
                    y += HA
                else:
                    aisles.append({"id": f"CA{k // 2 + 2}", "kind": "cold", "x0": P, "y0": y, "x1": None, "y1": y + CA,
                                   "contained": cont == "cac", "rows": [rid]})
                    y += CA
                k += 1
        if Lmax and not self.hall_checks:
            lr = max(rows, key=lambda r_: r_["length_mm"]) if rows else None
            self.hall_checks.append({"check": "hall: row length", "status": "OK",
                                     "detail": f"longest row {lr['id']} {lr['length_mm'] / 1000:.2f} m <= max_row_length_mm "
                                               f"{Lmax:g}; split by {', '.join(sorted({x['constrained_by'] for x in split}))}"
                                     if lr else "no rows"})
        # first cold aisle above row A; hot/cold aisles shared by the pair of rows on each side
        aisles.insert(0, {"id": "CA1", "kind": "cold", "x0": P, "y0": P, "x1": None, "y1": P + CA,
                          "contained": cont == "cac", "rows": [rows[0]["id"]] if rows else []})
        for a in aisles:
            a["x1"] = max_x
        for i, a in enumerate(aisles[1:], 1):
            nxt = rows[i]["id"] if i < len(rows) else None
            if nxt:
                a["rows"].append(nxt)
        extent = {"w": max_x + P, "d": y + P}
        hall = {"containment": cont, "containment_basis": "request" if h["containment"] else
                ("default hac (DLC/hybrid racks present)" if has_liquid else "default hac"),
                "rack_w_mm": W, "rack_d_mm": D, "rows": rows, "aisles": aisles, "cdus": cdus, "cdu_mode": cdu_mode,
                "busways": [dict({"id": b, "row": r, "side": s, "kind": "overhead busway"}, **self.busway_geom[b])
                             for (r, s), b in self.busway.items()],
                "busway_rule": ("one overhead run per power train per row over the rack footprints, x0..x1 = row extent; "
                                + ("trains spread evenly over the rack depth from the row's min-y edge (drawing placement, "
                                   "not sourced)" if h.get("busway_lateral_from_front_frac") is None else
                                   f"centred at {h['busway_lateral_from_front_frac']} of the rack depth from the rack "
                                   f"front, {h.get('busway_spacing_mm') or 150} mm apart (request)")),
                "extent_mm": extent, "area_m2": round(extent["w"] * extent["d"] / 1e6, 2),
                "max_row_length_mm": Lmax, "row_end_clearance_mm": clr,
                "row_split": split,
                "row_length_rule": ("row length = racks x rack width + in-row CDUs x CDU width + 2 x row_end_clearance_mm; "
                                    "the split takes the stricter of the rack count rule (racks_per_row, else "
                                    "max_racks_per_row) and max_row_length_mm (fewest rows of even length that fit)"),
                "prov": {"max_row_length_mm": ptag("user", ["request"]) if Lmax else ptag("derived", None, "not set: rows split by count only"),
                         "row_end_clearance_mm": (ptag("user", ["request"]) if h.get("row_end_clearance_mm") is not None
                                                  else ptag("allowance", None, "request default 0 mm: no end-of-row "
                                                            "clearance inside the row length; the hall perimeter "
                                                            "(perimeter_mm) is outside it")),
                         "length_mm": ptag("derived", None, "row_length_rule")},
                "origin": "hall corner; x east along rows, y south across rows; position = footprint corner at min x, min y",
                "cable_rule": (f"rack to rack: up from the device to the overhead tray ({h['tray_above_rack_mm']} mm above "
                               f"the rack top), manhattan |dx| + |dy| between rack centres, down to the far device, "
                               f"plus {h['service_loop_mm']} mm service loop per end, x (1 + {h['slack']:g}) slack; same "
                               f"rack: vertical distance + 2 loops, x slack; busway tap-off: device to tray height + 1 loop; "
                               f"lengths rounded up to 0.1 m")}
        for c in cdus:
            d = self.new_device("cdu", c["equipment"], None, 0, 0, id=c["id"], location="hall", row=c["row"])
        for b in hall["busways"]:
            self.new_device("busway", "generic-overhead-busway", None, 0, 0, id=b["id"], location="hall", row=b["row"],
                            side=b["side"])
        self.hall = hall
        return hall

    def lengths(self):
        h = self.req["hall"]
        pos = {r["id"]: r["position"] for r in self.racks if r.get("position")}
        rack_of = {r["id"]: r for r in self.racks}
        hallpos = {c["id"]: c for c in self.hall["cdus"]}
        loop, slack = h["service_loop_mm"], h["slack"]

        def z(d):
            if d.get("location") == "hall":
                return None
            u, ru = d.get("u") or 0, d.get("ru") or 0
            if not ru:
                return h["plinth_mm"] + rack_of[d["rack"]]["rack_u"] * U_MM / 2
            return h["plinth_mm"] + (u - 1 + ru / 2) * U_MM

        def xy(d):
            if d.get("location") == "hall":
                c = hallpos.get(d["id"])
                if c:
                    return c["x_mm"] + c["w_mm"] / 2, c["y_mm"] + c["d_mm"] / 2
                return None
            p = pos.get(d["rack"])
            return (p["x_mm"] + p["w_mm"] / 2, p["y_mm"] + p["d_mm"] / 2) if p else None

        for c in self.cables:
            a, b = self.dev.get(c["a"]), self.dev.get(c["b"])
            if not a or not b:
                continue
            if b.get("role") == "busway":
                tray = h["plinth_mm"] + rack_of[a["rack"]]["rack_u"] * U_MM + h["tray_above_rack_mm"]
                L = (tray - z(a) + loop)
            elif a.get("rack") and a.get("rack") == b.get("rack"):
                L = (abs(z(a) - z(b)) + 2 * loop) * (1 + slack)
            else:
                pa, pb = xy(a), xy(b)
                if not pa or not pb:
                    continue
                top = max(rack_of[x["rack"]]["rack_u"] for x in (a, b) if x.get("rack"))
                tray = h["plinth_mm"] + top * U_MM + h["tray_above_rack_mm"]
                za = z(a) if z(a) is not None else 0
                zb = z(b) if z(b) is not None else 0
                L = ((tray - za) + abs(pa[0] - pb[0]) + abs(pa[1] - pb[1]) + (tray - zb) + 2 * loop) * (1 + slack)
            c["length_m"] = math.ceil(L / 100.0 - 1e-9) / 10.0

    # ---- facility (CDCDP)
    def facility(self):
        F = self.req["facility"]
        it_design = sum(r["totals"]["design_kw"] for r in self.racks)
        it_name = sum(r["totals"]["nameplate_kw"] for r in self.racks)
        liq = sum(r["totals"]["to_liquid_kw"] for r in self.racks)
        air = sum(r["totals"]["to_air_kw"] for r in self.racks)
        area = F["floor_area_m2"] if F["floor_area_m2"] is not None else self.hall["area_m2"]
        area_basis = "request" if F["floor_area_m2"] is not None else "derived: hall extent of the floor plan"
        crit_in = float(F["critical_other_nameplate_kw"] or 0)
        L = []

        def line(n, item, calc, inp, kw):
            L.append({"n": n, "item": item, "calc": calc, "input": inp, "kw": round(kw, 4) if kw is not None else None})
            return kw

        l1 = line("#1", "Certified IT load-sizing", "sum of rack design loads", None, it_design)
        l2 = line("#2", "Critical load not in the sizing calculator (fire, security, monitoring, BMS)",
                  f"nameplate x {F['critical_other_factor']:g}", crit_in, crit_in * F["critical_other_factor"])
        l3 = line("#3", "Future loads", f"#1 x growth {F['growth']:g}", F["growth"], l1 * F["growth"])
        base = l1 + l2 + l3
        l4 = line("#4", "Peak power draw due to variation in critical loads", f"(#1 + #2 + #3) x {F['peak_factor']:g}",
                  F["peak_factor"], base * F["peak_factor"])
        l5 = line("#5", "UPS inefficiency and battery charging", f"(#1 + #2 + #3) x {F['ups_factor']:g}", F["ups_factor"],
                  base * F["ups_factor"])
        l6 = line("#6", "Lighting", f"m2 x {F['lighting_kw_per_m2']:g}", area, area * F["lighting_kw_per_m2"])
        l7 = line("#7", "Total power to support electrical demands", "#4 + #5 + #6", None, l4 + l5 + l6)
        l8a = line("#8a", "Liquid loop (DLC / TCS) plant power", f"heat to liquid x {F['liquid_plant_factor']:g}",
                   F["liquid_plant_factor"], liq * F["liquid_plant_factor"])
        l8b = line("#8b", "Air loop plant power", f"heat to air x {F['air_plant_factor']:g}", F["air_plant_factor"],
                   air * F["air_plant_factor"])
        l8 = line("#8", "Total power to support cooling demands", "#8a + #8b", None, l8a + l8b)
        l9 = line("#9", "Total facility power", "#7 + #8", None, l7 + l8)
        l10 = line("#10", "Electrical service requirement", f"#9 x {F['service_factor']:g}", F["service_factor"],
                   l9 * F["service_factor"])
        line("#11", "Regional AC voltage (V)", "input", F["voltage_v"], None)
        amps = l10 * 1000 / (F["voltage_v"] * F["sqrt3"]) if F["voltage_v"] else 0
        L.append({"n": "#12", "item": "Electrical service required from utility, amps",
                  "calc": f"(#10 x 1000) / (#11 x {F['sqrt3']:g})", "input": None, "a": round(amps, 2)})
        l13 = line("#13", "Whitespace load requiring generator back-up", f"#7 x {F['gen_whitespace_factor']:g}",
                   F["gen_whitespace_factor"], l7 * F["gen_whitespace_factor"])
        l14 = line("#14", "Cooling load requiring generator back-up", f"#8 x {F['gen_cooling_factor']:g}",
                   F["gen_cooling_factor"], l8 * F["gen_cooling_factor"])
        l15 = line("#15", "Size of generator", "#13 + #14", None, l13 + l14)
        r4 = lambda v: round(v, 4)
        return {
            "method": "CDCDP",
            "method_note": "CDCDP facility power method with the single cooling step split into a liquid and an air "
                           "loop for DLC. Factors are request inputs (request.facility); defaults are the method's.",
            "factors": dict(F, floor_area_m2=area), "floor_area_basis": area_basis,
            "lines": L,
            "it_design_kw": r4(l1), "it_nameplate_kw": r4(it_name), "critical_other_kw": r4(l2), "growth_kw": r4(l3),
            "peak_kw": r4(l4), "ups_losses_kw": r4(l5), "lighting_kw": r4(l6), "electrical_kw": r4(l7),
            "cooling_liquid_kw": r4(l8a), "cooling_air_kw": r4(l8b), "cooling_kw": r4(l8), "facility_kw": r4(l9),
            "service_kva": r4(l10), "service_kva_basis": "#9 x service factor; the method treats kW as kVA",
            "service_a": round(amps, 2), "generator_kw": r4(l15),
            "pue_indicative": round((l1 + l8) / l1, 4) if l1 else None,
            "pue_basis": "(IT design + cooling plant #8) / IT design",
            "facility_ratio": round(l9 / l1, 4) if l1 else None,
            "heat_to_liquid_kw": r4(liq), "heat_to_air_kw": r4(air),
            "heat_to_liquid_share": round(liq / l1, 4) if l1 else None,
        }

    # ---- rack types
    def rack_types(self):
        sigs, types = {}, []
        by_tmpl = Counter()
        for r in self.racks:
            sig = (r["template"], r["rack_u"], tuple((s["u"], s["ru"], s["equipment"], s["role"]) for s in r["slots"]),
                   tuple(sorted((z["equipment"], z["role"]) for z in r["zero_u"])), r.get("power_limit_kw"),
                   r.get("derating"), r.get("dlc_capture"),
                   tuple((r.get("network") or {}).get(k) for k in ("tier", "scope")))
            if sig not in sigs:
                by_tmpl[r["template"]] += 1
                tid = r["template"] if by_tmpl[r["template"]] == 1 else f"{r['template']}{by_tmpl[r['template']]}"
                t = {"id": tid, "template": r["template"], "title": r.get("type_title") or r.get("title"), "members": [],
                     "rack_u": r["rack_u"],
                     "slots": [{k: v for k, v in s.items() if k not in ("device", "role_index")} for s in r["slots"]],
                     "zero_u": [{"equipment": z["equipment"], "role": z["role"]} for z in r["zero_u"]],
                     "totals": {k: v for k, v in r["totals"].items()},
                     "power_limit_kw": r.get("power_limit_kw"),
                     "dlc_capture": (r["dlc_capture"] if r.get("dlc_capture") is not None else
                                     (round(r["totals"]["to_liquid_kw"] / r["totals"]["design_kw"], 4)
                                      if r["totals"]["design_kw"] else 0.0)),
                     "dlc_capture_basis": ("template DLC capture (project overlay)" if r.get("dlc_capture") is not None
                                           else "derived: rack to_liquid / design (weighted over items)")}
                sigs[sig] = t
                types.append(t)
            sigs[sig]["members"].append(r["id"])
            r["type"] = sigs[sig]["id"]
        for t in types:
            t["quantity"] = len(t["members"])
            t["member_ranges"] = ranges(t["members"])
            q = t["quantity"]
            tt = t["totals"]
            t["totals_all"] = {k: round(tt[k] * q, 4) for k in ("nameplate_kw", "design_kw", "distribution_kw",
                                                                 "to_liquid_kw", "to_air_kw", "weight_kg", "weight_rack_kg",
                                                                 "weight_operating_kg") if
                               isinstance(tt.get(k), (int, float))}
        return types


    # ---- software on the management servers (TOOLKIT.md section 9)
    def plan_software(self, fabrics):
        sreq = self.req.get("software")
        cat = self.cat.get("software") or {}
        if sreq is False or not cat:
            return None
        layers, tools = cat.get("layers") or [], cat.get("tools") or {}
        cp = self.arch.get("control_plane") or {}
        named = [t["tool"] for t in cp.get("tools") or []]
        quote = {t["tool"]: t.get("quote") for t in cp.get("tools") or []}
        over = (sreq or {}).get("stack") or {}
        lv = lambda t, L: ((tools.get(t) or {}).get("layers") or {}).get(L, {}).get("v")
        techs = " ".join(str(f.get("tech", "")) + " " + " ".join((f.get("roles") or {}).values()) for f in fabrics)
        cond = {"when-ib": "InfiniBand" in techs or "ib-" in techs or "XDR" in techs,
                "when-ethernet": "Spectrum" in techs or "Ethernet" in techs,
                "when-nvl72": bool(self.rack_system()), True: True, False: False}
        stack = {}
        for L in layers:
            lid = L["id"]
            if cond.get(L.get("required"), True) is False and L.get("required") is not False and lid not in over:
                stack[lid] = {"tool": None, "source": "not-applicable",
                              "basis": f"layer applies {L.get('required')}; not this architecture"}
                continue
            if lid in over:
                t = over[lid]
                if t not in tools:
                    raise RefArchError(f"software.stack[{lid}]: unknown tool {t!r}")
                stack[lid] = {"tool": t, "source": "request", "fills": lv(t, lid) or "not in its layer data"}
                continue
            # the RA's own layer assignment (control_plane.stack) first; else the first tool it names (in its order)
            # that fills the layer fully, else partially; other named tools that fill it are listed in `also`
            cands = [t for t in named if lv(t, lid) == "yes"] + [t for t in named if lv(t, lid) == "partial"]
            explicit = (cp.get("stack") or {}).get(lid)
            pick = explicit or (cands[0] if cands else None)
            if pick:
                stack[lid] = {"tool": pick, "source": "ra", "quote": quote.get(pick), "fills": lv(pick, lid),
                              "also": [t for t in cands if t != pick],
                              "basis": (f"the RA assigns {pick} to this function ({cp.get('source')})" if explicit else
                                        f"first tool the RA names ({cp.get('source')}) that fills {lid} per its layer "
                                        f"data: " + str(((tools[pick].get("layers") or {}).get(lid) or {}).get("basis", ""))[:300])}
            else:
                stack[lid] = {"tool": None, "source": "unspecified",
                              "basis": "the RA names no tool for this layer" if cp else "architecture has no control_plane entry"}
        checks = []
        for L in layers:
            req_ = cond.get(L.get("required"), False)
            if req_ and not stack[L["id"]]["tool"] and stack[L["id"]]["source"] != "not-applicable":
                checks.append({"check": f"layer {L['id']}", "status": "WARN",
                               "detail": f"required layer unspecified ({stack[L['id']]['basis']})"})
        if not (stack.get("kubernetes", {}).get("tool") or stack.get("scheduler", {}).get("tool")):
            checks.append({"check": "workload layer", "status": "WARN", "detail": "neither kubernetes nor scheduler has a tool"})
        # hosts: the layout's management devices, assigned to the RA's host roles in the order it lists them
        pool = defaultdict(list)
        for d in self.devices:
            pool[d["role"]].append(d)
        hosts, sizing = [], {}
        runs = defaultdict(list)
        for hr in cp.get("hosts") or []:
            avail = pool.get(hr.get("device_role") or "mgmt-node") or []
            q = hr.get("qty")
            take = avail[: q] if q is not None else list(avail)
            del avail[: len(take)]
            if q is not None and len(take) < q and not ((self.req.get("_overrides") or {}).get("counts") or {}).get(
                    "hypervisor"):
                checks.append({"check": f"hosts {hr['host_role']}", "status": "SHORT",
                               "detail": f"RA lists {q}, layout has {len(take)} free {hr.get('device_role')} devices"})
            for d in take:
                svcs = []
                for t in hr.get("services") or []:
                    tl = [L for L, v in stack.items() if v["tool"] == t] or [None]
                    nets = sorted({n for h in (tools.get(t) or {}).get("runs_on") or [] for n in (h.get("networks") or [])})
                    for L in tl:
                        svcs.append({"tool": t, "layer": L, "networks": nets or None, "ports": None})
                    runs[t].append(d["id"])
                hosts.append({"device": d["id"], "host_role": hr["host_role"], "rack": d["rack"],
                              "spec": hr.get("spec_published") or hr.get("spec"), "cpu_cores": hr.get("cpu_cores"),
                              "ram_gb": hr.get("ram_gb"), "disk_gb": hr.get("disk_gb"),
                              "networks": hr.get("networks"), "services": svcs})
                d["services"] = svcs
                d["host_role"] = hr["host_role"]
            sizing[hr["host_role"]] = hr.get("spec_published") or hr.get("spec")
        placed = set(runs)
        unplaced = [{"tool": v["tool"], "layer": L, "reason": "the RA does not say which host runs it"
                     if v["source"] == "ra" else "chosen by request; no host role assigned"}
                    for L, v in stack.items() if v["tool"] and v["tool"] not in placed]
        # HA and sizing against published minimums. A tool's rows apply by cluster size band (nodes_min/nodes_max,
        # counted as the devices with a BMC/OOB connection); scope control-plane-total rows count every control host.
        managed = len({c["a"] for c in self.cables if c["fabric"] == "oob"})
        def rows(t):
            out = []
            for x in (tools.get(t) or {}).get("runs_on") or []:
                if x.get("nodes_min") and managed < x["nodes_min"]:
                    continue
                if x.get("nodes_max") and managed > x["nodes_max"]:
                    continue
                out.append(x)
            return out
        ctl_hosts = [h for h in hosts if h["host_role"] != "ufm"]
        for t, devs in runs.items():
            for x in rows(t):
                if x.get("scope") == "control-plane-total":
                    if x.get("count_min") and len(ctl_hosts) < x["count_min"]:
                        checks.append({"check": f"control plane {t}", "status": "WARN",
                                       "detail": f"{len(ctl_hosts)} control-plane hosts; {x.get('role')} published as "
                                                 f"{x['count_min']} ({x.get('url')})"})
                elif x.get("count_ha") and len(devs) < x["count_ha"]:
                    checks.append({"check": f"HA {t}", "status": "WARN",
                                   "detail": f"{len(devs)} hosts run {t}; published HA count {x['count_ha']} ({x.get('role')})"})
        for h in hosts:
            need = {"cpu": 0.0, "ram_gb": 0.0, "disk_gb": 0.0}
            unknown, basis = [], []
            for t in sorted({s_["tool"] for s_ in h["services"]}):
                ro = [x for x in rows(t) if x.get("scope") != "control-plane-total"]
                if not ro or not any(x.get(k) for x in ro for k in need):
                    unknown.append(t)
                for k in need:
                    vals = [float(x[k]) for x in ro if isinstance(x.get(k), (int, float))]
                    if vals:
                        need[k] += max(vals)
                if ro:
                    basis.append(f"{t}: {ro[0].get('role')}")
            h["needs"] = {k: (v or None) for k, v in need.items()}
            h["needs"]["unpublished"] = unknown
            h["needs"]["basis"] = basis
            have = {"cpu": h.get("cpu_cores"), "ram_gb": h.get("ram_gb"), "disk_gb": h.get("disk_gb")}
            short = [f"{k} {have[k]:g} < {need[k]:g}" for k in need if need[k] and have[k] is not None and have[k] < need[k]]
            compared = [k for k in need if need[k] and have[k] is not None]
            if short:
                h["fit"] = "UNDERSIZED: " + ", ".join(short)
                checks.append({"check": f"host {h['device']} size", "status": "WARN", "detail": h["fit"]})
            elif compared:
                h["fit"] = "OK on " + ", ".join(compared) + (f"; minimums not published for {', '.join(unknown)}" if unknown else "")
            else:
                h["fit"] = "unknown: " + ("host spec not published" if not any(v is not None for v in have.values())
                                         else "tool minimums not published")
        for c in checks:
            c["check"] = "software: " + c["check"]
        return {"stack": stack, "hosts": hosts, "unplaced": unplaced, "sizing_basis": sizing,
                "hosts_basis": cp.get("hosts_basis"), "other_published_layouts": cp.get("other_published_layouts"),
                "control_plane_source": cp.get("source"), "managed_devices": managed, "checks": checks}



    # ---- provenance
    def provenance(self, layout):
        """Tag every figure family the layout exposes with {conf, src, note} (see TOOLKIT A status) and summarise."""
        allt = []
        flagged = []

        def keep(path, t):
            allt.append(t["conf"])
            if t["conf"] in ("estimate", "copied", "allowance", "unpublished", "user"):
                flagged.append({"path": path, **t})
            return t

        eq_tags = {}

        def etag(eid, field):
            k = (eid, field)
            if k not in eq_tags:
                e = self.e(eid)
                pv = (e.get("_prov") or {}).get(field)
                if pv:
                    eq_tags[k] = ptag(pv.get("conf"), pv.get("src"), pv.get("note"))
                elif field == "weight_kg" and e.get("weight_kg") is None:
                    eq_tags[k] = ptag("unpublished", None, "no weight in the catalogue")
                else:
                    eq_tags[k] = ptag(e.get("confidence") or "published", [s_.get("key") for s_ in e.get("sources") or []
                                                                         if isinstance(s_, dict)][:3] or None)
            return eq_tags[k]

        rs = self.rack_system() or {}
        rack_by = {r["id"]: r for r in self.racks}
        for d in self.devices:
            p = self.dp.get(d["id"]) or {}
            b = p.get("basis") or {}
            pv = {}
            for f in ("nameplate_kw", "max_demand_kw", "typical_kw", "derating", "design_kw", "to_liquid_kw"):
                if f in b:
                    pv[f] = ptag_basis(b[f])
            pv["weight_kg"] = etag(d["equipment"], "weight_kg")
            pv["ru"] = etag(d["equipment"], "ru")
            if d.get("location") == "hall":
                pv["position"] = ptag("derived", None, "hall plan rule (plan_hall)")
            elif d.get("parent") and rs:
                pv["u"] = ptag("estimate" if rs.get("estimate") else "copied", None, rs.get("source"))
            elif self.project:
                pv["u"] = ptag("published", ["project template"], "workbook rack layout as drawn")
            elif d.get("ru"):
                pv["u"] = ptag("derived", None, "generator packing rule (auto_templates)")
            else:
                pv["u"] = ptag("derived", None, "0U item")
            for k, t in (d.get("prov_user") or {}).items():
                pv[k] = t
            d["prov"] = pv
            for k, t in pv.items():
                keep(f"device:{d['id']}.{k}", t)
        for r in self.racks:
            devs = [d for d in self.devices if d.get("rack") == r["id"] and d.get("location") != "hall"]
            pwr = [d for d in devs if (self.dp.get(d["id"]) or {}).get("nameplate_kw", 0) > 0]
            t = r["totals"]
            tp = {f: pworst([d["prov"].get(f) for d in pwr]) for f in ("nameplate_kw", "design_kw", "max_demand_kw",
                                                                       "typical_kw", "to_liquid_kw")}
            tp["weight_kg"] = pworst([d["prov"].get("weight_kg") for d in devs])
            tp["weight_frame_kg"] = ptag("published" if t.get("weight_frame_kg") else "derived", None, t.get("weight_frame_basis"))
            tp["floor"] = ptag("derived", None, (t.get("floor") or {}).get("basis"))
            tp["position"] = ptag("derived", None, "hall plan rule; cabling/thermal placement when enabled")
            for k, u in (r.get("prov_user") or {}).items():
                tp[k] = u
            t["prov"] = tp
            for k, v in tp.items():
                keep(f"rack:{r['id']}.{k}", v)
        for ty in layout.get("rack_types") or []:
            m0 = rack_by.get((ty.get("members") or [None])[0])
            if m0:
                ty["totals"]["prov"] = m0["totals"]["prov"]
        layout["totals"]["prov"] = {f: pworst([{"conf": r["totals"]["prov"][f]["conf"]} for r in self.racks])
                                    for f in ("nameplate_kw", "design_kw", "max_demand_kw", "weight_kg")}
        # generated assignments and rule outputs
        for c in self.cables:
            if c["kind"] == "power" and c.get("outlet") is not None:
                c["prov"] = {"outlet": ptag("derived", None, "outlet-to-branch-to-phase map derived (not published)"),
                             "train": ptag("derived", None, "rack feed pair rule (power.rack_feed)")}
            elif c["kind"] in ("data", "nvlink", "pipe"):
                c["prov"] = {"route": ptag("derived", None, "wiring rule"), "length_m": ptag("derived", None, "routing rule")}
        for k, t in ((layout.get("hall") or {}).get("prov") or {}).items():
            keep(f"hall.{k}", t)
        fac = layout.get("facility") or {}
        uf = (self.req_in.get("facility") or {}) if hasattr(self, "req_in") else {}
        fac["prov"] = {k: (ptag("user", ["request"]) if k in uf else ptag("published", ["CDCDP method"], "method default"))
                       for k in (fac.get("factors") or {})}
        for k, v in fac["prov"].items():
            keep(f"facility.{k}", v)
        lvl_conf = {"recommended": "published", "minimum": "published", "services-own": "derived",
                    "estimate": "estimate", "unpublished": "unpublished"}
        for i in ((layout.get("mgmt") or {}).get("instances") or []):
            lv = str(i.get("level_used"))
            i["prov"] = ptag("copied" if lv.startswith("ra_spec:") else lvl_conf.get(lv, "derived"), i.get("src"), i.get("note"))
            keep(f"mgmt:{i['tool']}/{i['role']}#{i['n']}", i["prov"])
        req_used = getattr(self, "req_in", {}) or {}
        layout["request_provenance"] = {k: ("user" if k in req_used else "default") for k in self.req
                                        if not k.startswith("_") and k != "project"}
        flagged_u = {}
        for f in flagged:
            key = (f["path"].split(":")[0], f["path"].split(".")[-1], f["conf"], f.get("note"))
            flagged_u.setdefault(key, {"conf": f["conf"], "field": f["path"].split(".")[-1], "kind": key[0],
                                       "note": f.get("note"), "n": 0, "example": f["path"]})
            flagged_u[key]["n"] += 1
        layout["provenance_summary"] = {
            "counts": dict(Counter(allt)),
            "flagged": sorted(flagged_u.values(), key=lambda x: (CONF_ORDER.index(x["conf"]) if x["conf"] in CONF_ORDER
                                                                  else 9, -x["n"]))[:200],
            "shape": "{conf: published|vendor|derived|copied|estimate|allowance|user|unpublished, src, note}; sums: "
                     "{conf: worst-of, counts {conf: n}, user_overrides}",
        }
        layout["overrides"] = self.override_log

    # ---- after cabling.optimise: patch panels in structured mode, then re-freeze the totals
    def add_panels(self, layout):
        """Structured mode: where a rack needs more MPO panel RU than its patch slots, turn blank-fill U (top down)
        into 1U 72-port MPO panels, then land each trunked link's ends on panel ports (cables[].structured)."""
        st = layout.get("structured") or {}
        if st.get("mode") != "structured":
            return
        ppr = int(((self.cat.get("cabling_rules") or {}).get("structured") or {}).get("panel_ports_per_ru") or 72)
        rack_by = {r["id"]: r for r in self.racks}
        panel_ports = {}
        short = []
        for p in st.get("panels") or []:
            r = rack_by[p["rack"]]
            need = max(0, int(p["ru_needed"]) - int(p["ru_patch_existing"]))
            added = []
            for s_ in sorted([x for x in r["slots"] if x.get("fill")], key=lambda x: -x["u"]):
                if len(added) >= need:
                    break
                top = s_["u"] + s_["ru"] - 1
                d = self.new_device("patch-mpo", "generic-mpo-panel-1u-72", r["id"], top, 1)
                d["power"] = _round_power(self.power("generic-mpo-panel-1u-72"))
                self.dp[d["id"]] = self.power("generic-mpo-panel-1u-72")
                r["slots"].remove(s_)
                r["slots"].append({"u": top, "ru": 1, "equipment": "generic-mpo-panel-1u-72", "role": "patch-mpo",
                                   "device": d["id"], "added": "structured cabling"})
                if s_["ru"] == 2:
                    r["slots"].append({"u": s_["u"], "ru": 1, "equipment": "blank-1u", "role": "blank", "fill": True})
                added.append(f"{r['id']}-U{top:02d}")
            r["slots"].sort(key=lambda x: -x["u"])
            p["ru_added"] = len(added)
            p["panels_added"] = added
            p["ok"] = len(added) >= need
            if len(added) < need:
                short.append(f"{r['id']} needs {need - len(added)} more RU")
            existing = [f"{r['id']}-U{x['u'] + x['ru'] - 1:02d}" for x in r["slots"]
                        if x.get("role") == "patch" for _ in range(x["ru"])]
            panel_ports[r["id"]] = [(pid, k + 1) for pid in existing + added for k in range(ppr)]
        used = Counter()
        dev = {d["id"]: d for d in self.devices}
        for c in self.cables:
            sc = c.get("structured")
            if not sc:
                continue
            for end, key in (("a", "panel_a"), ("b", "panel_b")):
                rid = dev[c[end]]["rack"]
                lst = panel_ports.get(rid) or []
                k = used[rid]
                used[rid] += 1
                if k < len(lst):
                    sc[key], sc[key + "_port"] = lst[k][0], f"mpo{lst[k][1]}"
                else:
                    sc[key], sc[key + "_port"] = f"{rid}-PP", None
        if short:
            msg = "; ".join(short)
            layout["checks"].append({"check": "cabling: panel space", "status": "WARN",
                                     "detail": f"blank U do not give enough panel space: {msg}"})
        st["panel_rule"] = (f"MPO panels {ppr} ports per 1U (US Conec 1RU maximum) placed in blank-fill U from the "
                            f"top; ports assigned in cable order")

    def refreeze(self, layout):
        """Recompute what placement and panels changed: rack totals, floor load, rack types, BOM, weight totals."""
        for r in self.racks:
            pw = {k: r["totals"][k] for k in ("floor",) if k in r["totals"]}
            r["totals"] = self.rack_totals(r)
            r["totals"].update(pw)
        self.floor_loads()
        layout["rack_types"] = self.rack_types()
        bom = self.bom_counts()
        layout["bom"] = [{"equipment": k, "qty": v, "category": self.e(k).get("category"), "vendor": self.e(k).get("vendor"),
                          "model": self.e(k).get("model")} for k, v in sorted(bom.items())]
        for k in bom:
            if k not in layout["equipment"]:
                layout["equipment"][k] = {kk: vv for kk, vv in self.e(k).items() if kk != "_prov"}
                layout["equipment_power"][k] = _round_power(self.power(k))
        t = layout["totals"]
        T = lambda k: round(sum(r["totals"][k] for r in self.racks), 3)
        t["weight_kg"] = None if any(r["totals"]["weight_kg"] is None for r in self.racks) else T("weight_kg")
        t["weight_operating_kg"] = (None if any(r["totals"]["weight_operating_kg"] is None for r in self.racks)
                                    else T("weight_operating_kg"))
        t["u_blank_fill"] = sum(r["totals"]["u_blank_fill"] for r in self.racks)

    # ---- main
    def run(self):
        req, arch = self.req, self.arch
        nodes = int(req["nodes"])
        self.compute_layout(None)
        n_su, fabrics, counts, detail = size(arch, nodes, req.get("variant"))
        ov = req.get("_overrides") or {}
        if ov and not self.project:
            fixed_roles = {x["role"] for x in arch.get("fixed", [])}
            for role, n in (ov.get("counts") or {}).items():
                counts[role] = int(n)
                if role not in fixed_roles:
                    arch.setdefault("fixed", []).append({"role": role, "qty": 0, "note": "section 11 sizing"})
                arch.setdefault("role_equipment", {}).setdefault(role, "generic-mgmt-server-1u")
            for role, e in (ov.get("role_equipment") or {}).items():
                arch["role_equipment"][role] = e
        placed = self.pack(counts)
        self.fill_blanks()
        rack_by = {r["id"]: r for r in self.racks}
        self.dp = {}
        for d in self.devices:
            self.dp[d["id"]] = self.device_power(d, rack_by[d["rack"]])
        self.add_rack_infra()
        for d in self.devices:
            if d["id"] not in self.dp:
                self.dp[d["id"]] = self.device_power(d, rack_by[d["rack"]])
            d["power"] = _round_power(self.dp[d["id"]])
        for rec in self.override_log:
            kind, _, rest = rec["target"].partition(":")
            oid, _, path = rest.partition(".")
            if kind == "device" and oid in self.dev and path:
                if path.startswith("power.") and path.split(".", 1)[1] in self.dp[oid]:
                    f = path.split(".", 1)[1]
                    self.dp[oid] = dict(self.dp[oid], **{f: rec["value"]})
                    self.dp[oid]["basis"] = dict(self.dp[oid]["basis"], **{f: f"user: {rec.get('note') or 'request override'}"})
                    if f == "design_kw":
                        lf = self.dp[oid]["liquid_fraction"]
                        self.dp[oid].update(to_liquid_kw=rec["value"] * lf, to_air_kw=rec["value"] * (1 - lf))
                    self.dev[oid]["power"] = _round_power(self.dp[oid])
                else:
                    _set_path(self.dev[oid], path, rec["value"])
                self.dev[oid].setdefault("prov_user", {})[path] = ptag("user", rec.get("by"), rec.get("note"))
                rec["applied"] = True
            elif kind == "rack" and path:
                r = next((x for x in self.racks if x["id"] == oid), None)
                if r is not None:
                    _set_path(r, path, rec["value"])
                    r.setdefault("prov_user", {})[path] = ptag("user", rec.get("by"), rec.get("note"))
                    rec["applied"] = True
        for r in self.racks:
            r["totals"] = self.rack_totals(r)
        bf3_mode = req.get("bf3_mode") or arch["node"].get("bf3_mode_default", "nic")
        self.wire_fabrics(fabrics, arch["su"]["nodes"])
        self.remap_system_ports(fabrics)
        self.wire_storage(fabrics)
        self.wire_oob(bf3_mode)
        self.assign_trains()
        self.wire_power()
        self.wire_nvlink()
        hall = self.plan_hall()
        for d in self.devices:
            if d.get("location") == "hall":
                d["power"] = _round_power(self.power(d["equipment"]))
        floor_checks = self.floor_loads() + self.hall_checks
        self.wire_liquid()
        self.wire_feeds()
        train_checks = self.train_loads()
        self.lengths()
        types = self.rack_types()

        conn = defaultdict(Counter)
        for c in self.cables:
            conn[c["a"]][c["fabric"]] += 1
            conn[c["b"]][c["fabric"]] += 1
        for d in self.devices:
            d["connections_summary"] = dict(conn.get(d["id"], {}))

        bom = self.bom_counts()
        role_count = Counter(d["role"] for d in self.devices)
        checks = []
        recon = (self.project or {}).get("reconcile", {})
        counts = dict(counts)
        for proj_role, arch_roles in recon.items():
            counts[proj_role] = sum(counts.pop(r, 0) for r in arch_roles)
        for role, want in (getattr(self, "ext_counts", None) or {}).items():
            counts[role] = want
        for role, want in counts.items():
            have = role_count.get(role, 0)
            checks.append({"check": f"{role} count vs architecture rule", "architecture": want, "layout": have,
                           "status": "OK" if have == want else ("MORE" if have > want else "SHORT")})
        for r in self.racks:
            if r["totals"]["fit"] != "OK":
                checks.append({"check": f"rack {r['id']} fit", "status": r["totals"]["fit"]})
            for w in r["totals"]["warnings"]:
                checks.append({"check": f"rack {r['id']} power", "status": "WARN", "detail": w})
        assumed = sorted({d["equipment"] for d in self.devices
                          if "redundancy assumed" in str((self.dp.get(d["id"]) or {}).get("basis", {}).get("nameplate_kw"))})
        if assumed:
            checks.append({"check": "power: PSU redundancy assumed", "status": "INFO",
                           "detail": f"{', '.join(assumed)}: vendor gives PSU count and rating but no redundancy scheme; "
                                     f"nameplate assumes {self.req['power'].get('psu_redundancy_assumed')} "
                                     f"(half the PSUs carry the load, e.g. 2+2)"})
        if self.power(self.node_eq)["nameplate_kw"] == 0:
            checks.append({"check": "node power", "status": "WARN",
                           "detail": f"{self.node_eq}: no power figure published; racks packed by RU only, kW totals exclude nodes"})
        xcvr = Counter()
        for c in self.cables:
            if c["kind"] != "data" or c["fabric"] == "oob":
                continue
            ra = self.dev[c["a"]]["role"]
            switch_ends = 1 if (ra == "gpu-node" or self.dev[c["a"]].get("parent")) else 2
            if switch_ends == 1:
                xcvr[f"{c['fabric']}: endpoint-side single-port"] += 1
            xcvr[f"{c['fabric']}: switch-side twin-port"] += 0.5 * switch_ends
        node_e = self.e(self.node_eq)
        gpus_per = int(_num((node_e.get("gpus") or {}).get("count")) or 8)
        sd = self.su_def
        if nodes % sd["su_nodes"]:
            checks.append({"check": "partial SU", "status": "WARN",
                           "detail": f"{nodes} {sd['unit']} = {nodes / sd['su_nodes']:.2f} SU of {sd['su_nodes']}; the "
                                     f"fabric is sized for {n_su} whole SU. RA: {sd['partial_rule']}"})
        if sd.get("max") and n_su > sd["max"]:
            checks.append({"check": "SU count", "status": "WARN",
                           "detail": f"{n_su} SU > {sd['max']} ({sd['max_basis']})"})
        T = lambda k: round(sum(r["totals"][k] for r in self.racks), 3)
        totals = {
            "racks": len(self.racks), "gpu_nodes": role_count.get("gpu-node", 0),
            "gpus": role_count.get("gpu-node", 0) * gpus_per,
            "nameplate_kw": T("nameplate_kw"), "design_kw": T("design_kw"), "distribution_kw": T("distribution_kw"),
            "to_liquid_kw": T("to_liquid_kw"), "to_air_kw": T("to_air_kw"),
            "max_demand_kw": (None if any(r["totals"]["max_demand_kw"] is None for r in self.racks)
                              else round(sum(r["totals"]["max_demand_kw"] for r in self.racks), 3)),
            "max_demand_coverage": f"{sum(1 for r in self.racks if r['totals']['max_demand_kw'] is not None)} of "
                                   f"{len(self.racks)} racks fully published",
            "typical_kw": (None if any(r["totals"]["typical_kw"] is None for r in self.racks)
                           else round(sum(r["totals"]["typical_kw"] for r in self.racks), 3)),
            "typical_coverage": f"{sum(1 for r in self.racks if r['totals']['typical_kw'] is not None)} of "
                                f"{len(self.racks)} racks fully published",
            "weight_kg": (None if any(r["totals"]["weight_kg"] is None for r in self.racks)
                          else round(sum(r["totals"]["weight_kg"] for r in self.racks), 1)),
            "weight_kg_partial": round(sum(r["totals"]["weight_kg"] or r["totals"]["weight_kg_partial"] or 0
                                           for r in self.racks), 1),
            "weight_coverage": f"{sum(1 for r in self.racks if r['totals']['weight_kg'] is not None)} of "
                               f"{len(self.racks)} racks fully published",
            "weight_operating_kg": (None if any(r["totals"]["weight_operating_kg"] is None for r in self.racks)
                                    else round(sum(r["totals"]["weight_operating_kg"] for r in self.racks), 1)),
            "weight_operating_kg_partial": round(sum(r["totals"]["weight_operating_kg"] or
                                                     r["totals"]["weight_operating_kg_partial"] or 0 for r in self.racks), 1),
            "cables": dict(Counter(f"{c['fabric']}" for c in self.cables)),
            "cable_length_m": {k: round(v, 1) for k, v in sorted(
                Counter({c["fabric"]: 0 for c in self.cables}).items())},
            "transceivers_est": {k: math.ceil(v) for k, v in xcvr.items() if v},
            "u_blank_fill": sum(r["totals"]["u_blank_fill"] for r in self.racks),
        }
        lens = defaultdict(float)
        for c in self.cables:
            lens[c["fabric"]] += c["length_m"] or 0
        totals["cable_length_m"] = {k: round(v, 1) for k, v in lens.items()}
        fac = self.facility()
        checks += floor_checks
        pdt = getattr(self, "power_dist", None)
        if pdt is not None:
            pdt["rack_trains"] = dict(self.rack_trains)
        software = self.plan_software(fabrics)
        pdist = getattr(self, "power_dist", None)
        if pdist:
            # layout.checks gets one line per kind; the full list stays in power_distribution.checks
            groups = defaultdict(list)
            for c in pdist["checks"]:
                groups[c["check"].split(" ")[0]].append(c)
            for kind, cs in groups.items():
                if kind == "feed":
                    by_eq = Counter(self.dev[c["check"].split(" ")[-1]]["equipment"] for c in cs)
                    for eqid, n in by_eq.items():
                        ex = next(c for c in cs if self.dev[c["check"].split(" ")[-1]]["equipment"] == eqid)
                        checks.append({"check": f"power: feed loss {eqid}", "status": "WARN",
                                       "detail": f"{n} feed-loss cases ({n // 2 or 1} devices x A/B): {ex['detail']}"})
                else:
                    worst = max(cs, key=lambda c: _num(c["detail"]) or 0)
                    checks.append({"check": f"power: {kind}", "status": cs[0]["status"],
                                   "detail": f"{len(cs)} {kind} checks; worst {worst['check']}: {worst['detail']}"})
        if getattr(self, "busbar_unmodelled", None):
            checks.append({"check": "power: busbar-fed devices", "status": "WARN",
                           "detail": f"{len(self.busbar_unmodelled)} DC busbar-fed devices (e.g. {self.busbar_unmodelled[0]}); "
                                     f"the rack power shelves and busbar are not modelled for this architecture, no cords drawn"})
            if pdist is not None:
                pdist["busbar_fed_unmodelled"] = self.busbar_unmodelled
        if software:
            checks += software["checks"]
        eq_used = set(bom) | {d["equipment"] for d in self.devices}
        layout = {
            "schema": SCHEMA,
            "architecture": {k: arch[k] for k in ("id", "title", "publisher", "version", "date", "url", "workload") if k in arch},
            "request": {k: v for k, v in req.items() if k != "project"},
            "sizing": {"nodes": nodes, "su": n_su, "su_nodes": arch["su"]["nodes"], "variant": req.get("variant"),
                       "sus": n_su, "sus_requested": req.get("sus"), "su_gpus": self.su_def["su_gpus"],
                       "su_unit": self.su_def["unit"], "gpus": totals["gpus"],
                       "partial_su": bool(nodes % arch["su"]["nodes"]),
                       "su_definition": self.su_def,
                       "node_equipment": self.node_eq, "bf3_mode": bf3_mode,
                       "project": self.project.get("project") if self.project else None,
                       "pack_basis": req["pack_basis"], "library": req["library"], "nameplate_rule": req["nameplate_rule"],
                       "nodes_per_rack": self.npr, "nodes_per_rack_rule": self.npr_rule,
                       "rack_system": bool(self.rack_system()),
                       "rack_system_estimate": bool((self.rack_system() or {}).get("estimate")),
                       "extensions": getattr(self, "ext_notes", [])},
            "fabric_sizing": detail,
            "fabric_roles": {fab["roles"][t]: {"fabric": fab["id"], "fabric_role": fab.get("role"), "tier": t,
                                               "tech": fab.get("tech")}
                             for fab in fabrics for t in ("leaf", "spine", "core") if t in fab.get("roles", {})},
            "role_counts": counts, "totals": totals, "checks": checks,
            "rack_types": types, "racks": self.racks, "devices": self.devices, "cables": self.cables,
            "hall": hall, "facility": fac, "software": software, "power_distribution": getattr(self, "power_dist", None),
            "bom": [{"equipment": k, "qty": v, "category": self.e(k).get("category"), "vendor": self.e(k).get("vendor"),
                     "model": self.e(k).get("model")} for k, v in sorted(bom.items())],
            "equipment": {k: {kk: vv for kk, vv in self.e(k).items() if kk != "_prov"} for k in sorted(eq_used)},
            "equipment_power": {k: _round_power(self.power(k)) for k in sorted(eq_used)},
            "private": bool(self.project and self.project.get("private")),
        }
        opt = req.get("optimise")
        if opt is None:
            opt = True
        if opt:
            cab = _cabling_module()
            copts = dict(req.get("cabling") or {})
            if "rules" not in copts and self.cat.get("cabling_rules"):
                copts["rules"] = self.cat["cabling_rules"]
            import sys as _sys
            if _sys.platform == "emscripten" and "iters" not in (copts.get("placement") or {}):
                # Pyodide (builder page): keep the browser responsive; request cabling.placement.iters overrides
                copts["placement"] = dict(copts.get("placement") or {}, iters=int(req.get("browser_iters") or 3000))
            if self.project and "enabled" not in (copts.get("placement") or {}):
                # project templates are drawn as the workbook places them; placement only when the request asks
                copts["placement"] = dict(copts.get("placement") or {}, enabled=False)
            layout = cab.optimise(layout, copts)
            self.add_panels(layout)
            self.refreeze(layout)
        # section 12: air-load placement on request, then the thermal block (status, hash, per-rack margins)
        try:
            th = _module("thermal")
        except ImportError:
            th = None
        if th is not None:
            treq = dict(req.get("thermal") or {})
            base = self.cat.get("thermal_config") or {}
            opts = _merge(base, {k: v for k, v in treq.items() if k not in ("optimise", "weights")})
            if treq.get("weights"):
                w = treq["weights"]
                opts = _merge(opts, {"placement": {k2: w[k1] for k1, k2 in (("air", "w_air"), ("cable", "w_cable")) if k1 in w}})
            if treq.get("optimise") and opt:
                th.place(layout, opts, req.get("cabling") or {})
                self.refreeze(layout)
            th.attach(layout, runs=req.get("thermal_runs"), cfg=th.config_from(opts))
        self.assign_su(layout)
        self.provenance(layout)
        lab = ontology_labels(layout)
        for d in self.devices:
            d["classes"] = sorted(lab[d["id"]])
        return layout

    def assign_su(self, layout):
        """SU membership: GPU nodes (and their trays) by node order (SU k = nodes (k-1)*su_nodes+1 .. k*su_nodes);
        switches whose node-facing links all come from one SU take it; racks take the SU of their devices
        (one SU -> int, several -> sorted list, none -> null: cluster-wide racks such as spines and management)."""
        sn = int(self.arch["su"]["nodes"])
        nodes = [d for d in self.devices if d["role"] == "gpu-node"]
        su_of = {}
        for i, d in enumerate(nodes):
            su_of[d["id"]] = i // sn + 1
            for c in d.get("children") or []:
                su_of[c] = i // sn + 1
        leaf_sus = defaultdict(set)
        for c in self.cables:
            if c["kind"] != "data" or c.get("fabric") == "oob":
                continue
            for a, b in ((c["a"], c["b"]), (c["b"], c["a"])):
                if a in su_of and b not in su_of:
                    leaf_sus[b].add(su_of[a])
        for d in self.devices:
            if d["id"] in su_of:
                d["su"] = su_of[d["id"]]
            elif len(leaf_sus.get(d["id"], ())) == 1:
                d["su"] = next(iter(leaf_sus[d["id"]]))
            else:
                d["su"] = None
        for r in self.racks:
            ss = sorted({d["su"] for d in self.devices if d["rack"] == r["id"] and d.get("su") and
                         (d["role"] == "gpu-node" or d["id"] in su_of or d["id"] in leaf_sus)})
            r["su"] = ss[0] if len(ss) == 1 else (ss or None)
            net = r.get("network")
            if net is not None:
                # the rack's planned SUs (node_leaf_links, before racking) against the SUs its cables actually serve
                wired = sorted({x for d in self.devices if d["rack"] == r["id"] for x in leaf_sus.get(d["id"], ())})
                if wired != net.get("sus"):
                    layout["checks"].append({"check": f"network rack {r['id']} SUs", "status": "WARN",
                                             "detail": f"planned SUs {net.get('sus')} but wired {wired}; "
                                                       f"racks[].network.sus set to the wired SUs"})
                    net["sus"] = wired
        layout["sizing"]["su_rule"] = ("racks[].su / devices[].su: GPU nodes by order in blocks of su_nodes; a switch takes "
                                       "the SU when all its node links come from one SU; racks with several SUs list them; "
                                       "null = cluster-wide (spines, management, storage)")


# ---------------------------------------------------------------- management plane and storage sizing (TOOLKIT section 11)

RA_FAMILY_SPEC = {"nvidia-enterprise-ra-hgx-b300": "nv-era-hgx-cp", "nvidia-enterprise-ra-gb300-nvl72": "nv-era-nvl72-cp",
                  "nvidia-dgx-basepod": "nv-basepod-cp", "nvidia-enterprise-ra-vera-rubin-nvl72": "nv-sp-rubin-cp"}
_SPEC_KEYS = ("cpu_cores", "ram_gb", "disk_gb")


def _spec_of(d):
    if not isinstance(d, dict):
        return None
    out = {k: _num(d.get(k)) for k in _SPEC_KEYS}
    return out if any(v is not None for v in out.values()) else None


def layout_dev_role(layout, did):
    return next((d["role"] for d in layout["devices"] if d["id"] == did), None)


def _scale(layout):
    devs = layout["devices"]
    eq = layout.get("equipment") or {}
    fr = layout.get("fabric_roles") or {}
    ib_roles = {r for r, f in fr.items() if any(x in str(f.get("tech") or "") for x in ("InfiniBand", "XDR", "NDR"))
                or r.startswith("ib-")}
    ib_fabrics = {fr[r]["fabric"] for r in ib_roles if r in fr}
    role_of = {d["id"]: d for d in devs}
    hca = sum(1 for c in layout["cables"] if c.get("fabric") in ib_fabrics and c["kind"] == "data"
              and role_of.get(c["a"], {}).get("role") not in ib_roles)
    ib_sw = sum(1 for d in devs if d["role"] in ib_roles)
    sw = sum(1 for d in devs if str((eq.get(d["equipment"]) or {}).get("category", "")).startswith(
        ("it.network.switch.ethernet", "it.network.switch.nvlink")))
    managed = len({c["a"] for c in layout["cables"] if c.get("fabric") == "oob"})
    trays = sum(1 for d in devs if d["role"] == "compute-tray")
    nodes = trays or sum(1 for d in devs if d["role"] == "gpu-node" and not d.get("system"))
    return {"nodes": nodes, "gpus": layout["totals"]["gpus"], "managed_devices": managed, "ib_nodes": hca + ib_sw,
            "switches": sw, "hosts": managed, "series": 25 * layout["totals"]["gpus"],
            "basis": {"nodes": "GPU servers (NVL72: compute trays)", "ib_nodes": "HCA ports on IB fabrics + IB switches",
                      "switches": "Ethernet + NVLink switches", "series": "25 DCGM series per GPU (dcgm-exporter default)",
                      "managed_devices": "devices with an OOB cable", "hosts": "= managed_devices"}}


def _pick_band(role, sc, ha):
    bands = role.get("bands") or []
    hits = []
    for b in bands:
        v = sc.get(b.get("by"))
        if v is None:
            hits.append(b)
            continue
        if (b.get("min") is None or v >= b["min"]) and (b.get("max") is None or v <= b["max"]):
            hits.append(b)
    if not hits:
        return (max(bands, key=lambda b: b.get("min") or 0) if bands else None), bool(bands)
    if ha:
        multi = [b for b in hits if ((b.get("count") or {}).get("ha") or 0) > 1]
        if multi:
            return multi[0], False
    return hits[0], False


def _resolve(role, band, level, arch_id, ra_specs, allow_est):
    """(spec, level_used, note). Order per sizing.yaml resolve_rule."""
    if band is None:
        est = _spec_of(role.get("estimate_spec"))
        if est and allow_est:
            return est, "estimate", role["estimate_spec"].get("basis")
        return None, "unpublished", role.get("not_published") or "no band published"
    if level == "minimum":
        s = _spec_of(band.get("minimum"))
        return (s, "minimum", None) if s else (None, "unpublished", "no minimum published")
    rec = band.get("recommended")
    if isinstance(rec, dict) and not _spec_of(rec) and rec:
        rec = next(iter(rec.values()))  # tiered (e.g. Grafana small/medium/large): first tier
    s = _spec_of(rec)
    if s:
        return s, "recommended", None
    ref = (band.get("ra_spec") or {}).get("ref")
    own = RA_FAMILY_SPEC.get(arch_id)
    for r in ([ref] if ref else []) + ([own] if own and own in (role.get("ra_spec_refs") or []) else []):
        s = _spec_of(ra_specs.get(r))
        if s:
            fam = "own RA family" if r == own else f"another NVIDIA RA ({ra_specs[r].get('ra')})"
            return s, f"ra_spec:{r}", f"recommended not published; {fam} control-plane server spec"
    s = _spec_of(band.get("minimum"))
    if s:
        return s, "minimum", "recommended not published, minimum used"
    est = _spec_of(role.get("estimate_spec"))
    if est and allow_est:
        return est, "estimate", role["estimate_spec"].get("basis")
    return None, "unpublished", role.get("not_published") or "no figure at any level"


CLUSTER_STACK_LAYERS = ("scheduler", "ai-platform")
CLUSTER_STACK_TOOLS = ("slurm", "runai", "kubernetes")
CLUSTER_STACK_RULE = ("cluster (workload) stack = roles in the scheduler or ai-platform layers, and the slurm, runai and "
                      "standalone kubernetes tools (Kubernetes inside a management role, e.g. Mission Control admin-k8s, "
                      "stays management). Not defined yet: listed as the RA's candidates, not sized or placed")


def _cluster_stack(tool, role):
    """True for a role of the cluster (workload) stack: Slurm, user Kubernetes / Run:ai, anything scheduling GPU nodes."""
    return tool in CLUSTER_STACK_TOOLS or (role or {}).get("layer") in CLUSTER_STACK_LAYERS


def plan_mgmt_storage(layout, req, cat):
    """Management instances, placement (bare metal or VMs on hypervisor hosts), servers and storage nodes, from a
    first-pass layout. Returns {mgmt, storage, overrides {counts, role_equipment}}."""
    sw = cat.get("software") or {}
    sizing, virt, srv = sw.get("sizing") or {}, sw.get("virtualisation") or {}, sw.get("mgmt_servers") or {}
    m = dict({"deploy": "bare-metal", "hypervisor": None, "sizing": "recommended", "ha": True, "server": None,
              "overcommit": {"cpu": 1.0, "ram": 1.0}, "failures_to_tolerate": 1, "allow_unstated": True,
              "allow_estimates": False, "extra_tools": []}, **(req.get("mgmt") or {}))
    arch_id = layout["architecture"]["id"]
    sc = _scale(layout)
    stack = {k: v.get("tool") for k, v in ((layout.get("software") or {}).get("stack") or {}).items() if v.get("tool")}
    hosted = [s_["tool"] for h in ((layout.get("software") or {}).get("hosts") or []) for s_ in h.get("services") or []]
    tools_used = list(dict.fromkeys(list(stack.values()) + hosted + list(m.get("extra_tools") or [])))
    stools = sizing.get("tools") or {}
    if "mission_control" in tools_used:
        # Mission Control's roles host BCM, Kubernetes, Run:ai, Slurm, NetQ, NMX-M and observability
        tools_used = [t for t in tools_used if t not in ("bcm", "kubernetes", "runai", "slurm", "netq_nvue", "nmx")]
    vs = {(x["tool"], x.get("role")): x for x in (virt.get("vendor_support") or [])}
    checks, instances, cluster_stack = [], [], []
    for t in tools_used:
        td = stools.get(t)
        if not td or not isinstance(td, dict):
            continue
        tv = (td.get("virtualisation") or {}).get("v")
        for role in td.get("roles") or []:
            if _cluster_stack(t, role):
                # the cluster (workload) stack is not defined yet: named as a candidate only, not sized or placed
                cluster_stack.append({"tool": t, "role": role["role"], "layer": role.get("layer"),
                                      "name": td.get("name") or t, "services": [x for x in role.get("services") or []
                                                                                if isinstance(x, str)],
                                      "ra_count": (role.get("count") or {}).get("ha") or (role.get("count") or {}).get("min"),
                                      "src": role.get("src")})
                continue
            band, beyond = _pick_band(role, sc, m["ha"])
            cnt = dict(role.get("count") or {}, **((band or {}).get("count") or {}))
            n = int((cnt.get("ha") if m["ha"] else None) or cnt.get("min") or 1)
            spec, lvl, note = _resolve(role, band, m["sizing"], arch_id, sizing.get("ra_specs") or {}, m["allow_estimates"])
            spec_kind = "physical-node" if str(lvl).startswith("ra_spec:") else "tool-requirement"
            if spec_kind == "physical-node" and m["deploy"] == "virtualised" and role.get("services"):
                own, used = {k: None for k in _SPEC_KEYS}, []
                for sv in role["services"]:
                    st_ = stools.get(sv) if isinstance(stools.get(sv), dict) else None
                    if not st_:
                        continue
                    r0 = (st_.get("roles") or [None])[0]
                    if not r0:
                        continue
                    b0, _ = _pick_band(r0, sc, m["ha"])
                    sp0, l0, _n0 = _resolve(r0, b0, m["sizing"], arch_id, sizing.get("ra_specs") or {}, m["allow_estimates"])
                    if sp0 and not str(l0).startswith("ra_spec:"):
                        if (b0 or {}).get("per") == "aggregate":
                            c0 = int(((r0.get("count") or {}).get("ha") if m["ha"] else None) or (r0.get("count") or {}).get("min") or 1)
                            sp0 = {k: (math.ceil(v / c0) if v else v) for k, v in sp0.items()}
                        for k in _SPEC_KEYS:
                            if sp0.get(k) is not None:  # a figure no service publishes stays None (not 0)
                                own[k] = (own[k] or 0.0) + sp0[k]
                        used.append(f"{sv}/{r0['role']} ({l0})")
                if used:
                    note = (f"VM sized from its services' own published requirements: {', '.join(used)}; the RA figure "
                            f"({lvl}) is a physical control-plane server spec")
                    spec, lvl, spec_kind = own, "services-own", "tool-requirement"
                else:
                    note = (note + "; " if note else "") + "physical-node figure used as the VM size (no tool requirement published)"
            if spec_kind == "physical-node" and m["deploy"] == "virtualised":
                checks.append({"check": f"VM size {t}/{role['role']}", "status": "WARN",
                               "detail": f"{lvl} is a physical control-plane server spec, not a VM requirement; carried as the VM size"})
            if spec and (band or {}).get("per") == "aggregate" and n > 1:
                spec = {k: (math.ceil(v / n) if v else v) for k, v in spec.items()}
                note = (note + "; " if note else "") + f"aggregate figure spread over {n} instances"
            rv = (role.get("virtualisation") or {}).get("v") or tv or (vs.get((t, role["role"])) or vs.get((t, None)) or {}).get("virtualised") or "unstated"
            dep = role.get("deploy")
            if dep in ("on-switch", "per-gpu-node"):
                placement = dep
            elif dep == "appliance-only" or rv in ("unsupported", "appliance-only"):
                placement = "appliance" if dep == "appliance-only" or rv == "appliance-only" else "bare-metal"
            else:
                placement = "vm" if m["deploy"] == "virtualised" else "bare-metal"
            if placement == "vm" and rv == "unstated":
                if not m["allow_unstated"]:
                    placement = "bare-metal"
                checks.append({"check": f"virtualised {t}/{role['role']}", "status": "WARN",
                               "detail": "vendor states no VM support" + ("" if m["allow_unstated"] else "; kept on bare metal")})
            if lvl != "recommended" and m["sizing"] == "recommended" and placement not in ("on-switch", "per-gpu-node"):
                checks.append({"check": f"spec {t}/{role['role']}", "status": "WARN",
                               "detail": f"level used {lvl}" + (f": {note}" if note else "")})
            if beyond:
                checks.append({"check": f"band {t}/{role['role']}", "status": "WARN",
                               "detail": "cluster beyond the published bands; largest band used"})
            for k in range(n):
                instances.append({"tool": t, "role": role["role"], "n": k + 1, "of": n, "layer": role.get("layer"),
                                  "band": {kk: (band or {}).get(kk) for kk in ("by", "min", "max")} if band else None,
                                  "level_used": lvl, "spec_kind": spec_kind, "spec": spec, "placement": placement,
                                  "virtualisation": rv,
                                  "networks": role.get("networks"), "src": (band or {}).get("src") or role.get("src"),
                                  "note": note})
    # ---- placement
    servers_cat = srv.get("servers") or []

    def fit(spec):
        for s in ([x for x in servers_cat if x["id"] == m["server"]] if m["server"] else servers_cat):
            if (spec.get("cpu_cores") or 0) <= (s.get("cores_max_total") or 0) and \
                    (spec.get("ram_gb") or 0) <= (s.get("ram_gb_64gb_dimms") or s.get("ram_gb_max") or 0):
                return s
        return None

    out = {"deploy": m["deploy"], "hypervisor": m["hypervisor"], "sizing": m["sizing"], "ha": m["ha"], "scale": sc,
           "instances": instances, "vms": [], "hypervisor_hosts": None, "servers": [], "checks": checks,
           "cluster_stack": {"status": "not defined", "candidates": cluster_stack, "rule": CLUSTER_STACK_RULE,
                             "ra_hosts": []}}
    counts, role_eq = {}, {}
    phys = [i for i in instances if i["placement"] in ("bare-metal", "appliance")]
    vms = [i for i in instances if i["placement"] == "vm"]
    if m["deploy"] == "virtualised":
        hv = next((h for h in virt.get("hypervisors") or [] if h["id"] == m["hypervisor"]), None)
        if not hv:
            raise RefArchError(f"mgmt.hypervisor {m['hypervisor']!r} not in catalogue/software/virtualisation.yaml")
        oc = m["overcommit"]
        dem = {k: sum((i["spec"] or {}).get(k) or 0 for i in vms) for k in _SPEC_KEYS}
        big = {k: max([(i["spec"] or {}).get(k) or 0 for i in vms] or [0]) for k in _SPEC_KEYS}
        host = fit({"cpu_cores": 0, "ram_gb": 0}) if not m["server"] else next(x for x in servers_cat if x["id"] == m["server"])
        # largest host from the catalogue when no server is named: the first that fits the largest VM + overhead
        ov = (hv.get("overhead") or {}).get("planning") or {}
        need_one = {"cpu_cores": big["cpu_cores"] + (ov.get("cpu_cores") or 0), "ram_gb": big["ram_gb"] + (ov.get("ram_gb") or 0)}
        host = fit(need_one) or host
        hc, hr = host.get("cores_max_total") or 0, host.get("ram_gb_64gb_dimms") or host.get("ram_gb_max") or 0
        cpu_cap, ram_cap = hc * oc.get("cpu", 1.0) - (ov.get("cpu_cores") or 0), hr * oc.get("ram", 1.0) - (ov.get("ram_gb") or 0)
        f = int(m["failures_to_tolerate"])
        reps = max([i["of"] for i in vms] or [1])
        hmin = ((hv.get("ha") or {}).get("min_hosts") or 1)
        H = max(hmin, math.ceil(dem["cpu_cores"] / cpu_cap) + f if cpu_cap > 0 else hmin,
                math.ceil(dem["ram_gb"] / ram_cap) + f if ram_cap > 0 else hmin, reps + f)
        cap = lambda k: {"vcpu": round(k * cpu_cap, 1), "ram_gb": round(k * ram_cap, 1)}
        out["hypervisor_hosts"] = {
            "hypervisor": hv["id"], "server": host["id"], "count": H,
            "per_host": {"cores": hc, "ram_gb": hr}, "overhead": dict(ov), "demand": {"vcpu": dem["cpu_cores"],
                                                                                    "ram_gb": dem["ram_gb"], "disk_gb": dem["disk_gb"]},
            "capacity": cap(H), "capacity_after_failure": cap(H - f), "quorum": {"min_hosts": hmin, "ok": H >= hmin},
            "scope": "management stack only: the cluster stack (" + (", ".join(sorted({f"{x['tool']}/{x['role']}" for x in
                     cluster_stack})) or "none named") + ") is not defined yet and is not sized onto these hosts",
            "basis": virt.get("host_rule", {}).get("hosts")}
        # VMs onto hosts: replicas of one role on distinct hosts, least-loaded first
        load = [0.0] * H
        for i in sorted(vms, key=lambda i: -((i["spec"] or {}).get("ram_gb") or 0)):
            taken = {v["host"] for v in out["vms"] if v["tool"] == i["tool"] and v["role"] == i["role"]}
            cand = [h for h in range(H) if f"HV{h + 1}" not in taken] or list(range(H))
            h = min(cand, key=lambda h: load[h])
            load[h] += (i["spec"] or {}).get("ram_gb") or 0
            i["host"] = f"HV{h + 1}"
            out["vms"].append({"name": f"{i['tool']}-{i['role']}-{i['n']}", "tool": i["tool"], "role": i["role"],
                               "vcpu": (i["spec"] or {}).get("cpu_cores"), "ram_gb": (i["spec"] or {}).get("ram_gb"),
                               "disk_gb": (i["spec"] or {}).get("disk_gb"), "host": i["host"]})
        if dem["cpu_cores"] > cap(H - f)["vcpu"] or dem["ram_gb"] > cap(H - f)["ram_gb"]:
            checks.append({"check": "hypervisor capacity", "status": "SHORT", "detail": "demand exceeds capacity after failure"})
        out["servers"].append({"model": host["id"], "count": H, "role": "hypervisor", "spec_needed": need_one,
                               "spec_ceiling": {"cpu_cores": hc, "ram_gb": hr}, "device_ids": []})
        counts["hypervisor"] = H
        counts["mgmt-node"] = 0
        role_eq["hypervisor"] = host["id"]
        # tools that stay physical run on the RA's own non-mgmt hosts where it names one (e.g. UFM appliances)
        for h in (layout.get("software") or {}).get("hosts") or []:
            if h["host_role"] == "ufm" or not str(h.get("device", "")).startswith(("M", "S")):
                svcs = {s_["tool"] for s_ in h["services"]}
                for i in phys:  # an appliance-only role is its own box, not a service on the RA's host
                    if i["tool"] in svcs and i["placement"] == "bare-metal":
                        i["host"] = h["host_role"]
        for i in phys:
            if not i.get("host") and i["placement"] == "bare-metal":
                i["host"] = "unplaced"
                checks.append({"check": f"physical {i['tool']}/{i['role']}", "status": "WARN",
                               "detail": "stays physical (vendor: no VM support) and the RA names no host for it"})
    else:
        # bare metal: the RA's host roles carry their services; other instances get their own server
        cp_hosts = (layout.get("software") or {}).get("hosts") or []
        by_role = defaultdict(list)
        for h in cp_hosts:
            by_role[h["host_role"]].append(h)
        on_host = set()
        # Mission Control roles sit on the RA host role of the same function, not on every host listing MC
        mc_host = {"bcm-head": ("bcm-head",), "admin-k8s": ("k8s-admin",), "user-k8s-runai": ("k8s-user", "k8s"),
                   "slurm": ("slurm", "slurm-login")}

        def on(i, hr_, svcs):
            if i["tool"] == "mission_control":
                return hr_ in mc_host.get(i["role"], ())
            return i["tool"] in svcs

        for hr_, hs in by_role.items():
            svcs = {s_["tool"] for s_ in hs[0]["services"]}
            need = {k: 0.0 for k in _SPEC_KEYS}
            for i in phys:
                if on(i, hr_, svcs) and i["placement"] == "bare-metal" and i["n"] == 1:
                    for k in _SPEC_KEYS:
                        need[k] += (i["spec"] or {}).get(k) or 0
            for i in phys:
                if on(i, hr_, svcs) and i["placement"] == "bare-metal" and id(i) not in on_host:
                    on_host.add(id(i))
                    i["host"] = hr_
            drole = layout_dev_role(layout, hs[0]["device"])
            if drole and drole != "mgmt-node":
                # the RA names this host's equipment (e.g. UFM appliances): keep it, report the need against it
                deq = next((d["equipment"] for d in layout["devices"] if d["id"] == hs[0]["device"]), None)
                out["servers"].append({"model": deq, "count": len(hs), "role": f"bare-metal:{hr_}", "ra_named": True,
                                       "spec_needed": need, "spec_ceiling": None, "device_ids": [h["device"] for h in hs],
                                       "basis": "equipment named by the architecture for this role"})
                continue
            s_ = fit(need)
            out["servers"].append({"model": s_["id"] if s_ else None, "count": len(hs), "role": f"bare-metal:{hr_}",
                                   "spec_needed": need, "spec_ceiling": {"cpu_cores": (s_ or {}).get("cores_max_total"),
                                                                         "ram_gb": (s_ or {}).get("ram_gb_64gb_dimms")},
                                   "device_ids": [h["device"] for h in hs]})
            if not s_:
                checks.append({"check": f"server fit {hr_}", "status": "WARN", "detail": f"no catalogue server meets {need}"})
        extra = [i for i in phys if id(i) not in on_host and i["placement"] == "bare-metal"]
        groups = defaultdict(list)
        for i in extra:
            groups[(i["tool"], i["role"])].append(i)
        n_extra = 0
        for (t, r), lst in groups.items():
            s_ = fit(lst[0]["spec"] or {})
            for i in lst:
                i["host"] = f"own server ({t}/{r})"
            out["servers"].append({"model": s_["id"] if s_ else None, "count": len(lst), "role": f"bare-metal:{t}/{r}",
                                   "spec_needed": lst[0]["spec"], "spec_ceiling": {"cpu_cores": (s_ or {}).get("cores_max_total"),
                                                                                   "ram_gb": (s_ or {}).get("ram_gb_64gb_dimms")},
                                   "device_ids": []})
            n_extra += len(lst)
        if n_extra:
            counts["mgmt-extra"] = n_extra
            ex_model = next((x["model"] for x in out["servers"] if x["role"].startswith("bare-metal:") and "/" in x["role"]
                             and x["model"]), None)
            if ex_model:
                role_eq["mgmt-extra"] = ex_model
        ra_models = [x["model"] for x in out["servers"] if x["role"].startswith("bare-metal:") and "/" not in x["role"]
                     and x["model"] and not x.get("ra_named")]
        if ra_models:
            # the RA's management nodes become the chosen model; with several models the largest need decides
            role_eq["mgmt-node"] = ra_models[0] if len(set(ra_models)) == 1 else max(
                set(ra_models), key=lambda mdl: next((x.get("cores_max_total") or 0) for x in servers_cat if x["id"] == mdl))
            if len(set(ra_models)) > 1:
                checks.append({"check": "server model", "status": "WARN",
                               "detail": f"host roles fit different models {sorted(set(ra_models))}; all mgmt-node devices "
                                         f"use {role_eq['mgmt-node']}"})
                for x in out["servers"]:
                    if x["role"].startswith("bare-metal:") and "/" not in x["role"] and not x.get("ra_named"):
                        x["model"] = role_eq["mgmt-node"]
    for i in instances:
        if i["placement"] == "appliance":
            out["servers"].append({"model": "appliance", "count": 1, "role": f"appliance:{i['tool']}/{i['role']}",
                                   "spec_needed": i["spec"], "device_ids": [],
                                   "not_placed": "optional appliance: the RA does not call for it and the catalogue has no "
                                                 "equipment item for it; listed so the role is visible"})
    # HA count checks
    for (t, r) in {(i["tool"], i["role"]) for i in instances}:
        n = max(i["of"] for i in instances if i["tool"] == t and i["role"] == r)
        c = ((next((ro for ro in ((stools.get(t) or {}).get("roles") or []) if ro["role"] == r), {}) or {}).get("count") or {})
        if m["ha"] and c.get("ha") and n < c["ha"]:
            checks.append({"check": f"HA {t}/{r}", "status": "WARN", "detail": f"{n} < {c['ha']}"})
    sv = [x for x in out["servers"] if x["model"] and x["model"] != "appliance"]
    out["totals"] = {"servers": sum(x["count"] for x in sv), "ru": sum(x["count"] for x in sv),
                     "vcpu": sum((i["spec"] or {}).get("cpu_cores") or 0 for i in vms),
                     "ram_gb": sum((i["spec"] or {}).get("ram_gb") or 0 for i in vms)}
    out["checks"] = [dict(c, check="mgmt: " + c["check"]) for c in checks]
    st = plan_storage(layout, req, cat, sc)
    if st and st.get("nodes"):
        counts["storage-node"] = st["nodes"]["chosen"]
        role_eq["storage-node"] = st["equipment"]
    return {"mgmt": out, "storage": st, "overrides": {"counts": counts, "role_equipment": role_eq}}


def plan_storage(layout, req, cat, sc):
    sreq = req.get("storage")
    if sreq is False:
        return None
    ss = cat.get("storage_sizing") or {}
    sysd = ss.get("systems") or {}
    s = dict({"system": "vast-ebox-smc-gen2", "tb_per_gpu": None, "perf_gbs_per_gpu": None, "tier": "standard",
              "drive_config": None, "spare_nodes": 0}, **(sreq or {}))
    sd = sysd.get(s["system"])
    if not sd:
        raise RefArchError(f"storage.system {s['system']!r} not in data/storage-sizing.yaml systems")
    gpus = sc["gpus"]
    d = ss.get("defaults") or {}
    tb = s["tb_per_gpu"] if s["tb_per_gpu"] is not None else _num((d.get("tb_per_gpu") or {}).get("v"))
    tb_src = "request" if s["tb_per_gpu"] is not None else ((d.get("tb_per_gpu") or {}).get("src") if tb is not None else None)
    arch_id = layout["architecture"]["id"]
    perf = s["perf_gbs_per_gpu"] or ((d.get("by_arch") or {}).get(arch_id) or {}).get(s["tier"]) or \
        (d.get("perf_gbs_per_gpu") or {}).get(s["tier"]) or {}
    rd, wr = _num(perf.get("read")), _num(perf.get("write"))
    dcs = sd.get("drive_configs") or []
    dc = next((x for x in dcs if x["id"] == s["drive_config"]), dcs[0] if dcs else {})
    raw = _num(dc.get("raw_tb"))
    fixed = _num(dc.get("usable_tb"))
    usable_rule = (sd.get("usable") or {}).get("fraction_of_raw")

    def usable_per_node(n):
        if fixed:
            return fixed, "published usable per node"
        if raw and usable_rule and "min(2n - 4, 146)" in str(usable_rule):
            f = min(2 * n - 4, 146) / min(2 * n, 150) * 0.91
            return raw * f, f"derived: {usable_rule} = {f:.3f}"
        if raw and isinstance(usable_rule, str) and re.match(r"^[\d.]+", usable_rule):
            f = float(re.match(r"^([\d.]+)", usable_rule.split("=")[-1].strip()).group(1)) if "=" in usable_rule else None
            if f:
                return raw * f, f"derived: {usable_rule}"
        return None, "usable capacity rule not applicable (see data/storage-sizing.yaml)"
    nrd = _num(((sd.get("perf") or {}).get("read_gbs") or {}).get("v") if isinstance((sd.get("perf") or {}).get("read_gbs"), dict) else (sd.get("perf") or {}).get("read_gbs"))
    nwr = _num(((sd.get("perf") or {}).get("write_gbs") or {}).get("v") if isinstance((sd.get("perf") or {}).get("write_gbs"), dict) else (sd.get("perf") or {}).get("write_gbs"))
    vmin = int(sd.get("vendor_min") or 1)
    req_tb = gpus * tb if tb is not None else None
    by_cap = None
    if req_tb is not None:
        n = 1
        while n < 10000:
            u, _ = usable_per_node(n)
            if u is None:
                break
            if n * u >= req_tb:
                by_cap = n
                break
            n += 1
    by_r = math.ceil(gpus * rd / nrd) if (rd and nrd) else None
    by_w = math.ceil(gpus * wr / nwr) if (wr and nwr) else None
    cands = {"capacity": by_cap, "read": by_r, "write": by_w, "vendor_min": vmin}
    driver = max((k for k in cands if cands[k] is not None), key=lambda k: cands[k])
    n = max(v for v in cands.values() if v is not None)
    inc = int(sd.get("increment") or 1)
    n = vmin + math.ceil((n - vmin) / inc) * inc if n > vmin else n
    n += int(s["spare_nodes"] or 0)
    u, ubasis = usable_per_node(n)
    checks = []
    if tb is None:
        checks.append({"check": "storage: capacity", "status": "WARN",
                       "detail": "no TB per GPU given (request storage.tb_per_gpu); no public per-GPU capacity figure, "
                                 "sized on throughput and vendor minimum only"})
    if nrd is None:
        checks.append({"check": "storage: throughput", "status": "WARN", "detail": "throughput not published: vendor to commit"})
    prov = {"usable_tb": round(n * u, 1) if u else None, "read_gbs": round(n * nrd, 1) if nrd else None,
            "write_gbs": round(n * nwr, 1) if nwr else None}
    reqd = {"usable_tb": round(req_tb, 1) if req_tb is not None else None, "read_gbs": round(gpus * rd, 2) if rd else None,
            "write_gbs": round(gpus * wr, 2) if wr else None}
    for k in reqd:
        if reqd[k] is not None and prov[k] is not None and prov[k] < reqd[k]:
            checks.append({"check": f"storage: {k}", "status": "SHORT", "detail": f"{prov[k]} < {reqd[k]}"})
    eqid = sd.get("equipment")
    e = (cat.get("equipment") or {}).get(eqid) or {}
    pk = sd.get("power_kw") or {}
    ports = sd.get("ports") or {}
    return {"system": s["system"], "equipment": eqid, "drive_config": dc.get("id"), "gpus": gpus,
            "tb_per_gpu": {"v": tb, "src": tb_src} if tb is not None else {"v": None, "src": None,
                                                                          "basis": "not given; no public per-GPU capacity"},
            "perf_gbs_per_gpu": {"read": rd, "write": wr, "tier": s["tier"], "src": perf.get("src")},
            "required": reqd,
            "per_node": {"raw_tb": raw, "usable_tb": round(u, 2) if u else None, "efficiency": {"basis": ubasis},
                         "read_gbs": nrd, "write_gbs": nwr},
            "nodes": {"by_capacity": by_cap, "by_read": by_r, "by_write": by_w, "vendor_min": vmin, "increment": inc,
                      "spare": int(s["spare_nodes"] or 0), "chosen": n, "driver": driver},
            "provided": prov, "ru": n * int(sd.get("ru") or e.get("ru") or 1),
            "ports": [{"speed_gbps": ports.get("speed_gbps"), "count": n * int(ports.get("count") or 0), "fabric": "storage/converged"}],
            "power": {"typical_kw": round(n * pk["typical"], 2) if pk.get("typical") else None,
                      "max_kw": round(n * pk["max"], 2) if pk.get("max") else None},
            "weight_kg": round(n * (_num(e.get("weight_kg")) or 0), 1) if _num(e.get("weight_kg")) else None,
            "ha": sd.get("ha"), "checks": checks}


# ---------------------------------------------------------------- management clusters and physical servers (§11.1)

MGMT_DEVICE_ROLES = ("mgmt-node", "mgmt-extra", "hypervisor", "ufm", "head-node", "support-node", "mgmt", "appliance",
                     "storage-mgmt")
# HA model words, read from the catalogue's own count notes (sizing.yaml count.note / band count.note). First match wins.
HA_WORDS = (
    ("ha-pair", ("ha pair", "peers")),
    ("active-standby", ("active + passive", "active/passive", "primary + backup", "backup", "hot-standby", "standby")),
    ("quorum-set", ("quorum", "majority", "odd member")),
    ("independent-replicas", ("no clustering",)),
)
HA_RULE = ("kind from the role's published count note (sizing.yaml count.note, else the band's), else from the note of the "
           "first service it hosts: 'HA pair'/'peers' -> ha-pair; 'active + passive'/'primary + backup'/'backup'/'standby' "
           "-> active-standby; 'quorum'/'majority'/'odd member' -> quorum-set; 'no clustering' -> independent-replicas. "
           "A role that hosts Kubernetes is kind k8s (etcd majority quorum). One member -> standalone.")


def _ha_note(tool, role, sc, stools, ha):
    """(note, src, via) for a role: its own count note, else its band's, else the note of its first service with one."""
    band, _ = _pick_band(role, sc, ha)
    for c in ((band or {}).get("count") or {}, role.get("count") or {}):
        if c.get("note"):
            return c["note"], c.get("src") or role.get("src"), None
    for sv in role.get("services") or []:
        td = stools.get(sv) if isinstance(stools.get(sv), dict) else None
        for r in (td or {}).get("roles") or []:
            b, _ = _pick_band(r, sc, ha)
            for c in ((b or {}).get("count") or {}, r.get("count") or {}):
                if c.get("note"):
                    return c["note"], c.get("src") or r.get("src"), f"{sv}/{r['role']}"
    return None, role.get("src"), None


def _ha_model(tool, role, n, sc, stools, ha):
    """{kind, replicas, quorum, tolerates, basis, conf, src, rule} for one (tool, role) cluster of n members."""
    services = [s for s in role.get("services") or [] if isinstance(s, str)]
    explicit = role.get("ha_model") if isinstance(role.get("ha_model"), dict) else None
    note, src, via = _ha_note(tool, role, sc, stools, ha)
    if tool == "kubernetes" or "kubernetes" in services:
        k8s = next((r for r in ((stools.get("kubernetes") or {}).get("roles") or []) if r.get("role") == "control-plane"), {})
        note, src, via = (((k8s.get("count") or {}).get("note")), (k8s.get("count") or {}).get("src"),
                          None if tool == "kubernetes" else "kubernetes/control-plane")
    if explicit and explicit.get("kind"):
        kind, conf = explicit["kind"], explicit.get("conf") or "published"
        note, src = explicit.get("basis") or note, explicit.get("src") or src
    elif n <= 1:
        kind, conf = "standalone", "derived"
    elif tool == "kubernetes" or "kubernetes" in services:
        kind, conf = "k8s", "derived"
    else:
        low = str(note or "").lower()
        kind = next((k for k, words in HA_WORDS if any(w in low for w in words)), None)
        conf = "derived" if kind else "unpublished"
        kind = kind or "replicas"
    quorum = n // 2 + 1 if kind in ("k8s", "quorum-set") and n > 1 else None
    tolerates = (n - quorum) if quorum else (n - 1 if kind in ("ha-pair", "active-standby", "independent-replicas") else
                                              (0 if kind == "standalone" else None))
    basis = (f"via {via}: " if via else "") + (f"'{note}'" if note else "")
    if conf == "unpublished":
        basis = (basis + "; " if basis else "") + "HA model not published: the catalogue gives a replica count only"
    return {"kind": kind, "replicas": n, "count_ha": ((role.get("count") or {}).get("ha")), "quorum": quorum,
            "tolerates": tolerates, "basis": basis or None, "conf": conf, "src": src, "rule": None if explicit else HA_RULE}


def _layer_of(t, stools, stack_layers):
    """A tool's layer: the sizing role layer of the tool, else the layer of a sizing role named t, else the stack's."""
    td = stools.get(t) if isinstance(stools.get(t), dict) else None
    if td and (td.get("roles") or []):
        return td["roles"][0].get("layer"), t
    for tid, d in stools.items():
        if isinstance(d, dict):
            for r in d.get("roles") or []:
                if r.get("role") == t:
                    return r.get("layer"), f"{tid}/{t}"
    ls = stack_layers.get(t) or []
    return (ls[0] if ls else None), (t if ls else None)


def plan_clusters(layout, cat):
    """Logical management clusters, per-hypervisor-host load and the physical management server list (TOOLKIT §11.1),
    from the final layout's mgmt and software blocks. Adds mgmt.clusters, mgmt.not_clustered, mgmt.physical and
    mgmt.hypervisor_hosts.hosts; returns new checks (prefixed 'mgmt: ')."""
    mg = layout.get("mgmt")
    if not mg:
        return []
    sw = layout.get("software") or {}
    sizing = ((cat.get("software") or {}).get("sizing") or {})
    stools = sizing.get("tools") or {}
    sc, ha = mg.get("scale") or {}, mg.get("ha", True)
    devs = {d["id"]: d for d in layout["devices"]}
    stack_layers = defaultdict(list)
    for L, v in (sw.get("stack") or {}).items():
        if v.get("tool"):
            stack_layers[v["tool"]].append(L)
    by_hr = defaultdict(list)
    for h in sw.get("hosts") or []:
        if h.get("host_role") != "hypervisor":
            by_hr[h["host_role"]].append(h["device"])
    own = {s_["role"].split(":", 1)[1]: s_.get("device_ids") or [] for s_ in mg.get("servers") or []
           if s_["role"].startswith("bare-metal:") and "/" in s_["role"]}
    checks = []
    # servers the RA draws only for the cluster stack (e.g. Slurm login nodes): kept in the racks, not planned here
    cs_host = lambda h: bool(h.get("services")) and all(_cluster_stack(s_.get("tool"), {"layer": s_.get("layer")})
                                                         for s_ in h["services"])
    cs = mg.setdefault("cluster_stack", {"status": "not defined", "candidates": [], "rule": CLUSTER_STACK_RULE})
    cs["ra_hosts"] = [{"device": h["device"], "host_role": h.get("host_role"), "rack": devs.get(h["device"], {}).get("rack"),
                       "u": devs.get(h["device"], {}).get("u")} for h in sw.get("hosts") or [] if cs_host(h)]
    cs_ids = {h["device"] for h in cs["ra_hosts"]}

    def member_device(i):
        if i.get("placement") == "vm":
            return i.get("host_device")
        h = i.get("host")
        if h in by_hr and by_hr[h]:
            return by_hr[h][(i["n"] - 1) % len(by_hr[h])]
        ids = own.get(f"{i['tool']}/{i['role']}") or []
        return ids[i["n"] - 1] if i["n"] - 1 < len(ids) else None

    groups, not_clustered = {}, []
    for i in mg.get("instances") or []:
        if i.get("placement") in ("on-switch", "per-gpu-node"):
            not_clustered.append({"tool": i["tool"], "role": i["role"], "placement": i["placement"],
                                  "reason": "runs on the switches" if i["placement"] == "on-switch" else
                                  "agent on every GPU node, not a management host"})
            continue
        if i.get("placement") != "vm":
            i["host_device"] = member_device(i)
            if i.get("placement") == "appliance" and not i["host_device"]:
                i["host"] = i.get("host") or "not placed (separate appliance)"
        groups.setdefault((i["tool"], i["role"]), []).append(i)
    clusters = []
    for (t, r), lst in groups.items():
        td = stools.get(t) if isinstance(stools.get(t), dict) else {}
        role = next((x for x in td.get("roles") or [] if x.get("role") == r), {"role": r})
        n = len(lst)
        members = [{"n": i["n"], "vm": next((v["name"] for v in mg.get("vms") or [] if v["name"] == f"{t}-{r}-{i['n']}"), None),
                    "host": i.get("host"), "device": i.get("host_device"), "placement": i.get("placement"),
                    "spec": i.get("spec")} for i in lst]
        tools = [{"tool": t, "name": td.get("name") or t, "layer": role.get("layer") or lst[0].get("layer"),
                  "via": f"sizing.yaml {t}/{r}"}]
        for s_ in role.get("services") or []:
            ly, via = _layer_of(s_, stools, stack_layers)
            if s_ != t and not any(x["tool"] == s_ for x in tools):
                tools.append({"tool": s_, "name": (stools.get(s_) or {}).get("name") if isinstance(stools.get(s_), dict) else s_,
                              "layer": ly, "via": f"sizing.yaml {t}/{r} services" + (f" (layer from {via})" if via and via != s_ else ""),
                              "catalogue_tool": isinstance(stools.get(s_), dict)})
        hosts = [m_["device"] or m_["host"] for m_ in members]
        placed = [h for h in hosts if h and h != "unplaced"]
        model = _ha_model(t, role, n, sc, stools, ha)
        distinct = len(set(placed))
        aa = {"required": n > 1 and lst[0].get("placement") == "vm", "distinct_hosts": distinct, "members": n,
              "ok": distinct == n or n <= 1}
        if aa["required"] and not aa["ok"]:
            checks.append({"check": f"anti-affinity {t}/{r}", "status": "WARN",
                           "detail": f"{n} replicas on {distinct} distinct hosts: one host failure takes out more than one"})
        pl = sorted({m_["placement"] for m_ in members})
        clusters.append({"id": f"{t}/{r}", "name": f"{td.get('name') or t} · {r}", "tool": t, "role": r,
                         "kind": model["kind"], "layer": role.get("layer") or lst[0].get("layer"),
                         "placement": pl[0] if len(pl) == 1 else "mixed", "tools": tools, "members": members,
                         "ha": model, "anti_affinity": aa, "co_located_with": [],
                         "grouping": {"conf": "derived", "rule": "one cluster per (tool, role): the role's instances "
                                      "(sizing.yaml count.ha, or count.min without HA) form one logical cluster"},
                         "src": lst[0].get("src")})
    # clusters on exactly the same physical hosts (bare metal: the RA's host role carries several tools)
    for c in clusters:
        hs = {m_["device"] for m_ in c["members"] if m_["placement"] != "vm" and m_["device"]}
        if hs:
            c["co_located_with"] = [o["id"] for o in clusters if o is not c and
                                    {m_["device"] for m_ in o["members"] if m_["placement"] != "vm" and m_["device"]} & hs]
    mg["clusters"], mg["not_clustered"] = clusters, not_clustered
    cl_of = defaultdict(list)
    for c in clusters:
        for m_ in c["members"]:
            if m_["device"]:
                cl_of[m_["device"]].append(c["id"])
    # per-host load on the hypervisor cluster
    hh = mg.get("hypervisor_hosts")
    if hh:
        ph, ov = hh.get("per_host") or {}, hh.get("overhead") or {}
        usable = {"vcpu": (ph.get("cores") or 0) - (ov.get("cpu_cores") or 0), "ram_gb": (ph.get("ram_gb") or 0) - (ov.get("ram_gb") or 0)}
        hv = next((x for x in (((cat.get("software") or {}).get("virtualisation") or {}).get("hypervisors") or [])
                   if x.get("id") == hh["hypervisor"]), {})
        hh["hypervisor_name"] = hv.get("name") or hh["hypervisor"]
        hh["name"] = f"management virtualisation cluster ({hh['hypervisor_name']})"
        q = hh.setdefault("quorum", {})
        q.update({"rule": (hv.get("ha") or {}).get("quorum"), "witness": (hv.get("ha") or {}).get("witness"),
                  "src": (hv.get("ha") or {}).get("src")})
        hh["failover_rule"] = (hv.get("failover_rule") or {}).get("method")
        hh["hosts"] = []
        ids = hh.get("device_ids") or []
        labels = [f"HV{k + 1}" for k in range(hh.get("count") or 0)]
        for k, lab in enumerate(labels):
            vl = [v for v in mg.get("vms") or [] if v.get("host") == lab]
            load = {"vcpu": sum(v.get("vcpu") or 0 for v in vl), "ram_gb": sum(v.get("ram_gb") or 0 for v in vl),
                    "disk_gb": sum(v.get("disk_gb") or 0 for v in vl)}
            over = [f"{k_} {load[k_]:g} > {usable[k_]:g}" for k_ in ("vcpu", "ram_gb") if load[k_] > usable[k_]]
            hh["hosts"].append({"host": lab, "device": ids[k] if k < len(ids) else None, "vms": [v["name"] for v in vl],
                                "load": load, "usable": usable, "fits": not over})
            if over:
                checks.append({"check": f"hypervisor host {lab} capacity", "status": "SHORT",
                               "detail": f"VMs placed on {lab} exceed its usable capacity: " + ", ".join(over)})
    # physical management servers
    srv_of = {}
    for s_ in mg.get("servers") or []:
        for did in s_.get("device_ids") or []:
            srv_of[did] = s_
    sw_host = {h["device"]: h for h in sw.get("hosts") or []}
    servers_cat = {x["id"]: x for x in (((cat.get("software") or {}).get("mgmt_servers") or {}).get("servers") or [])}
    phys = []
    for d in layout["devices"]:
        if d["role"] not in MGMT_DEVICE_ROLES and d["id"] not in sw_host:
            continue
        e = (layout.get("equipment") or {}).get(d["equipment"]) or {}
        h, s_ = sw_host.get(d["id"]) or {}, srv_of.get(d["id"]) or {}
        kind = "hypervisor" if d["role"] == "hypervisor" else ("appliance" if d["role"] in ("ufm", "appliance") or
                                                                s_.get("ra_named") else "bare-metal")
        if d["id"] in cs_ids:
            kind = "cluster-stack"
        sc_ = servers_cat.get(d["equipment"]) or {}
        ceiling = {"cpu_cores": sc_.get("cores_max_total"), "ram_gb": sc_.get("ram_gb_64gb_dimms") or sc_.get("ram_gb_max")} \
            if sc_ else None
        runs, needed = [], None
        if kind == "hypervisor":
            hl = next((x for x in (hh or {}).get("hosts") or [] if x["device"] == d["id"]), {})
            runs.append({"tool": (hh or {}).get("hypervisor"), "name": (hh or {}).get("hypervisor_name"),
                         "layer": "virtualisation", "as": "hypervisor"})
            needed = {"cpu_cores": (hl.get("load") or {}).get("vcpu", 0) + ((hh or {}).get("overhead") or {}).get("cpu_cores", 0),
                      "ram_gb": (hl.get("load") or {}).get("ram_gb", 0) + ((hh or {}).get("overhead") or {}).get("ram_gb", 0),
                      "disk_gb": (hl.get("load") or {}).get("disk_gb", 0),
                      "basis": "sum of the VMs placed on this host + hypervisor overhead"}
        else:
            on = [i for i in mg.get("instances") or [] if i.get("placement") != "vm" and i.get("host_device") == d["id"]]
            for i in on:
                runs.append({"tool": i["tool"], "role": i["role"], "layer": i.get("layer"),
                             "as": "appliance" if i["placement"] == "appliance" else "os", "n": i["n"], "of": i["of"]})
            if on:
                needed = {k: sum(((i.get("spec") or {}).get(k) or 0) for i in on) for k in _SPEC_KEYS}
                needed["basis"] = "sum of the section 11 instances placed on this server"
                needed["unpublished"] = sorted({f"{i['tool']}/{i['role']}" for i in on if not i.get("spec")})
            listed = {x["tool"] for x in runs}
            for t, svl in ({} if kind == "cluster-stack" else _by_tool(h.get("services") or [])).items():
                if t not in listed and not all(_cluster_stack(t, {"layer": x.get("layer")}) for x in svl):
                    runs.append({"tool": t, "layer": ", ".join(sorted({str(x.get("layer")) for x in svl if x.get("layer")})) or None,
                                 "as": "os", "via": "RA host role " + str(h.get("host_role"))})
        pw = d.get("power") or {}
        phys.append({"device": d["id"], "equipment": d["equipment"], "model": " ".join(x for x in (e.get("vendor"), e.get("model")) if x)
                     or d["equipment"], "rack": d.get("rack"), "u": d.get("u"), "ru": d.get("ru"), "device_role": d["role"],
                     "host_role": d.get("host_role") or h.get("host_role"), "kind": kind,
                     "spec": {"published": h.get("spec") if kind == "appliance" else None,
                              "cpu_cores": h.get("cpu_cores"), "ram_gb": h.get("ram_gb"), "disk_gb": h.get("disk_gb"),
                              "needed": needed, "ceiling": ceiling,
                              "basis": "server model ceiling: catalogue/software/mgmt-servers.yaml" if ceiling else
                              ("published by the RA" if h.get("spec") else "not published")},
                     "power_kw": pw.get("nameplate_kw"), "power_basis": (pw.get("basis") or {}).get("nameplate_kw"),
                     "runs": runs, "vms": d.get("vms") or [], "clusters": sorted(set(cl_of.get(d["id"], [])))})
    mg["physical"] = phys
    _tag_spec_conf(mg)
    return [dict(c, check="mgmt: " + c["check"]) for c in checks]


SPEC_CONF_RULE = ("spec_conf: 'not_published' when no figure exists; 'partial' when CPU, RAM or disk is missing; "
                  "'copied' when taken from another RA's control-plane server spec (level ra_spec:*); 'estimate' for an "
                  "estimate_spec or an estimated hypervisor overhead; 'derived' for a sum of published figures; "
                  "otherwise 'published' (the catalogue's recommended or minimum figure)")


def _spec_conf(level, spec):
    """Provenance of one sized spec, from the resolver's level_used and which fields are present (SPEC_CONF_RULE)."""
    lv = str(level or "")
    if not spec or lv == "unpublished" or all(spec.get(k) is None for k in _SPEC_KEYS):
        return "not_published"
    if any(spec.get(k) is None for k in _SPEC_KEYS):
        return "partial"
    if lv.startswith("ra_spec:"):
        return "copied"
    if lv == "estimate":
        return "estimate"
    if lv == "services-own":
        return "derived"
    return "published"


def _tag_spec_conf(mg):
    """Adds spec_conf to every instance, VM, cluster member and physical server 'needs' figure, and power_conf to
    every physical server, so the viewer can highlight estimates (EST) in the Software section."""
    inst = {}
    for i in mg.get("instances") or []:
        i["spec_conf"] = _spec_conf(i.get("level_used"), i.get("spec"))
        inst[(i["tool"], i["role"], i["n"])] = i
    vm_conf = {}
    for v in mg.get("vms") or []:
        i = inst.get((v.get("tool"), v.get("role"), int(str(v["name"]).rsplit("-", 1)[-1]))) \
            if str(v.get("name", "")).rsplit("-", 1)[-1].isdigit() else None
        v["spec_conf"] = (i or {}).get("spec_conf") or _spec_conf(None, {"cpu_cores": v.get("vcpu"), "ram_gb": v.get("ram_gb"),
                                                                           "disk_gb": v.get("disk_gb")})
        vm_conf[v["name"]] = v["spec_conf"]
    for c in mg.get("clusters") or []:
        for m_ in c.get("members") or []:
            i = inst.get((c["tool"], c["role"], m_.get("n")))
            m_["spec_conf"] = (i or {}).get("spec_conf") or _spec_conf(None, m_.get("spec"))
    ov = ((mg.get("hypervisor_hosts") or {}).get("overhead") or {})
    rank = ["not_published", "partial", "copied", "estimate", "derived", "published"]
    for p in mg.get("physical") or []:
        nd = (p.get("spec") or {}).get("needed")
        if nd:
            if p["kind"] == "hypervisor":
                parts = [vm_conf.get(n, "not_published") for n in p.get("vms") or []] + [ov.get("conf") or "published"]
            else:
                parts = [(i.get("spec_conf") or "not_published") for i in mg.get("instances") or []
                         if i.get("placement") != "vm" and i.get("host_device") == p["device"]]
            worst = min(parts or ["derived"], key=lambda c: rank.index(c) if c in rank else 0)
            nd["conf"] = "partial" if worst == "not_published" and len(parts) > 1 else \
                ("derived" if worst == "published" else worst)
            nd["conf_rule"] = "worst of the summed parts; " + SPEC_CONF_RULE
        pb = str(p.get("power_basis") or "")
        p["power_conf"] = "not_published" if not p.get("power_kw") else (pb.split(":", 1)[0] if ":" in pb else "published")


def _by_tool(services):
    out = {}
    for s_ in services:
        out.setdefault(s_.get("tool"), []).append(s_)
    return out


def _cabling_module():
    return _module("cabling")


def _module(name):
    """tools/refarch/<name>.py (package import), or a flat <name>.py beside this file (Pyodide)."""
    import importlib
    try:
        return importlib.import_module(f".{name}", __package__) if __package__ else importlib.import_module(name)
    except ImportError:
        return importlib.import_module(name)


def generate(request, catalogue):
    """request dict + catalogue dict -> layout dict (sd-dc/rack-layout@0.2). Raises RefArchError on bad input.

    With the section 11 data in the catalogue (software.sizing), a first pass (no cabling optimisation) gives the
    cluster's scale; plan_mgmt_storage sizes the management plane and storage from it; the second pass builds the
    layout with those server and storage counts. Project templates are drawn as given: sizing is reported only."""
    req = dict(request or {})
    sized = bool(((catalogue.get("software") or {}).get("sizing"))) and req.get("mgmt") is not False
    if not sized:
        return Gen(req, catalogue).run()
    if req.get("project"):
        layout = Gen(req, catalogue).run()
        plan = plan_mgmt_storage(layout, req, catalogue)
        layout["mgmt"], layout["storage"] = plan["mgmt"], plan["storage"]
        for blk in (plan["mgmt"], plan["storage"] or {}):
            blk["status"] = "report only (project templates are drawn as given)"
        plan["mgmt"]["checks"] += plan_clusters(layout, catalogue)
        return layout
    first = Gen(dict(req, optimise=False), catalogue).run()
    plan = plan_mgmt_storage(first, req, catalogue)
    layout = Gen(dict(req, _overrides=plan["overrides"]), catalogue).run()
    mg, st = plan["mgmt"], plan["storage"]
    by_role = defaultdict(list)
    for d in layout["devices"]:
        by_role[d["role"]].append(d["id"])
    hosts2 = defaultdict(list)
    for h in ((layout.get("software") or {}).get("hosts") or []):
        hosts2[h["host_role"]].append(h["device"])
    extra_ids = list(by_role.get("mgmt-extra", []))
    for s_ in mg["servers"]:
        if s_["role"].startswith("bare-metal:") and "/" not in s_["role"]:
            # device ids from the final layout (the first pass's ids can shift when racks fill differently)
            s_["device_ids"] = hosts2.get(s_["role"].split(":", 1)[1], [])[: s_["count"]]
        if s_["role"] == "hypervisor":
            s_["device_ids"] = by_role.get("hypervisor", [])
        elif s_["role"].startswith("bare-metal:") and "/" in s_["role"]:
            # each (tool, role) group takes the next unused mgmt-extra devices
            s_["device_ids"], extra_ids = extra_ids[: s_["count"]], extra_ids[s_["count"]:]
    hh = mg.get("hypervisor_hosts")
    if hh:
        devs = by_role.get("hypervisor", [])
        hv_dev = {f"HV{k + 1}": did for k, did in enumerate(devs)}
        mg["vm_hosts"] = {}
        for v in mg["vms"]:
            v["host_device"] = hv_dev.get(v["host"])
            mg["vm_hosts"][v["name"]] = v["host_device"]
        hh["device_ids"] = devs
        sw_ = layout.get("software") or {}
        rack_of = {d["id"]: d["rack"] for d in layout["devices"]}
        dev_by = {d["id"]: d for d in layout["devices"]}
        for k, did in enumerate(devs):
            vms_here = [v for v in mg["vms"] if v.get("host_device") == did]
            svcs = [{"tool": v["tool"], "layer": next((i["layer"] for i in mg["instances"] if i["tool"] == v["tool"]
                                                       and i["role"] == v["role"]), None), "vm": v["name"],
                     "networks": None, "ports": None} for v in vms_here]
            sw_.setdefault("hosts", []).append({"device": did, "host_role": "hypervisor", "hypervisor": hh["hypervisor"],
                                                "rack": rack_of.get(did), "spec": f"{hh['server']} ({hh['hypervisor']} host)",
                                                "vms": [v["name"] for v in vms_here], "services": svcs})
            dev_by[did]["host_role"] = "hypervisor"
            dev_by[did]["services"] = svcs
            dev_by[did]["vms"] = [v["name"] for v in vms_here]
    sw_ = layout.setdefault("software", {}) if layout.get("software") is not None else None
    if sw_ is not None:
        listed = {h["device"] for h in sw_.get("hosts") or []}
        dev_by = {d["id"]: d for d in layout["devices"]}
        for s_ in mg["servers"]:
            if not (s_["role"].startswith("bare-metal:") and "/" in s_["role"]):
                continue
            tool, role = s_["role"].split(":", 1)[1].split("/", 1)
            for did in s_["device_ids"]:
                if did in listed:
                    continue
                svcs = [{"tool": tool, "layer": next((i["layer"] for i in mg["instances"] if i["tool"] == tool
                                                      and i["role"] == role), None), "role": role, "networks": None,
                         "ports": None}]
                sw_.setdefault("hosts", []).append({"device": did, "host_role": f"{tool}/{role}", "rack": dev_by[did]["rack"],
                                                    "spec": f"{s_['model']} (section 11: no RA host role carries this)",
                                                    "services": svcs})
                dev_by[did]["host_role"] = f"{tool}/{role}"
                dev_by[did]["services"] = svcs
    for i in mg["instances"]:
        if i.get("placement") == "vm":
            i["host_device"] = (mg.get("vm_hosts") or {}).get(f"{i['tool']}-{i['role']}-{i['n']}")
    if st:
        st["device_ids"] = by_role.get("storage-node", [])
        st["racks"] = sorted({d["rack"] for d in layout["devices"] if d["role"] == "storage-node"})
    layout["mgmt"], layout["storage"] = mg, st
    mg["checks"] += plan_clusters(layout, catalogue)
    layout["checks"] += mg["checks"] + ((st or {}).get("checks") or [])
    return layout


# ---------------------------------------------------------------- ontology labels

ROLE_LABEL = {
    "gpu-node": "gpu-node", "compute-tray": "compute-tray", "nvlink-switch-tray": "nvlink-switch-tray",
    "power-shelf": "power-shelf", "busbar": "busbar", "oob-leaf": "oob-leaf", "oob-agg": "oob-agg",
    "storage-node": "storage-node", "mgmt-node": "mgmt-node", "head-node": "mgmt-node", "ufm": "ufm",
    "busway": "busway", "cdu": "cdu", "border-leaf": "border", "border-router": "border", "firewall": "border",
    "rack-pdu": "rack-pdu", "rpdu": "rack-pdu", "dlc-manifold": "manifold",
    # fabric roles when the layout has no fabric_roles entry for them (project overlays)
    "ew-leaf": "compute-leaf", "ib-leaf": "compute-leaf", "ew-spine": "compute-spine", "ib-spine": "compute-spine",
    "conv-leaf": "ns-leaf", "eth-leaf": "ns-leaf", "stor-leaf": "ns-leaf", "inband-leaf": "ns-leaf",
    "conv-spine": "ns-spine", "eth-spine": "ns-spine", "stor-spine": "ns-spine", "inband-spine": "ns-spine",
    "patch": "patch-panel", "mgmt": "mgmt-node", "hypervisor": "mgmt-node", "mgmt-extra": "mgmt-node",
    "support-node": "mgmt-node", "patch-mpo": "patch-panel",
}
NS_ROLES = ("converged", "storage", "inband", "frontend", "north-south")


def ontology_labels(layout):
    """{device id: set of ontology class labels} for ontology/gpu-cluster.yaml (classes select on these labels)."""
    eq = layout.get("equipment") or {}
    fr = layout.get("fabric_roles") or {}
    bf3 = (layout.get("sizing") or {}).get("bf3_mode")
    out = {}
    for d in layout["devices"]:
        e = eq.get(d["equipment"]) or {}
        cat = e.get("category") or ""
        L = set()
        role = d["role"]
        if d.get("system"):
            L.add("nvl72-system")
        elif role in ROLE_LABEL and role not in fr:
            L.add(ROLE_LABEL[role])
        if role in fr:
            f = fr[role]
            side = "compute" if f.get("fabric_role") == "compute" else "ns"
            L.add(f"{side}-{'leaf' if f['tier'] == 'leaf' else 'spine'}")
        if cat.startswith("power.rack_pdu"):
            L.add("rack-pdu")
        if cat.startswith("cooling.manifold"):
            L.add("manifold")
        if cat.startswith("cooling.cdu"):
            L.add("cdu")
        if cat.startswith("power.busbar"):
            L.add("busbar")
        if cat.startswith("it.passive.patch") or role.startswith("patch"):
            L.add("patch-panel")
        p = d.get("power") or {}
        powered = not d.get("system") and d.get("location") != "hall" and (
            cat.startswith(("it.", "power.power_shelf")) and not cat.startswith("it.passive")
            or (p.get("nameplate_kw") or 0) > 0) and not cat.startswith(("power.rack_pdu", "power.busbar", "cooling.manifold"))
        if powered and cat.startswith("it.") and role != "oob-leaf" and "oob-leaf" not in L:
            L.add("bmc-managed")
        if powered and not d.get("parent") and not busbar_fed(e):
            L.add("psu-fed")
        if d.get("parent") and role in ("compute-tray", "nvlink-switch-tray"):
            L.add("busbar-fed")
        lf = ((layout.get("equipment_power") or {}).get(d["equipment"]) or {}).get("liquid_fraction") or 0
        if lf > 0 and not d.get("system") and not cat.startswith("cooling") and d.get("location") != "hall":
            L.add("liquid-cooled")
        if bf3 == "dpu" and (role == "gpu-node" and not d.get("system") or d.get("parent")):
            ports = e.get("ports") or []
            bf = sum(int(x.get("count") or 0) for x in ports if x.get("fabric_role") == "converged"
                     and "BlueField" in str(x.get("nic", ""))) // 2
            if bf or any(x.get("group") == "dpu-oob" for x in ports):
                L.add("dpu-host")  # same rule as the generator's DPU OOB cabling
        out[d["id"]] = L
    return out



def su_definition(arch):
    """The architecture's scalable unit and the SU counts its document publishes (for the builder's picker)."""
    su = arch.get("su") or {}
    sc = arch.get("scale") or {}
    n = int(su.get("nodes") or 1)
    rack_scale = "rack" in str(su.get("note") or "").lower()
    unit = "racks" if rack_scale else "nodes"
    points = set()
    for f in arch.get("fabrics") or []:
        for row in f.get("scaling") or []:
            if row.get("su") is not None:
                points.add(int(row["su"]))
    for k in ("design_points_nodes", "design_points_racks"):
        for v in sc.get(k) or []:
            points.add(int(math.ceil(v / n)))
    mx, mx_basis = None, None
    for k in ("max_nodes", "max_racks"):
        if sc.get(k):
            mx, mx_basis = int(math.ceil(sc[k] / n)), f"scale.{k} {sc[k]}"
    if mx is None and points:
        mx, mx_basis = max(points), "largest SU in the published scaling tables (larger may exist: " + str(
            sc.get("max_stated") or "not stated") + ")"
    mn = int(sc.get("su_min") or (math.ceil(sc["min_nodes"] / n) if sc.get("min_nodes") else 1))
    rule = " ".join(x for x in (str(sc.get("note") or ""), str(su.get("note") or ""),
                                "Fabric tables are published per whole SU." if points else "") if x).strip()
    return {"su_nodes": n, "su_gpus": su.get("gpus"), "unit": unit, "min": mn, "max": mx, "max_basis": mx_basis,
            "step": 1, "table_points": sorted(points), "partial_rule": rule or "not stated",
            "basis": su.get("basis") or su.get("note"), "source": arch.get("url")}


# ---------------------------------------------------------------- compatibility (pure; build_db.py stores it)

GPU_OF_PLATFORM = {"vr-nvl72": "Vera Rubin", "vera-rtx-pro": "RTX PRO 6000", "hgx-b300": "B300", "gb300-nvl72": "GB300", "hgx-b200": "B200", "gb200-nvl72": "GB200",
                   "hgx-h200": "H200", "hgx-h100": "H100", "gb200-nvl4": "GB200", "rtx-pro-6000-bse": "RTX PRO 6000"}


def _rack_standard(e):
    s = str(_get(e, "physical.rack.standard") or "")
    if "ORv3" in s or "OU" in str(e.get("form") or ""):
        return "ORv3"
    if e.get("category", "").startswith(("it.rack", "it.gpu_server.rack_scale")):
        return "rack-scale"
    return "EIA-310"


def arch_platforms(arch, eq):
    plats = list((arch.get("node") or {}).get("platforms") or [])
    for nid in [(arch.get("node") or {}).get("default_equipment")] + list((arch.get("node") or {}).get("options") or []):
        e = eq.get(nid) or {}
        p = e.get("platform")
        if not p and e.get("category", "").startswith(("it.gpu_server.rack_scale", "it.rack")):
            p = "gb300-nvl72" if "GB300" in str(e.get("model")) or "B300" in str((e.get("gpus") or {}).get("model")) else None
        if not p and "B300" in str((e.get("gpus") or {}).get("model")):
            p = "hgx-b300"
        if not p and "B200" in str((e.get("gpus") or {}).get("model")):
            p = "hgx-b200"
        if p and p not in plats:
            plats.append(p)
    return plats


def compatibility(catalogue):
    """One row per (architecture, GPU server or rack-scale system): status compatible | compatible-with-notes |
    incompatible | unknown, with the reasons. The architecture's node role is defined by its GPU platform, its compute
    fabric (node ports x speed), its cooling and its rack (EIA 19in vs ORv3 vs rack-scale)."""
    seed = catalogue.get("seed") or {}
    eq = {**seed, **(catalogue.get("equipment") or {})}
    rows = []
    for aid, arch in sorted((catalogue.get("architectures") or {}).items()):
        plats = arch_platforms(arch, eq)
        comp = next((f for f in arch.get("fabrics", []) if f.get("role") == "compute"), {})
        need_ports, need_speed = comp.get("node_ports"), comp.get("node_port_speed_gbps")
        cooling = str((arch.get("facility") or {}).get("cooling") or "").lower()
        node_def = eq.get((arch.get("node") or {}).get("default_equipment")) or {}
        rack_scale_arch = node_def.get("category", "").startswith(("it.gpu_server.rack_scale", "it.rack"))
        for eid, e in sorted(eq.items()):
            cat = e.get("category", "")
            if not (cat.startswith("it.gpu_server") or cat.startswith("it.rack.nvl")):
                continue
            if cat == "it.gpu_server" and rack_scale_arch:
                continue  # trays are parts of a rack-scale node
            p = e.get("platform") or ("gb300-nvl72" if "B300" in str((e.get("gpus") or {}).get("model")) and cat != "it.gpu_server" else None)
            gpu = GPU_OF_PLATFORM.get(p)
            reasons, status = [], "compatible"
            if p not in plats:
                if not gpu:
                    continue
                rows.append({"arch": aid, "equipment": eid, "gpu": gpu, "platform": p, "status": "incompatible",
                             "reasons": [f"platform {p} not in the architecture's {', '.join(plats)}"]})
                continue
            reasons.append(f"platform {p} matches")
            ew = [x for x in e.get("ports") or [] if x.get("fabric_role") == "compute"]
            cnt = sum(int(_num(x.get("count")) or 0) for x in ew)
            spd = max([_num(x.get("speed_gbps")) or 0 for x in ew] or [0])
            if need_ports:
                if not ew or not cnt:
                    status = "unknown"
                    reasons.append(f"compute ports not published (needs {need_ports} x {need_speed}G)")
                elif cnt < need_ports or (need_speed and spd and spd < need_speed):
                    status = "incompatible"
                    reasons.append(f"compute ports {cnt} x {spd:g}G < {need_ports} x {need_speed}G")
                elif not spd:
                    status = "compatible-with-notes" if status == "compatible" else status
                    reasons.append(f"compute ports {cnt} meet {need_ports}; port speed not published (needs {need_speed}G)")
                else:
                    reasons.append(f"compute ports {cnt} x {spd:g}G meet {need_ports} x {need_speed}G")
            cv = str(e.get("cooling_variant") or (e.get("cooling") or {}).get("method") or "air").lower()
            if cooling:
                arch_liquid = any(w in cooling for w in ("dlc", "liquid"))
                if arch_liquid and cv == "air":
                    reasons.append(f"air-cooled node in an architecture drawn for {cooling}: liquid loop unused")
                    status = "compatible-with-notes" if status == "compatible" else status
                elif not arch_liquid and cv in ("dlc", "hybrid", "liquid"):
                    reasons.append(f"{cv} node in an architecture drawn for {cooling}: needs a TCS loop and CDUs")
                    status = "compatible-with-notes" if status == "compatible" else status
                else:
                    reasons.append(f"cooling {cv} matches {cooling}")
            rstd = _rack_standard(e)
            if rstd == "ORv3":
                reasons.append("ORv3 sled (OU pitch, busbar-fed): the generator draws it in an EIA rack; elevation is indicative")
                status = "compatible-with-notes" if status == "compatible" else status
            pw = equipment_power(e, {"nameplate_rule": "psu"})
            if not pw["nameplate_kw"]:
                reasons.append("power not published: rack kW cannot be checked")
                status = "compatible-with-notes" if status == "compatible" else status
            rows.append({"arch": aid, "equipment": eid, "gpu": gpu, "platform": p, "status": status,
                         "compute_ports": cnt or None, "compute_speed_gbps": spd or None, "cooling": cv,
                         "rack_standard": rstd, "nameplate_kw": round(pw["nameplate_kw"], 3) or None,
                         "reasons": reasons})
    return rows
