#!/usr/bin/env python3
"""Query db/refarch.sqlite (built by tools/build_db.py).

    rdb.py servers [--gpu B300] [--cooling air|dlc|hybrid] [--vendor Dell] [--arch <id>]   GPU nodes and rack systems
    rdb.py arch [<id>]                     architectures, or one: fabrics, roles, node options, compatible nodes
    rdb.py compat --arch <id> [--gpu B300] [--all]   compatibility rows with reasons (--all includes incompatible)
    rdb.py item <equipment-id> [--facts power]       one item: summary, power with basis, ports, facts (path prefix)
    rdb.py software [--layer boot]          tools per layer (fills yes/partial) with published host minimums
    rdb.py controlplane <arch-id>          the RA's control-plane tools, layer assignments and hosts
    rdb.py workload                        workload per architecture with the RA's wording
    rdb.py sources [--owner <id>]
    rdb.py sql "<select ...>"
"""
import argparse
import json
import pathlib
import sqlite3
import sys

DB = pathlib.Path(__file__).resolve().parent.parent / "db" / "refarch.sqlite"


def table(rows, cols):
    rows = [["" if v is None else str(v) for v in r] for r in rows]
    w = [min(60, max([len(c)] + [len(r[i]) for r in rows])) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w[i]) for i, c in enumerate(cols)))
    for r in rows:
        print("  ".join(v[:60].ljust(w[i]) for i, v in enumerate(r)))
    print(f"({len(rows)} rows)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(DB))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("servers")
    s.add_argument("--gpu")
    s.add_argument("--cooling")
    s.add_argument("--vendor")
    s.add_argument("--arch")
    a_ = sub.add_parser("arch")
    a_.add_argument("id", nargs="?")
    c = sub.add_parser("compat")
    c.add_argument("--arch", required=True)
    c.add_argument("--gpu")
    c.add_argument("--all", action="store_true")
    i = sub.add_parser("item")
    i.add_argument("id")
    i.add_argument("--facts", help="path prefix, e.g. power or electrical.psu")
    sw = sub.add_parser("software")
    sw.add_argument("--layer")
    cpp = sub.add_parser("controlplane")
    cpp.add_argument("id")
    sub.add_parser("workload")
    so = sub.add_parser("sources")
    so.add_argument("--owner")
    q = sub.add_parser("sql")
    q.add_argument("query")
    a = ap.parse_args()
    if not pathlib.Path(a.db).exists():
        sys.exit(f"{a.db} missing: run tools/build_db.py")
    con = sqlite3.connect(a.db)
    if a.cmd == "servers":
        sql = ("SELECT e.id, e.vendor, e.model, e.gpu, e.cooling, e.ru, e.rack_standard, p.nameplate_kw, p.max_demand_kw "
               "FROM equipment e JOIN power p ON p.equipment = e.id WHERE (e.category LIKE 'it.gpu_server%' OR "
               "e.category LIKE 'it.rack.nvl%') AND e.gpu IS NOT NULL")
        args = []
        if a.gpu:
            sql += " AND upper(e.gpu) = upper(?)"
            args.append(a.gpu)
        if a.cooling:
            sql += " AND e.cooling = ?"
            args.append(a.cooling)
        if a.vendor:
            sql += " AND e.vendor LIKE ?"
            args.append(a.vendor + "%")
        if a.arch:
            sql += " AND e.id IN (SELECT equipment FROM compatibility WHERE arch = ? AND status != 'incompatible')"
            args.append(a.arch)
        table(con.execute(sql + " ORDER BY e.gpu, e.vendor, e.id", args).fetchall(),
              ["id", "vendor", "model", "gpu", "cooling", "ru", "rack", "nameplate_kw", "max_kw"])
    elif a.cmd == "arch":
        if not a.id:
            table(con.execute("SELECT id, publisher, version, su_nodes, platforms, cooling, compute_rack_kw, default_node "
                              "FROM architectures ORDER BY id").fetchall(),
                  ["id", "publisher", "version", "su_nodes", "platforms", "cooling", "rack_kw", "default_node"])
        else:
            r = con.execute("SELECT title, url, su_nodes, su_gpus, platforms, cooling, rack_u, compute_rack_kw, default_node "
                            "FROM architectures WHERE id = ?", (a.id,)).fetchone()
            if not r:
                sys.exit(f"no architecture {a.id}")
            print(f"{a.id}: {r[0]}\n  {r[1]}\n  SU {r[2]} nodes / {r[3]} GPUs; platforms {r[4]}; cooling {r[5]}; "
                  f"{r[6]}U racks, compute rack {r[7]} kW; default node {r[8]}\n")
            table(con.execute("SELECT id, role, topology, planes, node_ports, node_port_speed_gbps, leaf_role, spine_role, tech "
                              "FROM fabrics WHERE arch = ?", (a.id,)).fetchall(),
                  ["fabric", "role", "topology", "planes", "node_ports", "gbps", "leaf", "spine", "tech"])
            table(con.execute("SELECT role, equipment FROM role_equipment WHERE arch = ?", (a.id,)).fetchall(), ["role", "equipment"])
            table(con.execute("SELECT status, count(*) FROM compatibility WHERE arch = ? GROUP BY status", (a.id,)).fetchall(),
                  ["compatibility", "nodes"])
    elif a.cmd == "compat":
        sql = "SELECT equipment, gpu, status, nameplate_kw, reasons FROM compatibility WHERE arch = ?"
        args = [a.arch]
        if a.gpu:
            sql += " AND upper(gpu) = upper(?)"
            args.append(a.gpu)
        if not a.all:
            sql += " AND status != 'incompatible'"
        for eq, gpu, st, kw, why in con.execute(sql + " ORDER BY status, equipment", args):
            print(f"{st:22} {eq:40} {gpu or '':6} {kw or '':>8}  {why}")
    elif a.cmd == "item":
        r = con.execute("SELECT id, category, vendor, model, platform, cooling, ru, rack_standard, weight_kg, confidence, file "
                        "FROM equipment WHERE id = ?", (a.id,)).fetchone()
        if not r:
            sys.exit(f"no equipment {a.id}")
        print(" | ".join(str(x) for x in r))
        p = con.execute("SELECT nameplate_kw, max_demand_kw, typical_kw, derating, design_kw, distribution_kw, "
                        "liquid_fraction, basis FROM power WHERE equipment = ?", (a.id,)).fetchone()
        print(f"power: nameplate {p[0]} kW, max demand {p[1]}, typical {p[2]}, derating {p[3]:.4f}, design {p[4]:.3f}, "
              f"distribution {p[5]:.3f}, liquid fraction {p[6]}")
        for k, v in json.loads(p[7]).items():
            print(f"  {k}: {v}")
        table(con.execute("SELECT grp, count, speed_gbps, connector, fabric_role FROM ports WHERE equipment = ?",
                          (a.id,)).fetchall(), ["group", "count", "gbps", "connector", "fabric_role"])
        if a.facts is not None:
            table(con.execute("SELECT path, value, conf, src, note FROM facts WHERE equipment = ? AND path LIKE ?",
                              (a.id, a.facts + "%")).fetchall(), ["path", "value", "conf", "src", "note"])
    elif a.cmd == "software":
        sql = ("SELECT l.layer, l.tool, l.fills, h.role, h.count_ha, h.cpu, h.ram_gb, h.disk_gb FROM tool_layers l "
               "LEFT JOIN tool_hosts h ON h.tool = l.tool")
        args = []
        if a.layer:
            sql += " WHERE l.layer = ?"
            args.append(a.layer)
        table(con.execute(sql + " ORDER BY l.layer, l.fills DESC, l.tool", args).fetchall(),
              ["layer", "tool", "fills", "host role", "ha", "cpu", "ram_gb", "disk_gb"])
    elif a.cmd == "controlplane":
        table(con.execute("SELECT tool, quote FROM control_plane_tools WHERE arch = ?", (a.id,)).fetchall(), ["tool", "RA wording"])
        table(con.execute("SELECT layer, tool FROM control_plane_stack WHERE arch = ?", (a.id,)).fetchall(), ["layer", "tool (RA)"])
        table(con.execute("SELECT host_role, qty, device_role, services, spec FROM control_plane_hosts WHERE arch = ?",
                          (a.id,)).fetchall(), ["host role", "qty", "device", "services", "spec"])
    elif a.cmd == "workload":
        table(con.execute("SELECT arch, workload, basis, quote FROM workload ORDER BY arch").fetchall(),
              ["arch", "workload", "basis", "RA wording"])
    elif a.cmd == "sources":
        sql, args = "SELECT owner_kind, owner, key, title, url, date FROM sources", []
        if a.owner:
            sql += " WHERE owner = ?"
            args.append(a.owner)
        table(con.execute(sql, args).fetchall(), ["kind", "owner", "key", "title", "url", "date"])
    else:
        cur = con.execute(a.query)
        table(cur.fetchall(), [d[0] for d in cur.description])


if __name__ == "__main__":
    main()
