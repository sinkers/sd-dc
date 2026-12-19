#!/usr/bin/env python3
"""Build db/refarch.sqlite and db/catalogue.json from the YAML (TOOLKIT.md section 2). YAML stays the source of truth.

    tools/build_db.py            [--db db/refarch.sqlite] [--json db/catalogue.json]

Tables
    equipment        one row per item (models win over seed items of the same id); summary columns + the item JSON
    facts            every leaf field of every item: path, value, conf, src, note (section defaults applied)
    ports            port groups (0.1 `ports[]`)          interfaces    0.2 per-connector interfaces
    power_ports      0.2 power inlets                     liquid_ports  0.2 liquid connectors
    face_features    0.2 positioned features per face
    architectures    one row per architecture            fabrics       one row per fabric of an architecture
    role_equipment   architecture role -> equipment id    node_options  architecture -> GPU node options
    sources          every source (equipment, architecture, sources/sources.yaml) with the item that cites it
    compatibility    architecture x GPU node: status and reasons (refarch.core.compatibility)
    power            per item: nameplate, max demand, typical, derating, design, distribution, liquid split, basis

catalogue.json is the dict refarch.core.generate() takes (equipment, seed, architectures, compatibility); the builder
page loads it in the browser.
"""
import argparse
import datetime
import json
import pathlib
import sqlite3
import sys

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from refarch import core  # noqa: E402
from refarch.catalogue import is_fact, load_catalogue, _jsonable  # noqa: E402

