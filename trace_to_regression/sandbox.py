"""The agent sandbox: rerun the exact failing input end to end.

A patch that "looks right" is not a verified fix. The sandbox replays the
original task against the current (patched) configuration, producing a fresh
trace that can be compared side by side with the failing one.
"""

from __future__ import annotations

from . import config as cfg
from .agent import run_agent
from .trace_store import save_trace
from .tracing import Trace


def rerun(task: str, llm) -> Trace:
    """Run the same task again with the current working config."""
    trace = run_agent(task, cfg.load_config(), llm)
    save_trace(trace)
    return trace


def compare(before: Trace, after: Trace) -> str:
    lines = ["--- before vs after ---"]

    failing = before.deepest_failure()
    fail_at = f" at {failing.name}" if failing else ""
    fail_err = f" -- {failing.error}" if failing and failing.error else ""
    lines.append(
        f"before {before.trace_id}: {before.status.upper()}{fail_at}{fail_err}"[:160]
    )

    answer = (after.final_answer or "").strip()
    if len(answer) > 110:
        answer = answer[:107] + "..."
    lines.append(
        f"after  {after.trace_id}: {after.status.upper()} "
        f"({len(after.spans)} spans) -- {answer}"
    )

    if before.status == "error" and after.status == "ok":
        lines.append("verdict: FIX VERIFIED - the input that failed now succeeds")
    elif after.status == "ok":
        lines.append("verdict: run is healthy")
    else:
        lines.append("verdict: NOT FIXED - the rerun still fails")
    return "\n".join(lines)
