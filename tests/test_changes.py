from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from tendril.db.models import Comment, Issue, IssueChange, IssueTag, User
from tendril.jira.dto import normalize_issue
from tendril.sync.commands import drop_project, find_changes, sync_issue, sync_project
from tendril.sync.pipeline import upsert_issue

NOW = datetime.now(timezone.utc)
NAMES = {"acc-jane": "Jane Doe", "acc-bob": "Bob"}


def _iso(dt: datetime) -> str:
    """JIRA's timestamp shape, with a non-UTC offset to prove UTC normalisation."""
    return dt.astimezone(timezone(timedelta(hours=1))).strftime("%Y-%m-%dT%H:%M:%S.000%z")


def _history(hid: str, at: datetime, *items: tuple[str, str | None, str | None], author: str = "acc-jane") -> dict:
    return {
        "id": hid,
        "author": {"accountId": author, "displayName": NAMES[author]},
        "created": _iso(at),
        "items": [
            {"field": f, "fieldtype": "jira", "fieldId": f, "from": None, "fromString": a, "to": None, "toString": b}
            for f, a, b in items
        ],
    }


def _with_changelog(payload: dict, *histories: dict, key: str | None = None) -> dict:
    out = copy.deepcopy(payload)
    if key:
        out["key"] = key
    out["changelog"] = {"startAt": 0, "maxResults": 40, "total": len(histories), "histories": list(histories)}
    return out


def _with_comment(payload: dict, cid: str, at: datetime, text: str) -> dict:
    out = copy.deepcopy(payload)
    out["fields"]["comment"]["comments"].append({
        "id": cid,
        "author": {"accountId": "acc-bob", "displayName": "Bob"},
        "body": text,
        "created": _iso(at),
        "updated": _iso(at),
    })
    return out


# --- DTO + pipeline ---------------------------------------------------------


def test_changelog_parses_one_dto_per_item_and_leaves_raw_json(load_fixture) -> None:
    payload = _with_changelog(
        load_fixture("issue_sample.json"),
        _history("200", NOW, ("status", "To Do", "In Progress"), ("assignee", None, "Jane Doe")),
        _history("100", NOW - timedelta(days=3), ("summary", "old", "new")),
    )
    dto = normalize_issue(payload)
    assert [(c.history_id, c.seq, c.field) for c in dto.changes] == [
        ("200", 0, "status"), ("200", 1, "assignee"), ("100", 0, "summary"),
    ]
    assert dto.changes[0].from_string == "To Do" and dto.changes[0].to_string == "In Progress"
    assert dto.changes[1].from_string is None
    assert dto.changes[0].author is not None and dto.changes[0].author.account_id == "acc-jane"
    assert "changelog" not in dto.raw
    assert "changelog" in payload  # the caller's payload is untouched


def test_upsert_is_idempotent_and_never_drops_old_history(session: Session, load_fixture) -> None:
    base = load_fixture("issue_sample.json")
    old = _history("100", NOW - timedelta(days=3), ("summary", "old", "new"))
    new = _history("200", NOW, ("status", "To Do", "Done"))

    upsert_issue(session, normalize_issue(_with_changelog(base, new, old)))
    upsert_issue(session, normalize_issue(_with_changelog(base, new, old)))
    session.commit()
    assert session.query(IssueChange).count() == 2

    # JIRA's window slid: the old history is no longer embedded. Keep it anyway.
    upsert_issue(session, normalize_issue(_with_changelog(base, new)))
    session.commit()
    assert {c.history_id for c in session.scalars(select(IssueChange))} == {"100", "200"}
    assert session.get(User, "acc-jane") is not None


def test_renamed_issue_carries_its_history(session: Session, load_fixture) -> None:
    hist = _history("100", NOW, ("status", "To Do", "Done"))
    upsert_issue(session, normalize_issue(_with_changelog(load_fixture("issue_sample.json"), hist)))
    upsert_issue(session, normalize_issue(_with_changelog(load_fixture("issue_sample.json"), hist, key="NEW-1")))
    session.commit()
    assert [c.issue_key for c in session.scalars(select(IssueChange))] == ["NEW-1"]


def test_both_fetch_paths_request_the_changelog(session: Session, load_fixture, fake_jira_class) -> None:
    client = fake_jira_class({"PROJ-1": load_fixture("issue_sample.json")})
    sync_project(client, session, "PROJ")
    sync_issue(client, session, "PROJ-1")
    assert client.jql_expands and all(e == "changelog" for e in client.jql_expands)
    assert client.get_params[-1]["expand"] == "changelog"


