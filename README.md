# trace-to-regression

Turn agent **production failures** into **locked-in regression tests** — a runnable
reference implementation of the debugging loop:

```
bad trace -> root cause -> diff -> approve -> rerun -> regression locked
```

## Why

Most agents that "self-improve" only learn from success: a good solution gets saved
as a reusable skill, and offline optimizers such as
[GEPA](https://arxiv.org/abs/2507.19457) (Genetic-Pareto prompt evolution, used by
[hermes-agent-self-evolution](https://github.com/NousResearch/hermes-agent-self-evolution)
to improve the [Hermes agent](https://github.com/NousResearch/hermes-agent)) evolve
prompts and skills from collected traces. What that leaves uncovered is the other half
of the learning loop: **failures that only appear in production** — real inputs, real
tool interactions, misconfigured environments. In practice someone opens the trace,
patches the code, redeploys, and the learning stops in Git. A month later the same
class of bug costs the same debugging session.

Observability platforms such as [Opik](https://github.com/comet-ml/opik) close that gap
by treating the trace as the *beginning* of a learning loop rather than the end of one:
the trace is diagnosed by a coding agent, the fix is proposed as a diff and applied only
after human approval, the original failing input is replayed in a sandbox, and the
verified behavior is locked as a plain-English regression test judged by an LLM.

This repository implements that whole loop as a small, dependency-free Python project
you can read top to bottom. It ships with a realistic seeded bug: the agent's
`execute_code` tool is configured with environment type `cloud_runner`, which is not a
supported value — so the very first production run fails several steps before the final
answer, exactly the kind of failure the loop exists to catch.

## The four layers

| Layer | What it does | Where |
|---|---|---|
| 1. Tracing | Every LLM call and tool invocation becomes a span in a trace tree | `tracing.py`, `trace_store.py` |
| 2. Diagnosis | A debugging agent walks the span tree, reads the config and source, and proposes a git-style diff. Nothing is ever applied without approval | `diagnoser.py`, `patcher.py` |
| 3. Test suites | Expected behavior is written in plain English and judged pass/fail by an LLM-as-a-judge — no labeled dataset to maintain | `testsuite.py` |
| 4. Agent sandbox | The complete agent workflow is re-executed end to end against the exact input that failed, verifying the fix before it is trusted | `sandbox.py` |

## Code map

| File | Responsibility |
|---|---|
| `main.py` | CLI entry point: `demo`, `run`, `diagnose`, `test`, `break`, `reset` |
| `trace_to_regression/__init__.py` | Package overview and version |
| `trace_to_regression/tracing.py` | Span/Trace model, `Tracer` context manager, ASCII trace rendering |
| `trace_to_regression/tools.py` | Agent tools; `execute_code` validates its configured environment (the seeded bug lives in its config) |
| `trace_to_regression/llm.py` | Model access: OpenAI-compatible HTTP backend (stdlib `urllib`) or the deterministic offline `MockLLM`; JSON extraction helpers |
| `trace_to_regression/config.py` | Pristine default config vs. the patchable working copy under `runs/`; paths; `seed_bug()` |
| `trace_to_regression/agent.py` | Minimal plan → act → respond agent; every step traced; failures return a failed trace instead of crashing |
| `trace_to_regression/trace_store.py` | Persist/load traces as JSON under `runs/traces/` |
| `trace_to_regression/diagnoser.py` | Finds the deepest failing span, collects evidence (span tree, config, source grep), asks the model for a root cause, builds a unified diff |
| `trace_to_regression/patcher.py` | Shows the diff and enforces the human approval gate before applying |
| `trace_to_regression/sandbox.py` | Replays the original failing input against the patched config; before/after comparison |
| `trace_to_regression/testsuite.py` | Plain-English regression cases, LLM-as-a-judge evaluation, suite runner |
| `trace_to_regression/pipeline.py` | Glues stages 2–6 into the repair-and-lock workflow |
| `configs/agent_config.default.json` | Version-controlled default config, shipping the `cloud_runner` misconfiguration |
| `requirements.txt` | Standard library only |

## Architecture

```mermaid
flowchart LR
    subgraph PROD["production run"]
        A["agent.py<br/>plan - act - respond"] -->|spans| B["tracing.py<br/>span tree"]
        B --> C["trace_store.py<br/>runs/traces/*.json"]
        T["tools.py<br/>execute_code"] --> A
        K["config.py<br/>runs/agent_config.json"] --> T
    end
    C -->|bad trace| D["diagnoser.py<br/>root cause + unified diff"]
    D --> E{"patcher.py<br/>human approval"}
    E -->|rejected| X["stop - nothing modified"]
    E -->|approved| F["apply fix to working config"]
    F --> G["sandbox.py<br/>rerun the exact failing input"]
    G -->|verified| H["testsuite.py<br/>lock plain-English regression test"]
    H -->|guards every future run| A
    L["llm.py<br/>mock or OPENAI_API_KEY"] -.-> A
    L -.-> D
    L -.-> H
```

## Run it

Requires Python 3.9+. No packages, no keys, no network.

```bash
python main.py demo --yes     # the whole loop, auto-approving the diff
```

What you will see, in order:

1. **Production run** — the agent tries to *"Install the pip-audit tool and run a
   security vulnerability scan"* and fails: `environment type 'cloud_runner' is not a
   supported value`. The trace tree shows exactly which span broke.
2. **Diagnosis** — the analyst walks the span tree, reads the config and the source
   lines that raised the error, and names the root cause.
3. **Proposed fix** — a git-style diff (`"cloud_runner"` → `"local"`), waiting for
   approval. Drop `--yes` to approve or reject interactively.
4. **Apply** — the working config is patched (only ever the generated copy under
   `runs/`, never your source files).
5. **Sandbox rerun** — the same input replays end to end and now succeeds; before/after
   traces are compared.
6. **Regression lock** — the verified behavior becomes a plain-English test case and
   the suite runs green.

Then close the circle:

```bash
python main.py break          # quietly re-introduce the bad config value
python main.py test           # the locked suite catches it (exit code 1)
python main.py diagnose --yes # repair from the newest failed trace, re-verify, re-lock
```

Other commands:

```bash
python main.py run "echo hello from the sandbox"   # run any task with the current config
python main.py reset --wipe                        # pristine config, empty traces + suite
```

Generated artifacts (working config, traces, the regression suite) live under `runs/`
and are git-ignored.

## Live-model mode (optional)

The demo is fully deterministic offline. To let a real model do the planning,
diagnosis, test writing, and judging, set:

```bash
export OPENAI_API_KEY=sk-...          # placeholder - never commit real keys
export OPENAI_MODEL=gpt-4o-mini       # optional, default shown
export OPENAI_BASE_URL=https://api.openai.com/v1   # optional, any compatible endpoint
```

The HTTP calls use the standard library, so there is still nothing to install. Both
backends speak the same JSON contracts (see `llm.py`), so the pipeline is identical in
both modes.

## Design notes and honest limits

- **Success-side learning is out of scope here.** Skill libraries, skill curation, and
  offline prompt evolution (see
  [hermes-agent-self-evolution](https://github.com/NousResearch/hermes-agent-self-evolution))
  learn from what worked. This project is the complementary half: learning from what
  failed after deployment.
- **Shell execution is simulated** (deterministic strings, no side effects) so the demo
  runs anywhere; the failure mode — a validator rejecting a config value inside a tool,
  steps before the final answer — is the realistic part.
- **Only the generated working config is patchable.** A production-grade diagnoser
  (like Opik's, which can inspect a whole project once connected) proposes diffs
  against real source; constraining the blast radius keeps this reference
  implementation safe to run blindly.
- **The approval gate is load-bearing.** Self-diagnosis has self-bias: an agent that
  rates its own fixes can lock in weak ones. Every diff waits for a human, and an
  unverified fix is never turned into a regression test.
- **The judge is only as good as its evidence.** The mock judge uses transparent
  heuristics over the trace summary; a real LLM judge inherits the usual
  LLM-as-a-judge caveats.

## Upstream projects

- [Opik](https://github.com/comet-ml/opik) — open-source observability and optimization
  platform for AI agents (tracing, test suites, agent sandbox, optimizer, 50+
  framework integrations) whose production debugging loop this project distills.
- [Hermes agent](https://github.com/NousResearch/hermes-agent) — open-source agent that
  saves successful strategies as reusable `SKILL.md` files.
- [hermes-agent-self-evolution](https://github.com/NousResearch/hermes-agent-self-evolution)
  — evolutionary self-improvement for Hermes via DSPy + GEPA.
- [GEPA paper](https://arxiv.org/abs/2507.19457) — reflective prompt evolution without
  GPU fine-tuning.
