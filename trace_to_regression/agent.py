"""A minimal plan -> act -> respond agent, fully traced.

The agent is deliberately small: one planning LLM call, a sequence of tool
calls, one responding LLM call. What matters for this project is that every
step lands in the span tree, because the repair loop starts from the trace,
not from the code.

A tool failure does not raise out of run_agent: the run ends early with a
failed trace, exactly like a production agent that logs an error and returns
an apology to the user.
"""

from __future__ import annotations

from .llm import extract_json
from .tools import TOOLS, ToolError
from .tracing import Trace, Tracer

PLANNER_SYSTEM = (
    "ROLE: planner\n"
    "You plan tool calls for a small software agent. Reply with strict JSON:\n"
    '{"steps": [{"tool": "<tool name>", "args": {"command": "<shell command>"}}]}\n'
    "Use at most 4 steps and only the tools listed by the user."
)

RESPONDER_SYSTEM = (
    "ROLE: responder\n"
    "You write the agent's final answer from the tool observations. Reply with "
    "1-3 plain sentences that state the concrete result. Begin with 'Completed' "
    "and include the key result line."
)


def run_agent(task: str, config: dict, llm) -> Trace:
    """Execute one task end to end and return the (possibly failed) trace."""
    agent_cfg = config.get("agent", {})
    max_turns = int(agent_cfg.get("max_turns", 90))
    model = agent_cfg.get("model", "unknown")

    tracer = Tracer(task)
    final_answer = None
    try:
        with tracer.span(
            "agent.run", "agent", agent=agent_cfg.get("name", "agent"), max_turns=max_turns
        ):
            # 1. plan
            with tracer.span("llm.plan", "llm", model=model, provider=llm.name) as sp:
                raw = llm.complete(
                    PLANNER_SYSTEM,
                    f"Task: {task}\n"
                    "Available tools: execute_code(command) - run a shell command.\n"
                    'Reply with JSON: {"steps": [...]}',
                )
                plan = extract_json(raw)
                steps = list(plan.get("steps", []))[:max_turns]
                sp.attributes["n_steps"] = len(steps)

            # 2. act
            observations = []
            for turn, step in enumerate(steps, start=1):
                tool_name = step.get("tool", "?")
                args = dict(step.get("args", {}))
                tool_cfg = config.get("tools", {}).get(tool_name, {})
                with tracer.span(
                    f"tool.{tool_name}",
                    "tool",
                    turn=turn,
                    environment=tool_cfg.get("environment"),
                    **{k: str(v)[:200] for k, v in args.items()},
                ) as sp:
                    fn = TOOLS.get(tool_name)
                    if fn is None:
                        raise ToolError(f"unknown tool '{tool_name}'")
                    output = fn(config=config, **args)
                    sp.attributes["output"] = output[:400]
                observations.append(output)

            # 3. respond
            with tracer.span("llm.respond", "llm", model=model, provider=llm.name):
                raw = llm.complete(
                    RESPONDER_SYSTEM,
                    f"Task: {task}\nObservations:\n"
                    + "\n---\n".join(observations)
                    + "\nWrite the final answer.",
                )
                final_answer = raw.strip()
    except ToolError as exc:
        final_answer = f"Task failed: {exc}"
    except Exception as exc:  # noqa: BLE001 - a trace must always come back
        final_answer = f"Task failed with unexpected error: {type(exc).__name__}: {exc}"

    return tracer.finish(final_answer=final_answer)