def test_drop_project_removes_its_changelog(session: Session, load_fixture, fake_jira_class) -> None:
    hist = _history("100", NOW, ("status", "To Do", "Done"))
    client = fake_jira_class({
        "PROJ-1": _with_changelog(load_fixture("issue_sample.json"), hist),
        "OTHER-1": _with_changelog(load_fixture("issue_sample.json"), _history("101", NOW, ("x", "a", "b")), key="OTHER-1"),
    })
    sync_project(client, session, "PROJ")
    sync_project(client, session, "OTHER")
    drop_project(session, "PROJ")
    assert [c.history_id for c in session.scalars(select(IssueChange))] == ["101"]


# --- find_changes -----------------------------------------------------------


@pytest.fixture
def seeded(session: Session, load_fixture) -> Session:
    """PROJ-1 (In Progress, tag logo): status change 1h ago, summary change 3d ago, comment 2h ago.
    PROJ-2 (Done): assignee change 30m ago."""
    p1 = _with_changelog(
        load_fixture("issue_sample.json"),
        _history("300", NOW - timedelta(hours=1), ("status", "To Do", "In Progress"), ("Sprint", None, "Sprint 1")),
        _history("100", NOW - timedelta(days=3), ("summary", "old", "new")),
    )
    p1 = _with_comment(p1, "c-new", NOW - timedelta(hours=2), "fresh comment")
    p2 = _with_changelog(
        load_fixture("issue_second.json"),
        _history("400", NOW - timedelta(minutes=30), ("assignee", "Jane Doe", None), author="acc-bob"),
    )
    upsert_issue(session, normalize_issue(p1))
    upsert_issue(session, normalize_issue(p2))
    session.flush()
    session.get(Issue, "PROJ-1").status = "In Progress"
    session.get(Issue, "PROJ-2").status = "Done"
    session.add(IssueTag(issue_key="PROJ-1", tag="logo"))
    session.commit()
    return session


def _shape(entries) -> list[tuple[str, str, str]]:
    return [
        (e.issue_key, e.kind, e.change.field if e.change else e.comment.id)
        for e in entries
    ]


def test_window_and_newest_first_across_kinds(seeded: Session) -> None:
    entries = find_changes(seeded, since=NOW - timedelta(days=1), limit=50)
    assert _shape(entries) == [
        ("PROJ-2", "field", "assignee"),
        ("PROJ-1", "field", "status"),
        ("PROJ-1", "field", "Sprint"),
        ("PROJ-1", "comment", "c-new"),
    ]
    # The fixture's older comments and the 3-day-old summary change fall outside.
    wider = find_changes(seeded, since=NOW - timedelta(days=4), limit=50)
    assert ("PROJ-1", "field", "summary") in _shape(wider)


def test_limit_counts_entries_across_kinds(seeded: Session) -> None:
    entries = find_changes(seeded, since=NOW - timedelta(days=1), limit=2)
    assert _shape(entries) == [("PROJ-2", "field", "assignee"), ("PROJ-1", "field", "status")]


@pytest.mark.parametrize(("filters", "keys"), [
    ({"projects": ["proj"]}, {"PROJ-1", "PROJ-2"}),
    ({"statuses": ["done"]}, {"PROJ-2"}),
    ({"tags": ["LOGO"]}, {"PROJ-1"}),
    ({"statuses": ["done"], "tags": ["logo"]}, set()),
    ({"projects": ["other"]}, set()),
])
def test_search_filters_apply(seeded: Session, filters: dict, keys: set[str]) -> None:
    entries = find_changes(seeded, since=NOW - timedelta(days=1), limit=50, **filters)
    assert {e.issue_key for e in entries} == keys


# --- CLI --------------------------------------------------------------------


@pytest.fixture
def cli_db(isolated_xdg, load_fixture):
    from sqlalchemy.orm import sessionmaker
    from tendril.db.engine import build_engine
    from tendril.db.schema import init_schema

    engine = build_engine()
    init_schema(engine)
    with sessionmaker(bind=engine, expire_on_commit=False, future=True)() as s:
        seeded.__wrapped__(s, load_fixture)
    engine.dispose()


