"""Data locations for the equipment tools: the dcforge-data checkout ($DCFORGE_DATA, see tools/refarch/paths.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from refarch import paths  # noqa: E402

CAT = None


def cat():
    """<data>/catalogue: holds models/ (equipment@0.2), equipment/ (lean seed), research/, netbox/."""
    return paths.cat()


def models():
    return paths.cat("models")
