from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from tendril.db.engine import build_engine
from tendril.db.schema import init_schema

FIXTURES = Path(__file__).parent / "fixtures" / "jira"


@pytest.fixture(autouse=True)
def _no_version_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every test off pypi.org; version-check tests opt back in with delenv."""
    monkeypatch.setenv("TENDRIL_NO_VERSION_CHECK", "1")


@pytest.fixture
def isolated_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point XDG_CONFIG_HOME and XDG_DATA_HOME at a tmp dir so tests can't touch real config."""
    cfg = tmp_path / "config"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    return tmp_path


@pytest.fixture
def session(tmp_path: Path) -> Session:
    engine = build_engine(tmp_path / "test.db")
    init_schema(engine)
    Factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with Factory() as s:
        yield s


def issue_key_from_path(path: str) -> str:
    """Key from a `rest/api/3/issue/KEY` path. Anything else is a bug in the code under test."""
    prefix = "rest/api/3/issue/"
    assert path.startswith(prefix), f"expected a v3 issue GET, got {path!r}"
    return path[len(prefix):]


class FakeJira:
    """Minimal stand-in for `atlassian.Jira`: returns fixture payloads keyed by issue key.

    Speaks the enhanced_jql contract: token-based pagination via `nextPageToken` + `isLast`.
    Supports the small JQL subset our production code emits:
      - `key in (A,B,C)` — returns matching fixtures
      - `project = "X"` — returns fixtures whose key starts with "X-"
      - `updated >= "..."` — captured but ignored
    """

    def __init__(
        self,
        issues: dict[str, dict],
        link_types: list[dict] | None = None,
    ) -> None:
        self._issues = issues
        self._link_types = link_types or []
        self.jql_calls: list[str] = []
        # Verifiable side-effect log for tests: each entry is a (verb, args) tuple.
        self.sprint_moves: list[tuple[int, list[str]]] = []
        self.sprint_updates: list[tuple[int, dict]] = []
        self.rank_calls: list[dict] = []
        self.get_calls: list[str] = []
        self.get_params: list[dict | None] = []
        self.jql_expands: list[str | None] = []

    def get_issue_link_types(self) -> dict:
        return {"issueLinkTypes": list(self._link_types)}

    def add_issues_to_sprint(self, sprint_id: int, issues: list[str]) -> dict:
        self.sprint_moves.append((sprint_id, list(issues)))
        return {}

    def update_partially_sprint(self, sprint_id: int, data: dict) -> dict:
        self.sprint_updates.append((sprint_id, dict(data)))
        return {}

    def rank_issues(self, data: dict) -> dict:
        self.rank_calls.append(dict(data))
        return {}

    def get(self, path: str, params: dict | None = None) -> dict:
        self.get_calls.append(path)
        self.get_params.append(params)
        key = issue_key_from_path(path)
        try:
            return self._issues[key]
        except KeyError as e:
            raise LookupError(f"FakeJira has no fixture for {key}") from e

    def enhanced_jql(
        self,
        jql: str,
        fields: str | list[str] = "*all",
        nextPageToken: str | None = None,
        limit: int | None = None,
        expand: str | None = None,
    ) -> dict:
        self.jql_calls.append(jql)
        self.jql_expands.append(expand)
        matched: list[dict]
        keys = self._parse_key_in(jql)
        project = self._parse_project_eq(jql)
        if keys is not None:
            matched = [self._issues[k] for k in keys if k in self._issues]
        elif project is not None:
            matched = [i for i in self._issues.values() if i["key"].startswith(f"{project}-")]
        else:
            matched = list(self._issues.values())

        start = int(nextPageToken) if nextPageToken else 0
        page_size = limit or 50
        page = matched[start : start + page_size]
        next_start = start + len(page)
        is_last = next_start >= len(matched)
        return {
            "issues": page,
            "isLast": is_last,
            "nextPageToken": None if is_last else str(next_start),
        }

    @staticmethod
    def _parse_key_in(jql: str) -> list[str] | None:
        marker = "key in ("
        i = jql.find(marker)
        if i < 0:
            return None
        j = jql.find(")", i)
        inside = jql[i + len(marker) : j]
        return [k.strip().strip('"') for k in inside.split(",") if k.strip()]

    @staticmethod
    def _parse_project_eq(jql: str) -> str | None:
        marker = "project = "
        i = jql.find(marker)
        if i < 0:
            return None
        tail = jql[i + len(marker) :].lstrip()
        if tail.startswith('"'):
            end = tail.find('"', 1)
            return tail[1:end] if end > 0 else None
        end = 0
        while end < len(tail) and (tail[end].isalnum() or tail[end] == "_"):
            end += 1
        return tail[:end] or None


@pytest.fixture
def load_fixture():
    def _load(name: str) -> dict:
        return json.loads((FIXTURES / name).read_text())
    return _load


@pytest.fixture
def fake_jira_class():
    return FakeJira