def test_cli_json_shape(cli_db) -> None:
    from tendril.cli import app
    result = CliRunner().invoke(app, ["changes", "--project=PROJ", "--limit=4", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert set(payload) == {"since", "until", "changes"}
    field, *_, comment = payload["changes"]
    assert field == {
        "kind": "field", "key": "PROJ-2", "project": "PROJ",
        "summary": field["summary"], "status": "Done", "at": field["at"],
        "author": "Bob", "field": "assignee", "from": "Jane Doe", "to": None,
        "truncated": False,
    }
    assert comment["kind"] == "comment" and comment["body"] == "fresh comment"
    assert comment["author"] == "Bob" and "field" not in comment
    assert comment["truncated"] is False
    assert len(payload["changes"]) == 4


def test_cli_table_and_empty(cli_db) -> None:
    from tendril.cli import app
    result = CliRunner().invoke(app, ["changes"])
    assert result.exit_code == 0, result.output
    assert "Changes — last 1 day, 4 entries" in result.output
    result = CliRunner().invoke(app, ["changes", "--status=Nope"])
    assert result.exit_code == 0
    assert "No changes in the last 1 day" in result.output


@pytest.mark.parametrize("args", [["--days=0"], ["--limit=0"]])
def test_cli_rejects_non_positive(cli_db, args: list[str]) -> None:
    from tendril.cli import app
    assert CliRunner().invoke(app, ["changes", *args]).exit_code == 2


# --- hidden fields, truncation, comment edits -------------------------------


def test_hide_fields_is_case_insensitive_and_applies_before_limit(seeded: Session) -> None:
    entries = find_changes(
        seeded, since=NOW - timedelta(days=1), limit=2, hide_fields=["ASSIGNEE", "sprint"],
    )
    assert _shape(entries) == [("PROJ-1", "field", "status"), ("PROJ-1", "comment", "c-new")]


def test_comment_edited_in_window_is_a_comment_edit(seeded: Session) -> None:
    old = seeded.scalars(
        select(Comment).where(Comment.created < NOW - timedelta(days=1))
    ).first()
    old.updated = NOW - timedelta(minutes=10)
    seeded.commit()
    entries = find_changes(seeded, since=NOW - timedelta(days=1), limit=50)
    edits = [e for e in entries if e.kind == "comment_edit"]
    assert [e.comment.id for e in edits] == [old.id]
    assert edits[0].at == old.updated
    assert entries[0].kind == "comment_edit"  # 10 minutes ago is the newest entry
    # A comment created inside the window stays a plain `comment`, edited or not.
    assert not any(e.kind == "comment_edit" and e.comment.id == "c-new" for e in entries)


def _write_config(isolated_xdg, body: str) -> None:
    cfg_dir = isolated_xdg / "config" / "tendril"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.toml").write_text(
        '[jira]\nurl = "https://x.atlassian.net"\nemail = "a@b.c"\n' + body
    )


def _fields(args: list[str]) -> list[str]:
    from tendril.cli import app
    result = CliRunner().invoke(app, ["changes", "--json", *args])
    assert result.exit_code == 0, result.output
    return [c.get("field", c["kind"]) for c in json.loads(result.output)["changes"]]


@pytest.fixture
def noisy_db(isolated_xdg, load_fixture):
    """PROJ-1 with a status change, a Rank change and a 2,000-character description change."""
    from sqlalchemy.orm import sessionmaker
    from tendril.db.engine import build_engine
    from tendril.db.schema import init_schema

    engine = build_engine()
    init_schema(engine)
    payload = _with_changelog(
        load_fixture("issue_sample.json"),
        _history("3", NOW - timedelta(minutes=1), ("status", "To Do", "Done")),
        _history("2", NOW - timedelta(minutes=2), ("Rank", None, "Ranked higher")),
        _history("1", NOW - timedelta(minutes=3), ("description", "a" * 2000, "short")),
    )
    with sessionmaker(bind=engine, expire_on_commit=False, future=True)() as s:
        upsert_issue(s, normalize_issue(payload))
        s.commit()
    engine.dispose()
    return isolated_xdg


def test_default_hide_list_applies_without_config(noisy_db) -> None:
    assert _fields([]) == ["status", "description"]
    assert _fields(["--all-fields"]) == ["status", "Rank", "description"]


def test_config_hide_fields_replaces_the_default(noisy_db) -> None:
    _write_config(noisy_db, '[changes]\nhide_fields = ["status"]\n')
    assert _fields([]) == ["Rank", "description"]
    _write_config(noisy_db, "[changes]\nhide_fields = []\n")
    assert _fields([]) == ["status", "Rank", "description"]


def test_long_values_are_cut_unless_full(noisy_db) -> None:
    from tendril.cli import CHANGES_TEXT_LIMIT, app

    def _description(args: list[str]) -> dict:
        result = CliRunner().invoke(app, ["changes", "--json", *args])
        return next(c for c in json.loads(result.output)["changes"] if c.get("field") == "description")

    cut = _description([])
    assert len(cut["from"]) == CHANGES_TEXT_LIMIT and cut["to"] == "short" and cut["truncated"] is True
    whole = _description(["--full"])
    assert len(whole["from"]) == 2000 and whole["truncated"] is False
