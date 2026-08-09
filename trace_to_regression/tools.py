"""The agent's tools.

The star of the demo is execute_code: it validates its configured execution
environment before running anything. The shipped configuration sets the
environment to 'cloud_runner', which is not a supported value, so every call
fails in production exactly like the misconfiguration this project is built
to diagnose and repair.

Command execution is simulated (deterministic, no network, no side effects)
so the demo runs anywhere. The failure mode, however, is real: a config value
rejected by a validator inside a tool, several steps before the final answer.
"""

from __future__ import annotations

from typing import Callable, Dict

SUPPORTED_ENVIRONMENTS = ("local", "docker")


class ToolError(RuntimeError):
    """Raised when a tool cannot run; recorded on the tool's span."""


def execute_code(command: str, config: dict) -> str:
    """Run a shell command in the configured execution environment (simulated)."""
    tool_cfg = config.get("tools", {}).get("execute_code", {})
    environment = tool_cfg.get("environment")
    if environment not in SUPPORTED_ENVIRONMENTS:
        raise ToolError(
            f"environment type '{environment}' is not a supported value for the "
            f"execute_code tool; supported environments: "
            f"{', '.join(SUPPORTED_ENVIRONMENTS)}. "
            "Check tools.execute_code.environment in the agent config."
        )
    return _simulate_shell(command, environment)


def _simulate_shell(command: str, environment: str) -> str:
    """Deterministic stand-in for a sandboxed shell."""
    normalized = " ".join(command.split()).lower()
    if normalized.startswith("pip install"):
        package = normalized.split()[-1]
        return (
            f"$ {command}\n"
            f"Collecting {package}\n"
            f"Successfully installed {package}-2.7.3 (simulated, env={environment})"
        )
    if normalized.startswith("pip-audit"):
        return (
            f"$ {command}\n"
            f"Found 0 known vulnerabilities in 42 audited packages "
            f"(simulated scan, env={environment})"
        )
    if normalized.startswith("echo "):
        return command.split(" ", 1)[1]
    return f"$ {command}\n(simulated, exit code 0, env={environment})"


TOOLS: Dict[str, Callable[..., str]] = {
    "execute_code": execute_code,
}
