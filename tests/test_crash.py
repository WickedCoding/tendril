from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, unquote_plus, urlparse

import pytest

from tendril import crash, feedback
from tendril.config import Config, JiraConfig
from tendril.tui.app import TendrilApp

SECRET = "PROJ-1 secret summary"


def _cfg() -> Config:
    return Config(jira=JiraConfig(url="https://secret-corp.atlassian.net", email="me@x"))


def _raise() -> RuntimeError:
    try:
        raise RuntimeError(SECRET)
    except RuntimeError as e:
        return e


def _ctx(error: BaseException) -> feedback.FeedbackContext:
    return feedback.FeedbackContext(
        tendril_version="1.7.3",
        python_version="3.12.0",
        os_name="Darwin 27",
        terminal_size="80x24",
        screen_stack=("WatchlistScreen", "SprintRolloverScreen"),
        focused_widget="DataTable",
        recent_actions=("open SprintRolloverScreen",),
        error=feedback.sanitize_traceback(error),
        config_shape=feedback.config_shape(_cfg()),
        crashed=True,
    )


def test_record_then_take_pending_once(isolated_xdg: Path) -> None:
    error = _raise()
    ctx = _ctx(error)
    crash.record(ctx, error)

    assert crash.take_pending() == ctx
    assert not crash.report_path().exists()
    assert crash.take_pending() is None
    assert crash.log_path().exists()  # the local log stays


def test_message_stays_in_local_log_only(isolated_xdg: Path) -> None:
    error = _raise()
    ctx = _ctx(error)
    crash.record(ctx, error)

    assert SECRET in crash.log_path().read_text()
    assert SECRET not in crash.report_path().read_text()
    url = unquote_plus(feedback.issue_url(crash.take_pending(), "bug"))
    assert SECRET not in url
    assert "crash: builtins.RuntimeError" in url
    assert "Tendril crashed." in url


def test_corrupt_report_is_dropped(isolated_xdg: Path) -> None:
    crash.report_path().parent.mkdir(parents=True, exist_ok=True)
    crash.report_path().write_text("{not json")
    assert crash.take_pending() is None
    assert not crash.report_path().exists()


def test_unknown_keys_are_ignored(isolated_xdg: Path) -> None:
    error = _raise()
    crash.record(_ctx(error), error)
    data = json.loads(crash.report_path().read_text())
    data["jira_url"] = "https://secret-corp.atlassian.net"
    crash.report_path().write_text(json.dumps(data))
    ctx = crash.take_pending()
    assert ctx is not None
    assert "secret-corp" not in repr(ctx)


async def test_crash_is_logged_and_offered_once(
    isolated_xdg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pins the `_handle_exception` override against Textual upgrades."""
    from tendril.tui.screens.feedback_modal import CrashReportModal

    def boom(self) -> None:
        raise RuntimeError(SECRET)

    # Run 1: an action raises and closes the app.
    # A scoped patch: `monkeypatch.undo()` would also drop the isolated XDG dirs.
    with monkeypatch.context() as patch:
        patch.setattr(TendrilApp, "action_open_sprint_watchlist", boom)
        app = TendrilApp(_cfg())
        with pytest.raises(RuntimeError):
            async with app.run_test() as pilot:
                await pilot.pause()
                await pilot.press("S")
                await pilot.pause()

    data = json.loads(crash.report_path().read_text())
    assert data["crashed"] is True
    assert data["error"]["type_name"] == "builtins.RuntimeError"
    assert data["screen_stack"] == ["WatchlistScreen"]
    assert SECRET in crash.log_path().read_text()

    # Run 2: the offer appears; `b` opens the prefilled issue.
    app = TendrilApp(_cfg())
    opened: list[str] = []
    monkeypatch.setattr(app, "open_url", lambda url, **_: opened.append(url))
    async with app.run_test() as pilot:
        await pilot.pause()
        assert isinstance(app.screen, CrashReportModal)
        await pilot.press("b")
        await pilot.pause()
    assert len(opened) == 1
    query = parse_qs(urlparse(opened[0]).query)
    assert query["title"] == ["[bug] crash in WatchlistScreen: "]
    assert query["template"] == ["feedback-bug.md"]
    assert SECRET not in unquote_plus(opened[0])

    # Run 3: no offer.
    app = TendrilApp(_cfg())
    async with app.run_test() as pilot:
        await pilot.pause()
        assert not isinstance(app.screen, CrashReportModal)
