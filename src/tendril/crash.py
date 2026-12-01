"""Crash log for the TUI, and the pending one-time crash report.

A crash writes two files next to the cache:

- `crash.log`: the full traceback, message included. It stays on this machine.
- `crash-report.json`: the allowlisted `FeedbackContext` for a public bug report.
  It never holds the exception message. The next start reads it once, deletes
  it, and offers to open a prefilled GitHub issue from it.

Both files hold only the newest crash.
"""
from __future__ import annotations

import json
import traceback
from dataclasses import asdict, fields
from datetime import datetime, timezone
from pathlib import Path

from tendril import config as config_mod
from tendril.feedback import FeedbackContext, SanitizedError

LOG_NAME = "crash.log"
REPORT_NAME = "crash-report.json"


def log_path() -> Path:
    return config_mod.data_dir() / LOG_NAME


def report_path() -> Path:
    return config_mod.data_dir() / REPORT_NAME


def record(ctx: FeedbackContext, exc: BaseException) -> None:
    """Write `crash.log` and `crash-report.json`. Never raises: the crash comes first."""
    try:
        config_mod.data_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    try:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        trace = "".join(traceback.format_exception(exc))
        log_path().write_text(
            f"tendril {ctx.tendril_version} crashed at {stamp}\n\n{trace}",
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        report_path().write_text(json.dumps(asdict(ctx), indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _from_dict(data: dict) -> FeedbackContext:
    """Rebuild the context from known fields only, so the file cannot add any."""
    known = {f.name for f in fields(FeedbackContext)}
    values = {k: v for k, v in data.items() if k in known}
    error = values.get("error")
    if error is not None:
        values["error"] = SanitizedError(
            type_name=str(error["type_name"]),
            frames=tuple(str(f) for f in error["frames"]),
        )
    for key in ("screen_stack", "recent_actions"):
        values[key] = tuple(str(v) for v in values[key])
    values["config_shape"] = tuple((str(n), bool(v)) for n, v in values["config_shape"])
    values["crashed"] = True
    return FeedbackContext(**values)


def take_pending() -> FeedbackContext | None:
    """Return the pending crash report and delete it, so it is offered only once.

    A file that cannot be read or parsed is deleted too, and returns None.
    """
    path = report_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        path.unlink()
    except OSError:
        # If it cannot be deleted, do not offer it: it would come back every start.
        return None
    try:
        return _from_dict(json.loads(raw))
    except Exception:  # noqa: BLE001 - a corrupt report is dropped, not fatal
        return None


__all__ = ["log_path", "record", "report_path", "take_pending"]
