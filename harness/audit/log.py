"""Write and verify the per-run audit log `events.jsonl` (section 11.1, stage 1).

Each line is one JSON event. `prev_hash` is the SHA-256 of the previous line
(64 zeros for the first line). Removing or changing a line breaks the chain.
Secrets are masked before the write.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import uuid
from pathlib import Path

EVENTS = "events.jsonl"
RUN_META = "run.json"
GENESIS = "0" * 64
FIELDS = ("run_id", "harness_version", "template_version", "source", "pbi_id", "role", "step",
          "repo", "pr_url", "timestamp", "event", "tool", "input_hash", "result", "tokens",
          "cost", "artifact_path", "prev_hash")
MASK = "***"

SECRET_PATTERNS = [
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(authorization:\s*(?:bearer|basic|token)\s+)[^\s\"']+"),
    re.compile(r"(?i)(x-access-token:)[^@\s\"']+"),
]
SECRET_ENV_NAME = re.compile(r"(?i)(token|secret|password|passwd|private_key|api_key|apikey|_key$)")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]


def _secret_env_values() -> list[str]:
    vals = [v for k, v in os.environ.items() if SECRET_ENV_NAME.search(k) and v and len(v) >= 8]
    return sorted(set(vals), key=len, reverse=True)


def redact(value, env_values: list[str] | None = None):
    """Mask secret patterns and the values of secret env vars. Prompts and tool
    results stay. Only secrets are masked."""
    env_values = _secret_env_values() if env_values is None else env_values
    if isinstance(value, str):
        for v in env_values:
            value = value.replace(v, MASK)
        for pat in SECRET_PATTERNS:
            value = pat.sub(lambda m: (m.group(1) if m.groups() else "") + MASK, value)
        return value
    if isinstance(value, dict):
        return {k: redact(v, env_values) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, env_values) for v in value]
    return value


def line_hash(line: str) -> str:
    return hashlib.sha256(line.rstrip("\n").encode("utf-8")).hexdigest()


def read_meta(run_dir: Path) -> dict:
    p = Path(run_dir) / RUN_META
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def init_run(run_dir: Path, **meta) -> dict:
    """Create the run folder and run.json (static fields of every event)."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    current = read_meta(run_dir)
    if not current:
        current = {"run_id": meta.pop("run_id", None) or run_dir.name, "started": now()}
    current.update({k: v for k, v in meta.items() if v is not None})
    (run_dir / RUN_META).write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def append(run_dir: Path, event: dict) -> dict:
    """Append one event under an exclusive lock and return the written record."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    meta = read_meta(run_dir)
    record = {f: None for f in FIELDS}
    for key in FIELDS:
        if key in meta:
            record[key] = meta[key]
    record["run_id"] = record["run_id"] or run_dir.name
    record["source"] = record["source"] or ("ci" if os.environ.get("GITHUB_ACTIONS") else "local")
    record.update(event)
    record["timestamp"] = record.get("timestamp") or now()
    record = redact(record)
    path = run_dir / EVENTS
    with open(path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            fh.seek(0)
            last = None
            for line in fh:
                if line.strip():
                    last = line
            record["prev_hash"] = line_hash(last) if last else GENESIS
            fh.seek(0, os.SEEK_END)
            fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
    return record


def verify(path: Path) -> tuple[bool, int, str, str]:
    """(valid, number of events, message, final hash)."""
    path = Path(path)
    if path.is_dir():
        path = path / EVENTS
    if not path.is_file():
        return False, 0, f"{path} not found", ""
    prev, n = GENESIS, 0
    last_line = None
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            return False, n, f"line {i}: not JSON", ""
        if rec.get("prev_hash") != prev:
            return False, n, f"line {i}: chain broken (prev_hash does not match line {i - 1})", ""
        prev = line_hash(line)
        last_line = line
        n += 1
    if last_line is None:
        return False, 0, "no events", ""
    return True, n, "chain valid", prev
