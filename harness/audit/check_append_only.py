#!/usr/bin/env python3
"""CI check for the audit repo: a commit may only ADD files under runs/.

    python check_append_only.py --base <sha> --head <sha> [--repo .]
"""
from __future__ import annotations

import argparse
import subprocess
import sys


def problems(repo: str, base: str, head: str) -> list[str]:
    out = subprocess.run(["git", "-C", repo, "diff", "--name-status", "--no-renames", base, head],
                         capture_output=True, text=True, check=True).stdout
    bad = []
    for row in out.splitlines():
        status, _, path = row.partition("\t")
        if status != "A":
            bad.append(f"{status} {path}: existing files cannot change or be deleted")
        elif not path.startswith("runs/"):
            bad.append(f"A {path}: files must be under runs/")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--repo", default=".")
    args = ap.parse_args(argv)
    bad = problems(args.repo, args.base, args.head)
    for b in bad:
        print(f"FAIL  {b}")
    if not bad:
        print("PASS  append-only")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
