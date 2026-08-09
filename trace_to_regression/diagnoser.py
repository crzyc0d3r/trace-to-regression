"""The diagnoser: from a bad trace to a proposed fix.

Given a failed trace it
  1. finds the deepest failing span (where the error actually happened),
  2. collects evidence: the span tree, the error, the agent config, and the
     source lines that produced the error message,
  3. asks the model for a root cause and a minimal find/replace edit,
  4. turns that edit into a git-style unified diff against the working config.

Safety property: this reference implementation only ever proposes edits to
the generated working config (runs/agent_config.json), never to source files,
and nothing is applied without explicit approval (see patcher.py).
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from . import config as cfg
from .llm import extract_json
from .tracing import Span, Trace, render_trace

ANALYST_SYSTEM = (
    "ROLE: root-cause-analyst\n"
    "You are a debugging agent. You receive the span tree of a failed agent "
    "run, the agent's config file, and relevant source lines. Identify the "
    "root cause and propose a minimal fix to the CONFIG FILE only.\n"
    "Reply with strict JSON:\n"
    '{"root_cause": str, "file": str, "find": str, "replace": str, '
    '"explanation": str}\n'
    '"find" must be an exact substring of the config file content.'
)


class DiagnosisError(RuntimeError):
    """Raised when no mechanical, verifiable fix can be derived."""


@dataclass
class FixProposal:
    trace_id: str
    root_cause: str
    explanation: str
    file: str            # repo-relative path of the file to patch
    find: str
    replace: str
    old_text: str
    new_text: str
    diff_text: str

    def to_dict(self) -> dict:
        return {
            "trace_id": self.trace_id,
            "root_cause": self.root_cause,
            "explanation": self.explanation,
            "file": self.file,
            "find": self.find,
            "replace": self.replace,
        }


# -- evidence collection ----------------------------------------------------


def _source_hits(error_text: str, failing_span: Span) -> List[str]:
    """A tiny 'read the relevant source files' step.

    Greps the package source for fragments of the error message and for the
    failing tool's definition, so the analyst sees where the error came from.
    """
    package_dir = Path(__file__).resolve().parent
    needles = [
        n for n in ("not a supported value", "supported environments", "SUPPORTED_ENVIRONMENTS")
        if n.lower() in error_text.lower() or n == "SUPPORTED_ENVIRONMENTS"
    ]
    tool_name = failing_span.name.split(".", 1)[-1]
    needles.append(f"def {tool_name}")

    hits: List[str] = []
    for py in sorted(package_dir.glob("*.py")):
        for lineno, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            if any(n in line for n in needles):
                rel = py.relative_to(cfg.REPO_ROOT).as_posix()
                hits.append(f"{rel}:{lineno}: {line.strip()[:120]}")
    return hits[:8]


def collect_evidence(trace: Trace) -> str:
    failing = trace.deepest_failure()
    if failing is None:
        raise DiagnosisError("trace has no failing span; nothing to diagnose")

    config_rel = cfg.working_config_relpath()
    config_text = cfg.read_config_text()
    error_text = failing.error or "unknown error"

    parts = [
        f"TASK:\n{trace.task}",
        "FAILING SPAN:\n"
        f"name: {failing.name}\n"
        f"kind: {failing.kind}\n"
        f"error: {error_text}\n"
        f"attributes: {failing.attributes}",
        f"SPAN TREE:\n{render_trace(trace)}",
        f"CONFIG FILE ({config_rel}):\n{config_text}",
        "SOURCE HITS:\n" + ("\n".join(_source_hits(error_text, failing)) or "(none)"),
    ]
    return "\n\n".join(parts)


# -- fix proposal -----------------------------------------------------------


def _unified_diff(old: str, new: str, rel_path: str) -> str:
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
    )
    return "".join(diff)


def propose_fix(llm, trace: Trace) -> FixProposal:
    evidence = collect_evidence(trace)
    raw = llm.complete(
        ANALYST_SYSTEM,
        evidence
        + "\n\nPropose the minimal config change that fixes the failure. "
        "Reply with the JSON object only.",
    )
    data = extract_json(raw)

    root_cause = str(data.get("root_cause") or "unknown")
    find = data.get("find")
    replace = data.get("replace")
    if not find or replace is None:
        raise DiagnosisError(f"no mechanical fix derived. Root cause: {root_cause}")

    # Only the working config is patchable in this reference implementation.
    rel_path = cfg.working_config_relpath()
    old_text = cfg.read_config_text()
    if find not in old_text:
        raise DiagnosisError(
            f"proposed edit does not match the config file (find={find!r}). "
            f"Root cause: {root_cause}"
        )
    new_text = old_text.replace(find, str(replace), 1)

    return FixProposal(
        trace_id=trace.trace_id,
        root_cause=root_cause,
        explanation=str(data.get("explanation") or ""),
        file=rel_path,
        find=str(find),
        replace=str(replace),
        old_text=old_text,
        new_text=new_text,
        diff_text=_unified_diff(old_text, new_text, rel_path),
    )
