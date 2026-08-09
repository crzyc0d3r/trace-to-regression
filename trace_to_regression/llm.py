"""Model access with two interchangeable backends.

* OpenAILLM  - any OpenAI-compatible chat-completions endpoint, called with
  urllib from the standard library. Enabled by setting OPENAI_API_KEY.
* MockLLM    - deterministic, fully offline. It routes on the ROLE: header of
  the system prompt and produces the same JSON shapes a real model is asked
  for, so every other module works identically in both modes.

Roles used across the project:
    planner            -> {"steps": [{"tool": ..., "args": {...}}, ...]}
    responder          -> plain-text final answer
    root-cause-analyst -> {"root_cause", "file", "find", "replace", "explanation"}
    test-writer        -> {"name", "assertions": [...]}
    judge              -> {"verdict": "PASS"|"FAIL", "reason": ...}
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List


class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> Any:
    """Parse JSON from a model reply, tolerating code fences and prose."""
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    m = re.search(r"[\[{].*[\]}]", t, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    raise LLMError(f"model did not return valid JSON: {t[:200]!r}")


def _role_of(system: str) -> str:
    first = system.strip().splitlines()[0] if system.strip() else ""
    if first.upper().startswith("ROLE:"):
        return first.split(":", 1)[1].strip().lower()
    return "unknown"


# ---------------------------------------------------------------------------
# Real backend (OpenAI-compatible HTTP API, standard library only)
# ---------------------------------------------------------------------------


class OpenAILLM:
    name = "openai"

    def __init__(self) -> None:
        self.api_key = os.environ["OPENAI_API_KEY"]
        self.base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    def complete(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise LLMError(f"LLM API call failed: {exc}") from exc
        try:
            return body["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"unexpected LLM API response: {body}") from exc


# ---------------------------------------------------------------------------
# Offline backend (deterministic mock)
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "the", "this", "that", "with", "from", "into", "when", "without",
    "any", "and", "are", "for", "not", "does", "then", "than", "its",
}


def _key_terms(text: str, cap: int = 10) -> List[str]:
    words = re.findall(r"[a-zA-Z0-9_\-]+", text.lower())
    terms: List[str] = []
    for w in words:
        if len(w) >= 4 and w not in _STOPWORDS and w not in terms:
            terms.append(w)
    return terms[:cap]


def _after(marker: str, text: str) -> str:
    idx = text.find(marker)
    return text[idx + len(marker):] if idx >= 0 else ""


class MockLLM:
    """Offline stand-in that behaves sensibly for every role."""

    name = "mock"

    def complete(self, system: str, user: str) -> str:
        role = _role_of(system)
        if role == "planner":
            return self._plan(user)
        if role == "responder":
            return self._respond(user)
        if role == "root-cause-analyst":
            return self._diagnose(user)
        if role == "test-writer":
            return self._write_tests(user)
        if role == "judge":
            return self._judge(user)
        return "OK"

    # -- planner ----------------------------------------------------------

    def _plan(self, user: str) -> str:
        task = _after("Task:", user).splitlines()[0].strip() if "Task:" in user else user.strip()
        low = task.lower()
        if "pip-audit" in low or ("pip" in low and "audit" in low):
            steps = [
                {"tool": "execute_code", "args": {"command": "pip install pip-audit"}},
                {"tool": "execute_code", "args": {"command": "pip-audit --strict"}},
            ]
        else:
            command = task if low.startswith("echo ") else f"echo {task}"
            steps = [{"tool": "execute_code", "args": {"command": command}}]
        return json.dumps({"steps": steps})

    # -- responder --------------------------------------------------------

    def _respond(self, user: str) -> str:
        obs = _after("Observations:\n", user)
        lines = [
            ln.strip()
            for ln in obs.splitlines()
            if ln.strip() and ln.strip() != "---" and not ln.strip().startswith("$")
            and not ln.lower().startswith("write the final answer")
        ]
        key = lines[-1] if lines else "no tool output"
        return f"Completed the task. Result: {key}"

    # -- root-cause analyst ----------------------------------------------

    def _diagnose(self, user: str) -> str:
        err = re.search(r"environment type '([^']+)' is not a supported value", user)
        supported = re.search(r"supported environments: ([a-z0-9_, ]+)", user)
        file_m = re.search(r"CONFIG FILE \(([^)]+)\)", user)
        if err and supported and file_m:
            bad = err.group(1)
            first_ok = supported.group(1).split(",")[0].strip().rstrip(".")
            return json.dumps(
                {
                    "root_cause": (
                        f"The execute_code tool is configured with environment type "
                        f"'{bad}', which is not a supported value. The tool validates "
                        f"its environment before running any command, so every "
                        f"execute_code call fails before doing any work."
                    ),
                    "file": file_m.group(1),
                    "find": f'"environment": "{bad}"',
                    "replace": f'"environment": "{first_ok}"',
                    "explanation": (
                        f"Switching tools.execute_code.environment to '{first_ok}' "
                        f"satisfies the validator, so the command can actually run."
                    ),
                }
            )
        return json.dumps(
            {
                "root_cause": "Unable to derive a mechanical fix from this trace.",
                "file": None,
                "find": None,
                "replace": None,
                "explanation": "The failing span did not match a known failure signature.",
            }
        )

    # -- test writer ------------------------------------------------------

    def _write_tests(self, user: str) -> str:
        task = _after("Task:", user).splitlines()[0].strip() if "Task:" in user else "the task"
        low = task.lower()
        assertions = [
            "The run completes without any tool or model errors.",
            "The execute_code tool runs in a supported environment.",
        ]
        if "pip-audit" in low or ("pip" in low and "audit" in low):
            name = "pip-audit vulnerability scan completes"
            assertions.append(
                "The final answer reports the result of the pip-audit vulnerability scan."
            )
        else:
            name = f"regression: {task[:48]}"
            assertions.append("The final answer reports a successful result for the task.")
        return json.dumps({"name": name, "assertions": assertions})

    # -- judge ------------------------------------------------------------

    def _judge(self, user: str) -> str:
        assertion = _after("Assertion:\n", user).split("\n\n", 1)[0].strip()
        summary = _after("Trace summary:\n", user)
        low_summary = summary.lower()
        if "overall_status: ok" not in low_summary:
            return json.dumps(
                {"verdict": "FAIL", "reason": "the trace ended with status=error"}
            )
        terms = _key_terms(assertion)
        matched = [t for t in terms if t[:6] in low_summary]
        if not terms or 2 * len(matched) >= len(terms):
            evidence = ", ".join(matched[:4]) or "a healthy trace"
            return json.dumps(
                {"verdict": "PASS", "reason": f"trace is healthy; evidence: {evidence}"}
            )
        missing = ", ".join(t for t in terms if t not in matched)
        return json.dumps(
            {"verdict": "FAIL", "reason": f"missing evidence for: {missing}"}
        )


def get_llm():
    """Real model if OPENAI_API_KEY is set, deterministic mock otherwise."""
    if os.environ.get("OPENAI_API_KEY"):
        return OpenAILLM()
    return MockLLM()
