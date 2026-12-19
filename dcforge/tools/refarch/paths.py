"""Where dcforge finds its data (DEPLOY-CONTRACT.md section 2). No private default is compiled in.

Data root (a dcforge-data checkout, the directory that holds `catalogue/`), first hit wins:
    set_data_root(path) (the CLIs' --data), $DCFORGE_DATA (or $REFARCH_DATA), <code>/.data/dcforge-data
Project overlay (private, optional): set_project(path) (--project), $DCFORGE_PROJECT (or $REFARCH_PROJECT).

Layout of the data root:
    catalogue/architectures  catalogue/equipment (lean seed)  catalogue/models (equipment@0.2)
    catalogue/software  catalogue/rules (cabling, thermal, storage-sizing)  catalogue/ontology
    catalogue/models3d  catalogue/research  catalogue/cluster-ops  catalogue/netbox  sources/  reports/  schema/
"""
import os
import pathlib

CODE_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent      # dcforge/
TOOLS = CODE_ROOT / "tools"
DEFAULT_CHECKOUT = CODE_ROOT / ".data" / "dcforge-data"
DATA_REPO_URL = "https://github.com/sinkers/dcforge-data"

_data = None
_project = None


class DataNotFound(RuntimeError):
    pass


def _env(*names):
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return None


def set_data_root(p):
    global _data
    _data = pathlib.Path(p).expanduser().resolve() if p else None
    if _data:
        os.environ["DCFORGE_DATA"] = str(_data)       # so subprocesses (3D builds, thermal runs) see it


def set_project(p):
    global _project
    _project = pathlib.Path(p).expanduser().resolve() if p else None
    if _project:
        os.environ["DCFORGE_PROJECT"] = str(_project)


def data_root():
    for cand in (_data, _env("DCFORGE_DATA", "REFARCH_DATA"), DEFAULT_CHECKOUT):
        if cand and (pathlib.Path(cand) / "catalogue").is_dir():
            return pathlib.Path(cand).resolve()
    raise DataNotFound(
        "dcforge data not found. Pass --data <dcforge-data checkout>, set DCFORGE_DATA, or run "
        f"`python3 tools/fetch_data.py` to clone {DATA_REPO_URL} into {DEFAULT_CHECKOUT}.")


def project_root():
    p = _project or _env("DCFORGE_PROJECT", "REFARCH_PROJECT")
    return pathlib.Path(p).expanduser().resolve() if p else None


def cat(*parts):
    return data_root().joinpath("catalogue", *parts)


def sources(*parts):
    return data_root().joinpath("sources", *parts)


def data(*parts):
    return data_root().joinpath(*parts)


def rel(p):
    """Path relative to the data root (as stored in `_file` and used by correction PRs), else as given."""
    p = pathlib.Path(p).resolve()
    try:
        return str(p.relative_to(data_root()))
    except (ValueError, DataNotFound):
        pr = project_root()
        if pr:
            try:
                return "project:" + str(p.relative_to(pr))
            except ValueError:
                pass
        return str(p)


def out_dir(*parts):
    return pathlib.Path(_env("DCFORGE_OUT", "REFARCH_OUT") or CODE_ROOT / "out").joinpath(*parts)


def db_dir(*parts):
    return pathlib.Path(_env("DCFORGE_DB_DIR") or CODE_ROOT / "db").joinpath(*parts)


def add_args(ap, project=True):
    """--data and --project on an argparse parser; call apply_args(ns) after parse_args()."""
    ap.add_argument("--data", help="dcforge-data checkout (else $DCFORGE_DATA or .data/dcforge-data)")
    if project:
        ap.add_argument("--project", help="private project overlay directory (else $DCFORGE_PROJECT)")
    return ap


def apply_args(ns):
    if getattr(ns, "data", None):
        set_data_root(ns.data)
    if getattr(ns, "project", None):
        set_project(ns.project)
    return ns


def overlay_file(arch_id):
    """Ontology overlay for an architecture: the data repo's, else the project overlay's overlays/<id>.yaml."""
    p = cat("ontology", "overlays") / f"{arch_id}.yaml"
    pr = project_root()
    if not p.exists() and pr and (pr / "overlays" / f"{arch_id}.yaml").exists():
        return pr / "overlays" / f"{arch_id}.yaml"
    return p