SCHEMA = """
CREATE TABLE equipment (id TEXT PRIMARY KEY, origin TEXT, file TEXT, category TEXT, vendor TEXT, model TEXT,
  platform TEXT, gpu TEXT, gpus INTEGER, cooling TEXT, ru REAL, rack_standard TEXT, weight_kg REAL, status TEXT,
  confidence TEXT, public INTEGER, lod INTEGER, json TEXT);
CREATE TABLE facts (equipment TEXT, path TEXT, value TEXT, conf TEXT, src TEXT, note TEXT);
CREATE TABLE ports (equipment TEXT, grp TEXT, count INTEGER, speed_gbps REAL, connector TEXT, nic TEXT, fabric_role TEXT,
  face TEXT, json TEXT);
CREATE TABLE interfaces (equipment TEXT, name TEXT, label TEXT, type TEXT, grp TEXT, speed_gbps REAL, face TEXT,
  feature TEXT, json TEXT);
CREATE TABLE power_ports (equipment TEXT, name TEXT, type TEXT, maximum_draw_w REAL, allocated_draw_w REAL, face TEXT,
  feature TEXT, json TEXT);
CREATE TABLE liquid_ports (equipment TEXT, name TEXT, type TEXT, json TEXT);
CREATE TABLE face_features (equipment TEXT, face TEXT, feature TEXT, kind TEXT, label TEXT, x_mm REAL, y_mm REAL,
  w_mm REAL, h_mm REAL, port TEXT, method TEXT, tol_mm REAL, json TEXT);
CREATE TABLE architectures (id TEXT PRIMARY KEY, title TEXT, publisher TEXT, version TEXT, date TEXT, status TEXT,
  su_nodes INTEGER, su_gpus INTEGER, default_node TEXT, platforms TEXT, cooling TEXT, rack_u INTEGER,
  compute_rack_kw REAL, url TEXT, json TEXT);
CREATE TABLE fabrics (arch TEXT, id TEXT, role TEXT, tech TEXT, topology TEXT, planes INTEGER, node_ports INTEGER,
  node_port_speed_gbps REAL, leaf_role TEXT, spine_role TEXT, json TEXT);
CREATE TABLE role_equipment (arch TEXT, role TEXT, equipment TEXT);
CREATE TABLE node_options (arch TEXT, equipment TEXT, is_default INTEGER);
CREATE TABLE sources (owner_kind TEXT, owner TEXT, key TEXT, title TEXT, kind TEXT, url TEXT, version TEXT, date TEXT,
  public INTEGER, json TEXT);
CREATE TABLE compatibility (arch TEXT, equipment TEXT, gpu TEXT, platform TEXT, status TEXT, compute_ports INTEGER,
  compute_speed_gbps REAL, cooling TEXT, rack_standard TEXT, nameplate_kw REAL, reasons TEXT);
CREATE TABLE power (equipment TEXT PRIMARY KEY, nameplate_kw REAL, max_demand_kw REAL, typical_kw REAL, derating REAL,
  design_kw REAL, distribution_kw REAL, liquid_fraction REAL, to_liquid_kw REAL, to_air_kw REAL, basis TEXT);
CREATE TABLE software_layers (id TEXT PRIMARY KEY, name TEXT, required TEXT, capabilities TEXT);
CREATE TABLE software_tools (id TEXT PRIMARY KEY, name TEXT, features_tool TEXT, licence TEXT, ha TEXT, json TEXT);
CREATE TABLE tool_layers (tool TEXT, layer TEXT, fills TEXT, basis TEXT);
CREATE TABLE tool_hosts (tool TEXT, role TEXT, count_min INTEGER, count_ha INTEGER, cpu REAL, ram_gb REAL, disk_gb REAL,
  networks TEXT, source TEXT, json TEXT);
CREATE TABLE control_plane_tools (arch TEXT, tool TEXT, quote TEXT);
CREATE TABLE control_plane_stack (arch TEXT, layer TEXT, tool TEXT);
CREATE TABLE control_plane_hosts (arch TEXT, host_role TEXT, qty INTEGER, device_role TEXT, services TEXT, spec TEXT,
  cpu_cores REAL, ram_gb REAL);
CREATE TABLE workload (arch TEXT, workload TEXT, basis TEXT, quote TEXT, src TEXT);
CREATE TABLE sizing_bands (tool TEXT, role TEXT, layer TEXT, count_min INTEGER, count_ha INTEGER, virtualisation TEXT,
  deploy TEXT, band_by TEXT, band_min REAL, band_max REAL, level TEXT, cpu_cores REAL, ram_gb REAL, disk_gb REAL, src TEXT, json TEXT);
CREATE TABLE ra_control_plane_specs (id TEXT PRIMARY KEY, ra TEXT, cpu_cores REAL, ram_gb REAL, disk_gb REAL, src TEXT, json TEXT);
CREATE TABLE hypervisors (id TEXT PRIMARY KEY, min_hosts INTEGER, overhead_cpu REAL, overhead_ram_gb REAL, overhead_conf TEXT, json TEXT);
CREATE TABLE vendor_virtualisation (tool TEXT, role TEXT, virtualised TEXT, src TEXT, json TEXT);
CREATE TABLE mgmt_servers (id TEXT PRIMARY KEY, vendor TEXT, model TEXT, cores_max_total INTEGER, ram_gb_64gb_dimms REAL,
  ram_gb_max REAL, weight_kg REAL, json TEXT);
CREATE TABLE storage_systems (id TEXT PRIMARY KEY, equipment TEXT, ru INTEGER, vendor_min INTEGER, read_gbs REAL, write_gbs REAL,
  json TEXT);
CREATE INDEX facts_eq ON facts(equipment);
CREATE INDEX compat_arch ON compatibility(arch, gpu);
"""


def walk_facts(x, path="", sec=None):
    """Yield (path, value, conf, src, note) for every leaf; section defaults (top-level src/conf) apply below."""
    if is_fact(x):
        src = x.get("src") if x.get("src") is not None else (sec or {}).get("src")
        yield path, x.get("v"), x.get("conf") or (sec or {}).get("conf"), src, x.get("note")
        return
    if isinstance(x, dict):
        if "." not in path and path and ("src" in x or "conf" in x):
            sec = {"src": x.get("src"), "conf": x.get("conf")}
        for k, v in x.items():
            if path and "." not in path and k in ("src", "conf"):
                continue
            yield from walk_facts(v, f"{path}.{k}" if path else str(k), sec)
    elif isinstance(x, list):
        if all(not isinstance(v, (dict, list)) for v in x):
            yield path, x, (sec or {}).get("conf"), (sec or {}).get("src"), None
        else:
            for i, v in enumerate(x):
                yield from walk_facts(v, f"{path}[{i}]", sec)
    else:
        yield path, x, (sec or {}).get("conf"), (sec or {}).get("src"), None


def j(x):
    return json.dumps(_jsonable(x), default=str)


def s(x):
    if x is None:
        return None
    return x if isinstance(x, (int, float, str)) else j(x)


