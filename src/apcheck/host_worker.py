"""Internal worker. Its stdout vocabulary is checked before use in a public report."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .host_plan import Plan, Request
from .isolation import Failure

PHASES = frozenset(
    "launch initialize register seed restore history switch return reload cleanup complete".split()
)
REASONS = frozenset(
    "unsupported-version missing-dependency timeout protocol-error tool-unavailable history-changed unsafe-state unexpected-exit cleanup-failed run-error verified".split()
)


def unique_fields(pairs):
    """Reject ambiguous JSON, including nested RPC payloads."""
    data = {}
    for key, value in pairs:
        if key in data:
            raise Failure("protocol-error")
        data[key] = value
    return data


def sequence(host: str, cycles: int) -> list[str]:
    if host == "codex":
        initial = ["initialize", "register", "seed"]
        repeat = ["launch", "register", "restore", "switch", "return", "cleanup"]
    else:
        initial = ["seed"]
        repeat = ["launch", "initialize", "restore", "history", "switch", "return", "reload", "cleanup"]
    return initial + repeat * cycles + ["complete"]


def mark(phase, **data):
    print(json.dumps({"phase": phase, **data}, separators=(",", ":")), flush=True)


def main():
    try:
        # Only the parent constructs this message. The CLI accepts no custom commands.
        data = json.loads(sys.stdin.buffer.readline(65537), object_pairs_hook=unique_fields)
        data["request"] = Request(**data["request"])
        plan = Plan(**data)
        if plan.request.host == "dsh":
            from .dsh_web import run as drive
        elif plan.request.host == "codex":
            from .codex_stdio import run as drive
        else:
            raise Failure("unsafe-state")
        drive(plan, Path.cwd(), mark)
    except Failure as exc:
        reason = str(exc)
    except ImportError:
        reason = "missing-dependency"
    except (TimeoutError, subprocess.TimeoutExpired):
        reason = "timeout"
    except (KeyError, ValueError, TypeError, IndexError):
        reason = "protocol-error"
    except Exception:
        reason = "run-error"
    else:
        mark("complete", reason="verified")
        return 0
    reason = reason if reason in REASONS - {"verified"} else "run-error"
    print(json.dumps({"reason": reason}), flush=True)
    return 1
