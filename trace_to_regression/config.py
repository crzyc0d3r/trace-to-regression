"""Agent configuration handling.

Two copies exist:

* configs/agent_config.default.json - pristine, version-controlled, and it
  ships with the production bug (environment: cloud_runner) so the demo has
  something realistic to diagnose.
* runs/agent_config.json - the working copy the agent actually reads and the
  only file the repair loop is allowed to patch. It is generated, git-ignored,
  and safe to reset at any time.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS_DIR = REPO_ROOT / "configs"
DEFAULT_CONFIG_PATH = CONFIGS_DIR / "agent_config.default.json"

RUNS_DIR = REPO_ROOT / "runs"
WORKING_CONFIG_PATH = RUNS_DIR / "agent_config.json"
TRACES_DIR = RUNS_DIR / "traces"
SUITE_PATH = RUNS_DIR / "regression_suite.json"

BUGGY_ENVIRONMENT = "cloud_runner"  # the unsupported value shipped to production


def ensure_dirs() -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    TRACES_DIR.mkdir(parents=True, exist_ok=True)


def ensure_working_config(reset: bool = False) -> Path:
    """Create (or reset) the patchable working copy of the agent config."""
    ensure_dirs()
    if reset or not WORKING_CONFIG_PATH.exists():
        shutil.copyfile(DEFAULT_CONFIG_PATH, WORKING_CONFIG_PATH)
    return WORKING_CONFIG_PATH


def load_config() -> dict:
    ensure_working_config()
    return json.loads(WORKING_CONFIG_PATH.read_text(encoding="utf-8"))


def read_config_text() -> str:
    ensure_working_config()
    return WORKING_CONFIG_PATH.read_text(encoding="utf-8")


def write_config_text(text: str) -> None:
    ensure_dirs()
    WORKING_CONFIG_PATH.write_text(text, encoding="utf-8")


def working_config_relpath() -> str:
    return WORKING_CONFIG_PATH.relative_to(REPO_ROOT).as_posix()


def seed_bug() -> str:
    """Re-introduce the unsupported environment value (for `main.py break`)."""
    cfg = load_config()
    previous = cfg["tools"]["execute_code"]["environment"]
    cfg["tools"]["execute_code"]["environment"] = BUGGY_ENVIRONMENT
    write_config_text(json.dumps(cfg, indent=2) + "\n")
    return previous