def build(db_path, json_path):
    cat = load_catalogue(with_compat=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    raws = {}
    for p in sorted(paths.cat("equipment").glob("*.yaml")):
        d = yaml.safe_load(p.read_text())
        raws[d["id"]] = ("seed", d)
    model_files = sorted(paths.cat("models").rglob("*.yaml"))
    proj = paths.project_root()
    if proj and (proj / "equipment").is_dir():
        model_files += sorted((proj / "equipment").rglob("*.yaml"))
    for p in model_files:
        if p.name.startswith("_"):
            continue
        d = yaml.safe_load(p.read_text()) or {}
        if d.get("id"):
            raws[d["id"]] = ("model" if str(d.get("schema", "")).startswith("sd-dc/equipment@") else "seed", d)
    eq = cat["equipment"]
    for eid, e in sorted(eq.items()):
        origin, raw = raws.get(eid, ("?", {}))
        gpus = e.get("gpus") or {}
        con.execute("INSERT INTO equipment VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            eid, origin, e.get("_file"), e.get("category"), e.get("vendor"), e.get("model"), e.get("platform"),
            core.GPU_OF_PLATFORM.get(e.get("platform")), core._num(gpus.get("count")),
            e.get("cooling_variant") or (e.get("cooling") or {}).get("method"), core._num(e.get("ru")),
            core._rack_standard(e), core._num(e.get("weight_kg")), e.get("status"), e.get("confidence"),
            int(bool(e.get("public"))), core._num(e.get("lod")), j({k: v for k, v in e.items() if k != "_prov"})))
        for path, v, conf, src, note in walk_facts({k: v for k, v in raw.items() if k != "sources"}):
            con.execute("INSERT INTO facts VALUES (?,?,?,?,?,?)",
                        (eid, path, s(v), conf or e.get("confidence"), s(src), note))
        for p in e.get("ports") or []:
            con.execute("INSERT INTO ports VALUES (?,?,?,?,?,?,?,?,?)", (
                eid, p.get("group"), core._num(p.get("count")), core._num(p.get("speed_gbps")), s(p.get("connector")),
                s(p.get("nic")), p.get("fabric_role"), p.get("face"), j(p)))
        for p in e.get("interfaces") or []:
            con.execute("INSERT INTO interfaces VALUES (?,?,?,?,?,?,?,?,?)", (
                eid, p.get("name"), p.get("label"), p.get("type"), p.get("group"), core._num(p.get("speed_gbps")),
                p.get("face"), p.get("feature"), j(p)))
        for p in e.get("power_ports") or []:
            con.execute("INSERT INTO power_ports VALUES (?,?,?,?,?,?,?,?)", (
                eid, p.get("name"), p.get("type"), core._num(p.get("maximum_draw_w")),
                core._num(p.get("allocated_draw_w")), p.get("face"), p.get("feature"), j(p)))
        for p in e.get("liquid_ports") or []:
            con.execute("INSERT INTO liquid_ports VALUES (?,?,?,?)", (eid, p.get("name") or p.get("id"), s(p.get("type")), j(p)))
        for face, fd in (e.get("faces") or {}).items():
            if not isinstance(fd, dict):
                continue
            for f in fd.get("features") or []:
                con.execute("INSERT INTO face_features VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    eid, face, f.get("id"), f.get("kind"), s(f.get("label")), core._num(f.get("x_mm")),
                    core._num(f.get("y_mm")), core._num(f.get("w_mm")), core._num(f.get("h_mm")), f.get("port"),
                    fd.get("method"), core._num(f.get("tol_mm") or fd.get("tol_mm")), j(f)))
        for src in raw.get("sources") or []:
            if isinstance(src, dict):
                con.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)", (
                    "equipment", eid, src.get("key"), src.get("title"), src.get("kind"), src.get("url"),
                    s(src.get("version")), s(src.get("date")), int(bool(src.get("public", True))), j(src)))
        pw = core.equipment_power(e, {**core.DEFAULTS["power"], "nameplate_rule": "psu"})
        con.execute("INSERT INTO power VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            eid, pw["nameplate_kw"], pw["max_demand_kw"], pw["typical_kw"], pw["derating"], pw["design_kw"],
            pw["distribution_kw"], pw["liquid_fraction"], pw["to_liquid_kw"], pw["to_air_kw"], j(pw["basis"])))
    for aid, a in sorted(cat["architectures"].items()):
        f = a.get("facility") or {}
        node = a.get("node") or {}
        con.execute("INSERT INTO architectures VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            aid, a.get("title"), a.get("publisher"), s(a.get("version")), s(a.get("date")), a.get("status"),
            (a.get("su") or {}).get("nodes"), (a.get("su") or {}).get("gpus"), node.get("default_equipment"),
            ",".join(core.arch_platforms(a, eq)), s(f.get("cooling")), f.get("rack_u"), f.get("compute_rack_kw"),
            a.get("url"), j(a)))
        for fb in a.get("fabrics") or []:
            con.execute("INSERT INTO fabrics VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                aid, fb.get("id"), fb.get("role"), fb.get("tech"), fb.get("topology"), fb.get("planes", 1),
                fb.get("node_ports"), fb.get("node_port_speed_gbps"), (fb.get("roles") or {}).get("leaf"),
                (fb.get("roles") or {}).get("spine"), j(fb)))
        for role, e in (a.get("role_equipment") or {}).items():
            con.execute("INSERT INTO role_equipment VALUES (?,?,?)", (aid, role, e))
        opts = list(dict.fromkeys([node.get("default_equipment")] + list(node.get("options") or [])))
        for o in opts:
            if o:
                con.execute("INSERT INTO node_options VALUES (?,?,?)", (aid, o, int(o == node.get("default_equipment"))))
        for src in a.get("sources") or []:
            if isinstance(src, dict):
                con.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)", (
                    "architecture", aid, src.get("key"), src.get("title"), src.get("kind"), src.get("url"),
                    s(src.get("version")), s(src.get("date")), int(bool(src.get("public", True))), j(src)))
    ds = paths.sources("sources.yaml")
    if ds.exists():
        for src in (yaml.safe_load(ds.read_text()) or {}).get("sources") or []:
            con.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)", (
                "comparison", "catalogue/research/comparison.yaml", src.get("key"), src.get("title"), None, src.get("url"),
                s(src.get("version")), None, int(src.get("access") == "public"), j(src)))
    sw = cat.get("software") or {}
    for L in sw.get("layers") or []:
        con.execute("INSERT INTO software_layers VALUES (?,?,?,?)", (L["id"], L["name"], str(L.get("required")),
                                                                    ",".join(L.get("capabilities") or [])))
    for tid, t in (sw.get("tools") or {}).items():
        con.execute("INSERT INTO software_tools VALUES (?,?,?,?,?,?)", (
            tid, t["name"], t.get("features_tool"), (t.get("profile") or {}).get("licence"), j(t.get("ha")), j(t)))
        for L, v in (t.get("layers") or {}).items():
            con.execute("INSERT INTO tool_layers VALUES (?,?,?,?)", (tid, L, v.get("v"), v.get("basis")))
        for h in t.get("runs_on") or []:
            con.execute("INSERT INTO tool_hosts VALUES (?,?,?,?,?,?,?,?,?,?)", (
                tid, h.get("role"), h.get("count_min"), h.get("count_ha"), core._num(h.get("cpu")),
                core._num(h.get("ram_gb")), core._num(h.get("disk_gb")), ",".join(h.get("networks") or []),
                h.get("url") or h.get("source"), j(h)))
    for aid, a in cat["architectures"].items():
        cp = a.get("control_plane") or {}
        for t in cp.get("tools") or []:
            con.execute("INSERT INTO control_plane_tools VALUES (?,?,?)", (aid, t["tool"], t.get("quote")))
        for L, t in (cp.get("stack") or {}).items():
            con.execute("INSERT INTO control_plane_stack VALUES (?,?,?)", (aid, L, t))
        for h in cp.get("hosts") or []:
            con.execute("INSERT INTO control_plane_hosts VALUES (?,?,?,?,?,?,?,?)", (
                aid, h["host_role"], h.get("qty"), h.get("device_role"), ",".join(h.get("services") or []),
                h.get("spec_published") or h.get("spec"), h.get("cpu_cores"), h.get("ram_gb")))
        w = a.get("workload") or {}
        if w:
            for c in (w.get("classes") or ["not stated"]):
                con.execute("INSERT INTO workload VALUES (?,?,?,?,?)", (
                    aid, c, w.get("basis"), " | ".join(w.get("quotes") or []), (w.get("src") or {}).get("url")))
    szg = (sw.get("sizing") or {})
    for tid, t in (szg.get("tools") or {}).items():
        if not isinstance(t, dict):
            continue
        for ro in t.get("roles") or []:
            c = ro.get("count") or {}
            vv = (ro.get("virtualisation") or t.get("virtualisation") or {}).get("v")
            for b in ro.get("bands") or [{}]:
                for lvl in ("minimum", "recommended"):
                    sp = b.get(lvl) if isinstance(b.get(lvl), dict) else None
                    if sp is None and lvl == "recommended" and b.get("ra_spec"):
                        sp, lvl = {}, "ra_spec:" + str(b["ra_spec"].get("ref"))
                    if sp is None:
                        continue
                    con.execute("INSERT INTO sizing_bands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                        tid, ro.get("role"), ro.get("layer"), c.get("min"), c.get("ha"), vv, ro.get("deploy"), b.get("by"),
                        b.get("min"), b.get("max"), lvl, core._num(sp.get("cpu_cores")), core._num(sp.get("ram_gb")),
                        core._num(sp.get("disk_gb")), s(b.get("src") or ro.get("src")), j(b)))
    for k, v in (szg.get("ra_specs") or {}).items():
        con.execute("INSERT INTO ra_control_plane_specs VALUES (?,?,?,?,?,?,?)", (k, v.get("ra"), core._num(v.get("cpu_cores")),
                    core._num(v.get("ram_gb")), core._num(v.get("disk_gb")), s(v.get("src")), j(v)))
    vt = sw.get("virtualisation") or {}
    for h in vt.get("hypervisors") or []:
        ov = (h.get("overhead") or {}).get("planning") or {}
        con.execute("INSERT INTO hypervisors VALUES (?,?,?,?,?,?)", (h["id"], (h.get("ha") or {}).get("min_hosts"),
                    core._num(ov.get("cpu_cores")), core._num(ov.get("ram_gb")), ov.get("conf"), j(h)))
    for x in vt.get("vendor_support") or []:
        con.execute("INSERT INTO vendor_virtualisation VALUES (?,?,?,?,?)", (x["tool"], x.get("role"), x.get("virtualised"),
                    s(x.get("src")), j(x)))
    for x in (sw.get("mgmt_servers") or {}).get("servers") or []:
        con.execute("INSERT INTO mgmt_servers VALUES (?,?,?,?,?,?,?,?)", (x["id"], x.get("vendor"), x.get("model"),
                    x.get("cores_max_total"), x.get("ram_gb_64gb_dimms"), x.get("ram_gb_max"), core._num(x.get("weight_kg")), j(x)))
    for k, v in ((cat.get("storage_sizing") or {}).get("systems") or {}).items():
        pf = v.get("perf") or {}
        g = lambda q: core._num(q.get("v")) if isinstance(q, dict) else core._num(q)
        con.execute("INSERT INTO storage_systems VALUES (?,?,?,?,?,?,?)", (k, s(v.get("equipment")), s(v.get("ru")),
                    s(v.get("vendor_min")), g(pf.get("read_gbs")), g(pf.get("write_gbs")), j(v)))
    for r in cat["compatibility"]:
        con.execute("INSERT INTO compatibility VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            r["arch"], r["equipment"], r["gpu"], r["platform"], r["status"], r.get("compute_ports"),
            r.get("compute_speed_gbps"), r.get("cooling"), r.get("rack_standard"), r.get("nameplate_kw"),
            "; ".join(r["reasons"])))
    con.commit()
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in (
        "equipment", "facts", "ports", "interfaces", "power_ports", "liquid_ports", "face_features", "architectures",
        "fabrics", "role_equipment", "node_options", "sources", "compatibility", "power", "software_tools", "tool_layers",
        "tool_hosts", "control_plane_tools", "control_plane_hosts", "workload", "sizing_bands", "hypervisors",
        "mgmt_servers", "storage_systems")}
    con.close()
    slim = dict(cat, built=datetime.date.today().isoformat())
    json_path.write_text(json.dumps(slim, separators=(",", ":"), default=str))
    print(f"{db_path}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    print(f"{json_path}: {json_path.stat().st_size / 1e6:.2f} MB")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(paths.db_dir("refarch.sqlite")))
    ap.add_argument("--json", default=str(paths.db_dir("catalogue.json")))
    paths.add_args(ap)
    a = paths.apply_args(ap.parse_args())
    build(pathlib.Path(a.db), pathlib.Path(a.json))


if __name__ == "__main__":
    main()
