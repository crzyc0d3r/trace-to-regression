#!/usr/bin/env python3
"""trace-to-regression command line.

Commands:
    demo      full loop on a seeded production failure (default command)
    run       run the agent on a task with the current config
    diagnose  repair-and-lock starting from the latest failed trace
    test      run the locked regression suite
    break     re-introduce the production bug (to watch `test` catch it)
    reset     restore the pristine (buggy) working config

Offline by default: without OPENAI_API_KEY every model call is served by a
deterministic mock, so the demo needs no keys and no network.
"""

from __future__ import annotations

import argparse
import sys

from trace_to_regression import config as cfg
from trace_to_regression import testsuite, trace_store
from trace_to_regression.agent import run_agent
from trace_to_regression.llm import get_llm
from trace_to_regression.pipeline import banner, repair_and_lock
from trace_to_regression.tracing import render_trace

DEFAULT_TASK = (
    "Install the pip-audit tool and run a security vulnerability scan "
    "on the current Python environment."
)


def _announce(llm) -> None:
    mode = "OFFLINE demo (deterministic mock LLM)" if llm.name == "mock" else (
        f"live model via OPENAI_API_KEY (model={llm.model})"
    )
    print(f"[mode] {mode}")


def cmd_demo(args: argparse.Namespace) -> int:
    print("trace-to-regression: turning a production failure into a locked test")
    cfg.ensure_working_config(reset=True)  # ships with the seeded misconfiguration
    llm = get_llm()
    _announce(llm)

    banner("[1/6] PRODUCTION RUN - the agent fails, the trace is captured")
    trace = run_agent(DEFAULT_TASK, cfg.load_config(), llm)
    path = trace_store.save_trace(trace)
    print(render_trace(trace))
    print(f"\n[trace] saved to {path}")

    if trace.status != "error":
        print("[demo] expected a failing run but the trace is healthy; nothing to repair.")
        return 0
    return repair_and_lock(trace, llm, assume_yes=args.yes)


def cmd_run(args: argparse.Namespace) -> int:
    task = " ".join(args.task) or DEFAULT_TASK
    llm = get_llm()
    _announce(llm)
    trace = run_agent(task, cfg.load_config(), llm)
    path = trace_store.save_trace(trace)
    print(render_trace(trace))
    print(f"\n[trace] saved to {path}")
    return 0 if trace.status == "ok" else 1


def cmd_diagnose(args: argparse.Namespace) -> int:
    llm = get_llm()
    _announce(llm)
    if args.trace:
        trace = trace_store.load_trace(args.trace)
    else:
        maybe = trace_store.latest_trace(status="error")
        if maybe is None:
            print("[diagnose] no failed trace found; run `python main.py run` first")
            return 1
        trace = maybe
    print(f"[diagnose] starting from trace {trace.trace_id} ({trace.status})")
    print(render_trace(trace))
    return repair_and_lock(trace, llm, assume_yes=args.yes)


def cmd_test(_args: argparse.Namespace) -> int:
    llm = get_llm()
    _announce(llm)
    _, failures = testsuite.run_suite(llm)
    return 0 if failures == 0 else 1


def cmd_break(_args: argparse.Namespace) -> int:
    previous = cfg.seed_bug()
    print(
        f"[break] tools.execute_code.environment: '{previous}' -> "
        f"'{cfg.BUGGY_ENVIRONMENT}' (unsupported)"
    )
    print("[break] run `python main.py test` to watch the locked suite catch it")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    cfg.ensure_working_config(reset=True)
    print(f"[reset] working config restored from {cfg.DEFAULT_CONFIG_PATH.name}")
    if args.wipe:
        kept = 0
        for path in cfg.TRACES_DIR.glob("*.json"):
            try:
                path.unlink()
            except OSError:
                kept += 1
        try:
            if cfg.SUITE_PATH.exists():
                cfg.SUITE_PATH.unlink()
        except OSError:
            # deletion restricted (e.g. sandboxed mount): truncate instead
            cfg.SUITE_PATH.write_text("[]\n", encoding="utf-8")
        cfg.ensure_dirs()
        print("[reset] traces and regression suite wiped")
        if kept:
            print(f"[reset] note: {kept} trace file(s) could not be deleted on this "
                  "filesystem; they are inert")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Turn agent production failures into locked-in regression tests.",
    )
    sub = parser.add_subparsers(dest="command")

    p_demo = sub.add_parser("demo", help="run the full loop on a seeded failure")
    p_demo.add_argument("--yes", action="store_true", help="auto-approve the proposed fix")
    p_demo.set_defaults(func=cmd_demo)

    p_run = sub.add_parser("run", help="run the agent once with the current config")
    p_run.add_argument("task", nargs="*", help="task text (default: the pip-audit task)")
    p_run.set_defaults(func=cmd_run)

    p_diag = sub.add_parser("diagnose", help="repair-and-lock from the latest failed trace")
    p_diag.add_argument("--trace", help="diagnose a specific trace id")
    p_diag.add_argument("--yes", action="store_true", help="auto-approve the proposed fix")
    p_diag.set_defaults(func=cmd_diagnose)

    p_test = sub.add_parser("test", help="run the locked regression suite")
    p_test.set_defaults(func=cmd_test)

    p_break = sub.add_parser("break", help="re-introduce the production bug")
    p_break.set_defaults(func=cmd_break)

    p_reset = sub.add_parser("reset", help="restore the pristine working config")
    p_reset.add_argument("--wipe", action="store_true", help="also delete traces and suite")
    p_reset.set_defaults(func=cmd_reset)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = parser.parse_args(["demo"] + (argv or sys.argv[1:]))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
