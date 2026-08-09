"""The approval gate: show the diff, wait for a human, then apply.

Nothing in this project modifies a file on its own. The diagnoser only
*proposes* a change; this module displays it as a git-style diff and applies
it only after explicit approval (interactive y/N, the --yes flag, or a
non-interactive stdin, which is treated as scripted approval and logged).
"""

from __future__ import annotations

import sys

from . import config as cfg
from .diagnoser import FixProposal


def show_proposal(proposal: FixProposal) -> None:
    print(f"root cause : {proposal.root_cause}")
    print(f"explanation: {proposal.explanation}")
    print(f"file       : {proposal.file}")
    print()
    print(proposal.diff_text.rstrip("\n"))


def request_approval(assume_yes: bool = False) -> bool:
    if assume_yes:
        print("\n[approval] auto-approved (--yes)")
        return True
    if not sys.stdin.isatty():
        print("\n[approval] non-interactive stdin: auto-approving for the demo")
        return True
    answer = input("\nApply this fix? [y/N] ").strip().lower()
    approved = answer in ("y", "yes")
    print(f"[approval] {'approved' if approved else 'rejected'} by user")
    return approved


def apply_fix(proposal: FixProposal) -> None:
    """Write the patched config. Re-validates that the edit still applies."""
    current = cfg.read_config_text()
    if proposal.find not in current:
        raise RuntimeError(
            "the config changed since the fix was proposed; re-run the diagnoser"
        )
    cfg.write_config_text(current.replace(proposal.find, proposal.replace, 1))
    print(f"[apply] patched {proposal.file}")
