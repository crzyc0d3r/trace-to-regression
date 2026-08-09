"""trace-to-regression: turn agent production failures into locked-in regression tests.

The package implements one loop, end to end:

    bad trace -> root cause -> diff -> approve -> rerun -> regression locked

Modules:
    tracing      - span-tree instrumentation for agent runs
    tools        - the agent's tools (including the misconfigurable execute_code)
    llm          - model client: real OpenAI-compatible API or deterministic mock
    config       - agent configuration (pristine default + patchable working copy)
    agent        - a minimal plan -> act -> respond agent, fully traced
    trace_store  - persistence for traces (JSON files under runs/traces/)
    diagnoser    - walks the span tree, reads config + source, proposes a diff
    patcher      - shows the diff and enforces the human approval gate
    sandbox      - reruns the exact failing input against the patched config
    testsuite    - plain-English regression suite judged by an LLM-as-a-judge
    pipeline     - glues the stages into the repair-and-lock workflow
"""

__version__ = "1.0.0"
