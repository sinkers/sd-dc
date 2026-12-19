#!/usr/bin/env python3
"""Clone or update the public data repo into dcforge/.data/dcforge-data (DEPLOY-CONTRACT.md section 2).

    python3 tools/fetch_data.py [--ref main|vX.Y.Z] [--url https://github.com/sinkers/dcforge-data]

Afterwards the tools find the data without --data. $DCFORGE_DATA_REF sets the default ref.
"""
import argparse
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from refarch import paths  # noqa: E402


def git(*a, cwd=None):
    subprocess.run(["git", *a], cwd=cwd, check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default=os.environ.get("DCFORGE_DATA_REF", "main"))
    ap.add_argument("--url", default=paths.DATA_REPO_URL)
    a = ap.parse_args()
    dst = paths.DEFAULT_CHECKOUT
    if not (dst / ".git").exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "--quiet", a.url, str(dst))
    git("fetch", "--quiet", "--tags", "origin", cwd=dst)
    git("checkout", "--quiet", a.ref, cwd=dst)
    if not a.ref.startswith("v"):
        git("pull", "--quiet", "--ff-only", "origin", a.ref, cwd=dst)
    print(f"{dst} at {subprocess.run(['git', 'describe', '--tags', '--always'], cwd=dst, capture_output=True, text=True).stdout.strip()}")


if __name__ == "__main__":
    main()
