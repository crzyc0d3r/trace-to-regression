"""Plain-English regression suite, judged by an LLM-as-a-judge.

Instead of labeled datasets and numerical metrics, every test case is the
original task plus a few expected behaviors written in plain English. Running
the suite replays each task live against the current configuration and asks
a judge to give each assertion a straightforward PASS or FAIL.

A repaired production failure gets "locked" here, so re-introducing the same
bug is caught by `python main.py test` instead of by the next user.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from . import config as cfg
from .agent import run_agent
from .diagnoser import FixProposal
from .llm import extract_json
from .trace_store import save_trace
from .tracing import Trace

TESTWRITER_SYSTEM = (
    "ROLE: test-writer\n"
    "You turn a repaired agent failure into a regression test. Reply with "
    'strict JSON: {"name": str, "assertions": [str, ...]} where each assertion '
    "is one plain-English sentence describing expected behavior of the run."
)

JUDGE_SYSTEM = (
    "ROLE: judge\n"
    "You evaluate whether an agent trace satisfies one plain-English "
    'assertion. Reply with strict JSON: {"verdict": "PASS" or "FAIL", '
    '"reason": str}. Judge only from the trace summary given.'
)


def summarize_trace(trace: Trace) -> str:
    """Compact, judge-friendly view of a run."""
    lines = [f"task: {trace.task}", f"overall_status: {trace.status}"]
    for s in trace.spans:
        attrs = {k: v for k, v in s.attributes.items() if k != "output"}
        lines.append(f"span {s.name} [{s.status}] {attrs}")
        if s.error:
            lines.append(f"  error: {s.error}")
        if s.attributes.get("output"):
            lines.append(f"  output: {str(s.attributes['output'])[:160]}")
    lines.append(f"final_answer: {trace.final_answer}")
    return "\n".join(lines)


# -- suite persistence ------------------------------------------------------


def load_suite() -> List[Dict]:
    if cfg.SUITE_PATH.exists():
        return json.loads(cfg.SUITE_PATH.read_text(encoding="utf-8"))
    return []


def save_suite(cases: List[Dict]) -> None:
    cfg.ensure_dirs()
    cfg.SUITE_PATH.write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")


def write_case(llm, verified_trace: Trace, proposal: FixProposal) -> Dict:
    """Ask the model to phrase the regression test for a repaired failure."""
    raw = llm.complete(
        TESTWRITER_SYSTEM,
        f"Task: {verified_trace.task}\n"
        f"Root cause that was fixed: {proposal.root_cause}\n"
        f"Verified trace summary:\n{summarize_trace(verified_trace)}\n"
        "Write the regression test JSON.",
    )
    data = extract_json(raw)
    return {
        "id": uuid.uuid4().hex[:8],
        "name": str(data.get("name") or f"regression for {verified_trace.task[:40]}"),
        "task": verified_trace.task,
        "assertions": [str(a) for a in data.get("assertions", [])],
        "locked_from_trace": verified_trace.trace_id,
        "fixed_root_cause": proposal.root_cause,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def add_case(case: Dict) -> bool:
    """Add a case unless an identical task+assertions case is already locked."""
    cases = load_suite()
    for existing in cases:
        if existing["task"] == case["task"] and existing["assertions"] == case["assertions"]:
            print(f"[suite] case already locked: {existing['name']} ({existing['id']})")
            return False
    cases.append(case)
    save_suite(cases)
    print(f"[suite] locked regression test: {case['name']} ({case['id']})")
    return True


# -- suite execution --------------------------------------------------------


def judge_assertion(llm, assertion: str, summary: str) -> Tuple[bool, str]:
    raw = llm.complete(
        JUDGE_SYSTEM,
        f"Assertion:\n{assertion}\n\nTrace summary:\n{summary}\n\n"
        "Does the trace satisfy the assertion?",
    )
    data = extract_json(raw)
    verdict = str(data.get("verdict", "FAIL")).upper()
    return verdict == "PASS", str(data.get("reason", ""))


def run_suite(llm) -> Tuple[int, int]:
    """Replay every locked case against the current config. Returns (pass, fail)."""
    cases = load_suite()
    if not cases:
        print("[suite] no regression tests locked yet")
        return (0, 0)

    passed = failed = 0
    for case in cases:
        print(f"\ncase: {case['name']}  (locked from trace {case['locked_from_trace']})")
        trace = run_agent(case["task"], cfg.load_config(), llm)
        save_trace(trace)
        summary = summarize_trace(trace)
        case_ok = True
        for assertion in case["assertions"]:
            ok, reason = judge_assertion(llm, assertion, summary)
            case_ok = case_ok and ok
            print(f"  [{'PASS' if ok else 'FAIL'}] {assertion}")
            if reason:
                print(f"         judge: {reason}")
        if case_ok:
            passed += 1
        else:
            failed += 1
        print(f"  => case {'PASSED' if case_ok else 'FAILED'} (fresh trace {trace.trace_id})")

    print(f"\n[suite] {passed} passed, {failed} failed out of {passed + failed} case(s)")
    return (passed, failed)
