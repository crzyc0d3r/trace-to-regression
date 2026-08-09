"""Span-tree tracing for agent runs.

Every LLM call and tool invocation is recorded as a Span. Spans form a tree
(via parent ids) inside a Trace. A failed span marks the whole trace as failed,
which is what makes a "bad trace" the entry point of the repair loop.
"""

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional


def _now_ms() -> float:
    return time.time() * 1000.0


def new_trace_id() -> str:
    """Sortable trace id: epoch-millis prefix + short random suffix."""
    return f"{int(_now_ms()):013d}-{uuid.uuid4().hex[:8]}"


@dataclass
class Span:
    span_id: str
    parent_id: Optional[str]
    name: str
    kind: str  # "agent" | "llm" | "tool"
    started_ms: float
    ended_ms: Optional[float] = None
    status: str = "ok"  # "ok" | "error"
    error: Optional[str] = None
    attributes: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration_ms(self) -> float:
        if self.ended_ms is None:
            return 0.0
        return self.ended_ms - self.started_ms

    def to_dict(self) -> Dict[str, Any]:
        return {
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "name": self.name,
            "kind": self.kind,
            "started_ms": self.started_ms,
            "ended_ms": self.ended_ms,
            "status": self.status,
            "error": self.error,
            "attributes": self.attributes,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Span":
        return cls(
            span_id=d["span_id"],
            parent_id=d.get("parent_id"),
            name=d["name"],
            kind=d.get("kind", "agent"),
            started_ms=d.get("started_ms", 0.0),
            ended_ms=d.get("ended_ms"),
            status=d.get("status", "ok"),
            error=d.get("error"),
            attributes=d.get("attributes", {}),
        )


@dataclass
class Trace:
    trace_id: str
    task: str
    created_at: str
    status: str  # "ok" | "error"
    final_answer: Optional[str]
    spans: List[Span]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "task": self.task,
            "created_at": self.created_at,
            "status": self.status,
            "final_answer": self.final_answer,
            "spans": [s.to_dict() for s in self.spans],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Trace":
        return cls(
            trace_id=d["trace_id"],
            task=d["task"],
            created_at=d.get("created_at", ""),
            status=d.get("status", "ok"),
            final_answer=d.get("final_answer"),
            spans=[Span.from_dict(s) for s in d.get("spans", [])],
        )

    # -- tree helpers ------------------------------------------------------

    def children_of(self, span_id: Optional[str]) -> List[Span]:
        return [s for s in self.spans if s.parent_id == span_id]

    def depth_of(self, span: Span) -> int:
        by_id = {s.span_id: s for s in self.spans}
        depth = 0
        current = span
        while current.parent_id is not None and current.parent_id in by_id:
            current = by_id[current.parent_id]
            depth += 1
        return depth

    def failing_spans(self) -> List[Span]:
        return [s for s in self.spans if s.status == "error"]

    def deepest_failure(self) -> Optional[Span]:
        """The most specific failing span: greatest depth, latest start.

        An error usually propagates upward, marking every ancestor as failed.
        The deepest failing span is where the failure actually happened.
        """
        failures = self.failing_spans()
        if not failures:
            return None
        return sorted(failures, key=lambda s: (self.depth_of(s), s.started_ms))[-1]


class Tracer:
    """Builds a span tree while the agent runs.

    Usage:
        tracer = Tracer(task)
        with tracer.span("agent.run", "agent"):
            with tracer.span("tool.execute_code", "tool", command="..."):
                ...
        trace = tracer.finish(final_answer="...")
    """

    def __init__(self, task: str):
        self.trace_id = new_trace_id()
        self.task = task
        self.spans: List[Span] = []
        self._stack: List[Span] = []

    @contextmanager
    def span(self, name: str, kind: str, **attributes: Any) -> Iterator[Span]:
        parent_id = self._stack[-1].span_id if self._stack else None
        s = Span(
            span_id=uuid.uuid4().hex[:8],
            parent_id=parent_id,
            name=name,
            kind=kind,
            started_ms=_now_ms(),
            attributes={k: v for k, v in attributes.items() if v is not None},
        )
        self.spans.append(s)
        self._stack.append(s)
        try:
            yield s
        except Exception as exc:  # mark the span, then let the agent decide
            s.status = "error"
            s.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            s.ended_ms = _now_ms()
            self._stack.pop()

    def finish(self, final_answer: Optional[str] = None) -> Trace:
        status = "error" if any(s.status == "error" for s in self.spans) else "ok"
        return Trace(
            trace_id=self.trace_id,
            task=self.task,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            status=status,
            final_answer=final_answer,
            spans=list(self.spans),
        )


# -- rendering -------------------------------------------------------------

_SKIP_ATTRS = {"output"}  # long attributes rendered on their own line


def _fmt_attrs(span: Span) -> str:
    parts = []
    for k, v in span.attributes.items():
        if k in _SKIP_ATTRS:
            continue
        text = str(v)
        if len(text) > 60:
            text = text[:57] + "..."
        parts.append(f"{k}={text!r}" if isinstance(v, str) else f"{k}={text}")
    return "  ".join(parts)


def render_trace(trace: Trace) -> str:
    """ASCII tree of the whole run, in the spirit of an observability UI."""
    lines = [
        f"TRACE {trace.trace_id}  status={trace.status.upper()}",
        f"task: {trace.task}",
    ]

    def walk(parent_id: Optional[str], indent: str) -> None:
        children = trace.children_of(parent_id)
        for i, s in enumerate(children):
            last = i == len(children) - 1
            branch = "`-- " if last else "|-- "
            mark = "[OK ]" if s.status == "ok" else "[ERR]"
            attrs = _fmt_attrs(s)
            lines.append(
                f"{indent}{branch}{s.name} {mark} {s.duration_ms:.1f}ms"
                + (f"  {attrs}" if attrs else "")
            )
            child_indent = indent + ("    " if last else "|   ")
            if s.error:
                lines.append(f"{child_indent}!  {s.error}")
            out = s.attributes.get("output")
            if out:
                first_line = str(out).splitlines()[-1][:100]
                lines.append(f"{child_indent}=> {first_line}")
            walk(s.span_id, child_indent)

    walk(None, "")
    if trace.final_answer:
        lines.append(f"final_answer: {trace.final_answer}")
    return "\n".join(lines)
