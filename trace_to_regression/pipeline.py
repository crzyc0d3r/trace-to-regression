"""The repair-and-lock pipeline: stages 2-6 of the loop.

    bad trace -> root cause -> diff -> approve -> rerun -> regression locked

Stage 1 (the production run that produced the bad trace) lives wherever the
agent runs; see main.py. Everything after that is the same regardless of how
the failure happened, which is the whole point: the loop is generic over the
trace, not over the bug.
"""

from __future__ import annotations

from . import patcher, sandbox, testsuite
from .diagnoser import DiagnosisError, propose_fix
from .tracing import Trace, render_trace


def banner(text: str) -> None:
    print(f"\n=== {text} ===")


def repair_and_lock(trace: Trace, llm, assume_yes: bool = False) -> int:
    """Run diagnosis -> approval -> apply -> sandbox rerun -> regression lock.

    Returns a process exit code (0 = repaired and locked).
    """
    banner("[2/6] DIAGNOSIS - walk the span tree, read config + source")
    try:
        proposal = propose_fix(llm, trace)
    except DiagnosisError as exc:
        print(f"[diagnose] {exc}")
        return 1

    banner("[3/6] PROPOSED FIX - git-style diff, waiting for approval")
    patcher.show_proposal(proposal)
    if not patcher.request_approval(assume_yes):
        print("[patch] fix rejected; nothing was modified. The loop stops here.")
        return 1

    banner("[4/6] APPLY - only after approval")
    patcher.apply_fix(proposal)

    banner("[5/6] SANDBOX RERUN - same input, patched config")
    after = sandbox.rerun(trace.task, llm)
    print(render_trace(after))
    print()
    print(sandbox.compare(trace, after))
    if after.status != "ok":
        print("[sandbox] fix did not verify; not locking a regression test.")
        return 1

    banner("[6/6] REGRESSION LOCK - plain-English suite, LLM-as-a-judge")
    case = testsuite.write_case(llm, after, proposal)
    testsuite.add_case(case)
    for assertion in case["assertions"]:
        print(f"  assert: {assertion}")
    _, failures = testsuite.run_suite(llm)

    banner("LOOP COMPLETE")
    print("bad trace -> root cause -> diff -> approve -> rerun -> regression locked")
    print("Try it: `python main.py break` re-introduces the bug, then")
    print("`python main.py test` catches it before any user does.")
    return 0 if failures == 0 else 1
