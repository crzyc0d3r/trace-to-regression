"""Persistence for traces: one JSON file per run under runs/traces/."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

from .config import TRACES_DIR, ensure_dirs
from .tracing import Trace


def save_trace(trace: Trace) -> Path:
    ensure_dirs()
    path = TRACES_DIR / f"{trace.trace_id}.json"
    path.write_text(json.dumps(trace.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def list_trace_ids() -> List[str]:
    ensure_dirs()
    return sorted(p.stem for p in TRACES_DIR.glob("*.json"))


def load_trace(trace_id: str) -> Trace:
    path = TRACES_DIR / f"{trace_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"no trace with id {trace_id!r} under {TRACES_DIR}")
    return Trace.from_dict(json.loads(path.read_text(encoding="utf-8")))


def latest_trace(status: Optional[str] = None) -> Optional[Trace]:
    """Most recent trace, optionally filtered by status ('ok' or 'error')."""
    for trace_id in reversed(list_trace_ids()):
        trace = load_trace(trace_id)
        if status is None or trace.status == status:
            return trace
    return None
