#!/usr/bin/env python3
"""Regenerate the example layouts in out/ (TOOLKIT.md section 8) at sd-dc/rack-layout@0.2.

    tools/make_examples.py [--data DIR]          all public examples (B300, then GB300 NVL72, then the others)
    tools/make_examples.py era-                   only examples whose output name starts with the given prefix(es)
    tools/make_examples.py --project DIR          also the overlay's own examples (DIR/examples.yaml:
                                                  [{name, request}], requests may say `project: true`)

Each example is one generate request; out/<name>/layout.json and index.html (tools/render_html.py) are written.
Only public architectures are listed here; project examples come from the private overlay.
"""
import importlib.util
import pathlib
import sys

_spec = importlib.util.spec_from_file_location("refarch_cli", pathlib.Path(__file__).with_name("refarch.py"))
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)  # tools/refarch.py (the CLI); `refarch` itself is the package tools/refarch/

# HPE publishes per-PSU input only for the XD685 (12 x 3000 W, redundancy not stated), so the examples carry a labelled
# estimate: the same 8 x B300 HGX baseboard draws 14.5 kW in the DGX B300 (NVIDIA's published system figure).
XD685_POWER = [{"target": "equipment:hpe-proliant-compute-xd685-b300-dlc.power.nameplate_kw", "value": 14.5,
                "note": "estimate: HPE publishes per-PSU input only; DGX B300 (same 8 x B300 HGX baseboard) is 14.5 kW",
                "by": "example estimate"}]

EXAMPLES = [
    # B300 (HGX) -- ERA 4-node SU, air and liquid nodes
    ("nvidia-enterprise-ra-hgx-b300-16", "nvidia-enterprise-ra-hgx-b300", 16, None),
    ("nvidia-enterprise-ra-hgx-b300-32", "nvidia-enterprise-ra-hgx-b300", 32, None),          # SYS-822GS-NB3RT (air)
    ("era-b300-32-smc422", "nvidia-enterprise-ra-hgx-b300", 32, "supermicro-sys-422gs-nb3rt-lcc"),  # liquid
    ("era-b300-32-dgx-b300", "nvidia-enterprise-ra-hgx-b300", 32, "nvidia-dgx-b300"),          # air
    ("era-b300-32-dell-xe9780l", "nvidia-enterprise-ra-hgx-b300", 32, "dell-poweredge-xe9780l"),  # liquid, ORv3
    ("era-b300-32-hpe-xd685", "nvidia-enterprise-ra-hgx-b300", 32, "hpe-proliant-compute-xd685-b300-dlc",  # liquid, 5U
     {"overrides": XD685_POWER}),
    ("era-b300-32-4trains", "nvidia-enterprise-ra-hgx-b300", 32, None,               # 4 power trains, rotating pairs
     {"power": {"trains": ["A", "B", "C", "D"], "topology": "distributed-redundant"}}),
    ("nvidia-enterprise-ra-hgx-b300-128", "nvidia-enterprise-ra-hgx-b300", 128, None),
    ("nvidia-dgx-superpod-b300-xdr-72", "nvidia-dgx-superpod-b300-xdr", 72, None),
    ("superpod-b300-xdr-72-smc422", "nvidia-dgx-superpod-b300-xdr", 72, "supermicro-sys-422gs-nb3rt-lcc"),
    ("superpod-b300-xdr-72-virtualised", "nvidia-dgx-superpod-b300-xdr", 72, None,
     {"mgmt": {"deploy": "virtualised", "hypervisor": "proxmox-ve"}}),
    ("nvidia-dgx-superpod-b300-xdr-288", "nvidia-dgx-superpod-b300-xdr", 288, None),
    ("superpod-b300-xdr-72-hpe-xd685", "nvidia-dgx-superpod-b300-xdr", 72, "hpe-proliant-compute-xd685-b300-dlc",
     {"overrides": XD685_POWER}),  # liquid, 5U
    ("nvidia-dgx-superpod-b300-spectrum-x-64", "nvidia-dgx-superpod-b300-spectrum-x", 64, None),
    ("supermicro-supercluster-b300-72n-lc-72", "supermicro-supercluster-b300-72n-lc", 72, None),
    # GB300 NVL72
    ("nvidia-enterprise-ra-gb300-nvl72-4", "nvidia-enterprise-ra-gb300-nvl72", 4, None),
    ("nvidia-dgx-superpod-gb300-8", "nvidia-dgx-superpod-gb300", 8, None),
    ("nvidia-dgx-superpod-gb300-16", "nvidia-dgx-superpod-gb300", 16, None),
    # Vera Rubin NVL72 (1 SU = 3 racks, with the RA's MGX Vera C2 sandbox racks) and RTX PRO (stream D architectures)
    ("nvidia-enterprise-ra-vera-rubin-nvl72-3", "nvidia-enterprise-ra-vera-rubin-nvl72", 3, None),
    ("nvidia-enterprise-ra-rtx-pro-16", "nvidia-enterprise-ra-rtx-pro-2-8-5-200", 16, None),
    # older platforms
    ("nvidia-dgx-basepod-8", "nvidia-dgx-basepod", 8, None),
    ("nvidia-dgx-superpod-b200-127", "nvidia-dgx-superpod-b200", 127, None),
]


def main(argv=None):
    import argparse
    import json as _j
    from refarch import core, paths
    from refarch.catalogue import load_catalogue, load_project
    ap = paths.add_args(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    ap.add_argument("prefixes", nargs="*")
    a = paths.apply_args(ap.parse_args(argv))
    prefixes = a.prefixes
    cat = load_catalogue(with_compat=False)
    out = paths.out_dir()
    for ex in EXAMPLES:
        name, arch, nodes, node = ex[:4]
        if prefixes and not name.startswith(tuple(prefixes)):
            continue
        req = dict(ex[4]) if len(ex) > 4 else {}
        req.update({"arch": arch, "nodes": nodes})
        stp = out / name / "cfd" / "status.json"
        if stp.exists():  # CFD / twin run registry (section 12) so the thermal status survives regeneration
            req["thermal_runs"] = (_j.loads(stp.read_text()) or {}).get("runs") or []
        if node:
            req["node"] = node
        layout = core.generate(req, cat)
        cli.write(layout, out / name)
        cli.report(layout, str(out / name))
    proj_dir = paths.project_root()
    if proj_dir and (proj_dir / "examples.yaml").exists():
        import yaml
        pcat = load_catalogue(with_compat=False, project=proj_dir)
        defaults = pcat.get("project_defaults") or {}
        for ex in yaml.safe_load((proj_dir / "examples.yaml").read_text()) or []:
            if prefixes and not ex["name"].startswith(tuple(prefixes)):
                continue
            req = dict(ex["request"])
            if req.get("project") is True:
                proj = load_project(proj_dir)
                req["project"] = proj
                req.setdefault("library", proj.get("library", "seed"))
                req.setdefault("nameplate_rule", "catalogue")
                req.setdefault("facility", proj.get("facility_inputs") or {})
            for k, v in defaults.items():
                req[k] = {**v, **req.get(k, {})} if isinstance(v, dict) else req.get(k, v)
            layout = core.generate(req, pcat)
            cli.write(layout, out / ex["name"])
            cli.report(layout, str(out / ex["name"]))


if __name__ == "__main__":
    main()
