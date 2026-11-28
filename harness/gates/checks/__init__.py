"""Entry gate checks E1–E8. One module per check (section 2.1)."""
from __future__ import annotations

from harness.gates.checks import (
    e1_exists,
    e2_approved,
    e3_validators_green,
    e4_decided,
    e5_not_stale,
    e6_trace,
    e7_joins,
    e8_concurrency,
)

ALL = [
    e1_exists,
    e2_approved,
    e3_validators_green,
    e4_decided,
    e5_not_stale,
    e6_trace,
    e7_joins,
    e8_concurrency,
]
