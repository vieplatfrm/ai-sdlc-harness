#!/usr/bin/env python3
"""`pbi.*` operations for skills and workflows (P9).

    python harness/adapters/pbi.py get-item 123
    python harness/adapters/pbi.py comment 123 --body-file note.md
    python harness/adapters/pbi.py set-status 123 waiting [--step SA]
    python harness/adapters/pbi.py set-label 123 harness:waiting [--off]
    python harness/adapters/pbi.py open-pr --repo org/specs --head spec/123/sa --base main \
        --title "..." --body-file .harness/pr-description.md
    python harness/adapters/pbi.py link 123 --url https://...
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness import config as hc  # noqa: E402
from harness.adapters import get_adapter  # noqa: E402


def _body(args) -> str:
    if getattr(args, "body_file", None):
        return Path(args.body_file).read_text(encoding="utf-8")
    return args.body or ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-dir", default=".", help="repo with harness-overrides.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("get-item")
    sp.add_argument("id")
    sp = sub.add_parser("comment")
    sp.add_argument("id")
    sp.add_argument("--body")
    sp.add_argument("--body-file")
    sp = sub.add_parser("set-status")
    sp.add_argument("id")
    sp.add_argument("state")
    sp.add_argument("--step")
    sp = sub.add_parser("set-label")
    sp.add_argument("id")
    sp.add_argument("label")
    sp.add_argument("--off", action="store_true")
    sp = sub.add_parser("open-pr")
    sp.add_argument("--repo", required=True)
    sp.add_argument("--head", required=True)
    sp.add_argument("--base", required=True)
    sp.add_argument("--title", required=True)
    sp.add_argument("--body")
    sp.add_argument("--body-file")
    sp = sub.add_parser("link")
    sp.add_argument("id")
    sp.add_argument("--url", required=True)
    sp.add_argument("--kind", default="pr")

    args = ap.parse_args(argv)
    cfg = hc.load_config(args.repo_dir)
    adapter = get_adapter(cfg)
    if args.cmd == "get-item":
        print(json.dumps(adapter.get_item(args.id), indent=2))
    elif args.cmd == "comment":
        print(adapter.comment(args.id, _body(args)))
    elif args.cmd == "set-status":
        adapter.set_status(args.id, args.state, args.step)
    elif args.cmd == "set-label":
        adapter.set_label(args.id, args.label, on=not args.off)
    elif args.cmd == "open-pr":
        print(adapter.open_pr(args.repo, args.head, args.base, args.title, _body(args)))
    elif args.cmd == "link":
        adapter.link(args.id, args.url, args.kind)
    return 0


if __name__ == "__main__":
    sys.exit(main())
