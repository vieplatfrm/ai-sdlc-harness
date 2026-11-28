#!/usr/bin/env python3
"""Stamp a rendered SVG with the SHA-256 of its diagram source (section 8).

    python harness/diagrams/stamp_svg.py specs/123/diagrams/view-logical.excalidraw [--check]

The `diagrams` validator fails an SVG whose stamp does not match its source,
so an old render cannot pass.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

STAMP_RE = re.compile(r"<!--\s*source-sha256:\s*[0-9a-f]{64}\s*-->\n?")


def stamp(src: Path, svg: Path) -> str:
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    text = STAMP_RE.sub("", svg.read_text(encoding="utf-8"))
    m = re.search(r"<svg\b[^>]*>", text)
    if not m:
        raise ValueError(f"{svg} has no <svg> element")
    comment = f"<!-- source-sha256: {digest} -->"
    svg.write_text(text[:m.end()] + "\n" + comment + text[m.end():], encoding="utf-8")
    return digest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("source", nargs="+")
    ap.add_argument("--check", action="store_true", help="only check, do not write")
    args = ap.parse_args(argv)
    bad = 0
    for s in args.source:
        src = Path(s)
        svg = src.with_suffix(".svg")
        if not svg.is_file():
            print(f"FAIL  {svg} not found")
            bad += 1
            continue
        want = hashlib.sha256(src.read_bytes()).hexdigest()
        if args.check:
            ok = f"source-sha256: {want}" in svg.read_text(encoding="utf-8")
            print(f"{'PASS' if ok else 'FAIL'}  {svg}")
            bad += 0 if ok else 1
        else:
            stamp(src, svg)
            print(f"stamped {svg}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
