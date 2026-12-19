import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

REF_SITES = HERE.parents[2] / "reference-sites"


def brief_path(rs_id: str) -> Path:
    return REF_SITES / f"{rs_id}.brief.json"


def site_data(rs_id: str = "rs-10") -> dict:
    from dtcool import brief
    return brief.convert(brief.load_brief(brief_path(rs_id)))


@pytest.fixture
def rs10_dir(tmp_path):
    """rs-10 converted to a site.json in a temporary directory."""
    (tmp_path / "site.json").write_text(json.dumps(site_data("rs-10")))
    return tmp_path
