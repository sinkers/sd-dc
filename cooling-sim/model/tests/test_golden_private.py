"""Golden figures (V1-V4) against private site data.

Runs only when DTCOOL_SITES_DIR points at a private sites directory holding
<site>/golden.json and <site>/golden_cases.json (see dtcool.golden); skips
otherwise, so public CI runs without project data. Each private site file is
also validated against the schema.
"""

import pytest

from dtcool import golden, params

SITES = golden.sites_dir_from_env()
DIRS = golden.case_dirs(SITES) if SITES and SITES.is_dir() else []
pytestmark = pytest.mark.skipif(not DIRS, reason="DTCOOL_SITES_DIR not set or has no golden_cases.json")


@pytest.mark.parametrize("site_dir", DIRS, ids=[d.name for d in DIRS])
def test_private_site_files_validate(site_dir):
    for f in sorted(site_dir.glob("site*.json")):
        if f.name.endswith(".seed.json"):
            continue
        params.load_site(f)


@pytest.mark.parametrize("site_dir", DIRS, ids=[d.name for d in DIRS])
def test_golden_cases(site_dir):
    rows = golden.run_cases(site_dir)
    print("\n" + golden.report(rows))
    failed = [r for r in rows if r["status"] == "FAIL"]
    assert not failed, golden.report(failed)
