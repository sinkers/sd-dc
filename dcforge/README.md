# dcforge

dcforge is the software-defined data centre toolkit's layout engine. You choose an architecture, a GPU platform, a
server and a node count, and it generates a rack and hall layout from published reference architectures. Every
figure in the layout carries its source and confidence.

This folder holds the **code** only. It is MIT-licensed with the rest of sd-dc. The catalogue (equipment,
architectures, software, sizing rules, ontology, 3D specs and sources) lives in the public data repo
[`sinkers/dcforge-data`](https://github.com/sinkers/dcforge-data). Project-specific data (your own rack templates,
defaults and private equipment) goes in a **project overlay** that you keep private. No private value is compiled into
the code.

## What is here

| Path | What |
|---|---|
| `tools/refarch/` | generator core (`core.py`, pure Python, also runs in the browser via Pyodide), `cabling.py`, `thermal.py`, `onto.py`, catalogue loader (`catalogue.py`), data paths (`paths.py`), remote catalogue loader (`remote.py`) |
| `tools/refarch.py` | CLI: `list`, `generate`, `build`, `check-templates` |
| `tools/build_db.py`, `tools/rdb.py` | builds `catalogue.json` and the SQLite DB from the data repo; queries it |
| `tools/viewer/`, `tools/render_html.py` | static layout viewer and in-browser cluster builder |
| `tools/check_ontology.py`, `build_overlays.py`, `render_ontology.py`, `to_industroml.py` | ontology tools |
| `tools/to_cfd.py`, `tools/thermal.py` | CFD case and digital-twin export, thermal run registry |
| `tools/to_netbox_devicetypes.py`, `to_site_model.py`, `export_glb.py` | exporters |
| `tools/build_comparison.py`, `build_agentic_map.py`, `build_cluster_ops_map.py`, `build_software.py`, `apply_workload.py`, `apply_smc_manuals.py` | build research pages and derived catalogue files in the data repo |
| `equipment/tools/` | `equipment@0.2` schema and validator, NetBox export, comparison builder |
| `models3d/` | 3D build pipeline (FreeCAD + glTF), rack assembler, DGX B200 proof of concept |
| `service/` | REST + MCP service: Google sign-in, saved layouts, overrides, reviewed corrections opened as PRs on `dcforge-data` |
| `tests/` | public tests, using public data only |
| `docs/TOOLKIT.md` | data contracts between the generator, viewer, 3D models, cabling, thermal and service |
| `DEPLOY-CONTRACT.md` | where code and data live, how the catalogue is fetched, environment variables |

## Quick start

```sh
pip install pyyaml                                # the generator core itself needs only the standard library
python3 dcforge/tools/fetch_data.py               # clones dcforge-data into dcforge/.data/ (or pass --data DIR)
python3 dcforge/tools/build_db.py                 # -> dcforge/db/catalogue.json + refarch.sqlite
python3 dcforge/tools/refarch.py list
python3 dcforge/tools/refarch.py generate --arch nvidia-enterprise-ra-hgx-b300 --nodes 32 --out dcforge/out/era-32
python3 dcforge/tools/make_examples.py            # all public example layouts into dcforge/out/
python3 dcforge/tools/viewer/build.py --all --builder dcforge/out/builder
```

How the tools find the data, first hit wins: `--data DIR`, then `$DCFORGE_DATA`, then `dcforge/.data/dcforge-data`.
Tools that only need the built catalogue also accept `--catalogue <path|https url>` or `$DCFORGE_CATALOGUE`, for example
`https://github.com/sinkers/dcforge-data/releases/latest/download/catalogue.json`.

## Project overlays (private)

```sh
python3 dcforge/tools/refarch.py generate --arch <arch> --nodes 264 --project ~/my-project --out out/my-project
python3 dcforge/tools/build_db.py --project ~/my-project --json /private/path/catalogue.json   # never publish
```

A project directory may hold `templates.yaml`, `defaults.yaml`, `equipment/*.yaml`, `architectures/*.yaml`,
`overlays/*.yaml`, `thermal.yaml`, `storage-sizing.yaml` and `examples.yaml` (see `DEPLOY-CONTRACT.md` section 3). A
catalogue built with an overlay is marked `public: false`. The service will not publish corrections to overlay items.

## Tests

```sh
DCFORGE_DATA=<dcforge-data checkout> python3 -m pytest dcforge/tests dcforge/service/tests
```

## Corrections and data changes

Data changes go to `sinkers/dcforge-data` as pull requests, with evidence. Its `CONTRIBUTING.md` and `UPDATING.md`
describe the process. The service's reviewed-corrections flow opens those PRs for you.
