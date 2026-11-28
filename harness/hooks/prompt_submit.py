#!/usr/bin/env python3
"""UserPromptSubmit: log the prompt (secrets are masked by the audit log)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.hooks import common  # noqa: E402


def main() -> int:
    data = common.read_input()
    run = common.current_run(data)
    common.log(run, "prompt", step="prompt", input_hash=common.input_hash(data.get("prompt")),
               result=common.truncate(data.get("prompt") or "", 20000))
    return 0


if __name__ == "__main__":
    sys.exit(main())
