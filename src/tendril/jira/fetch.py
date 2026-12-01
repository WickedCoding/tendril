from __future__ import annotations

from typing import Any, Iterable, Protocol

from tendril.jira.dto import ISSUE_FIELDS, SEARCH_FIELDS, IssueDTO, LinkTypeDTO, normalize_issue

JQL_CHUNK = 50
# Both endpoints embed only the newest histories (40 on `search/jql`); the
# pipeline keeps every history it has seen, so the cache grows past that window.
CHANGELOG_EXPAND = "changelog"


class JiraLike(Protocol):
    def get(self, path: str, params: dict[str, Any] | None = None) -> Any: ...
    def enhanced_jql(
        self,
        jql: str,
        fields: str | list[str] = "*all",
        nextPageToken: str | None = None,
        limit: int | None = None,
        expand: str | None = None,
    ) -> dict[str, Any]: ...
    def get_issue_link_types(self) -> dict[str, Any]: ...


def issue_path(key: str) -> str:
    """REST path for one issue on API v3.

    Pinned to v3 on purpose: `atlassian.Jira.issue()` follows the client's default
    API version (2), which returns description and comment bodies as wiki markup
    instead of the ADF that `enhanced_jql` (always v3) gives the project sync.
    """
    return f"rest/api/3/issue/{key}"


def fetch_link_types(client: JiraLike) -> list[LinkTypeDTO]:
    """Fetch every issue link type the configured JIRA instance offers."""
    payload = client.get_issue_link_types()
    raw = payload.get("issueLinkTypes", payload) if isinstance(payload, dict) else payload
    return [
        LinkTypeDTO(name=t["name"], outward=t["outward"], inward=t["inward"])
        for t in raw
    ]


def _compose(base: list[str], extra: list[str] | None) -> str:
    """Join base + extra field names into the CSV JIRA expects, deduping."""
    if not extra:
        return ",".join(base)
    seen: set[str] = set()
    out: list[str] = []
    for f in [*base, *extra]:
        if f and f not in seen:
            seen.add(f)
            out.append(f)
    return ",".join(out)


def fetch_issue(
    client: JiraLike,
    key: str,
    extra_fields: list[str] | None = None,
    sprint_field_id: str | None = None,
    story_points_field_id: str | None = None,
    skills_field_id: str | None = None,
) -> IssueDTO:
    """Fetch a single issue with links and comments, normalized to an IssueDTO."""
    payload = client.get(
        issue_path(key),
        params={"fields": _compose(ISSUE_FIELDS, extra_fields), "expand": CHANGELOG_EXPAND},
    )
    return normalize_issue(
        payload,
        sprint_field_id=sprint_field_id,
        story_points_field_id=story_points_field_id,
        skills_field_id=skills_field_id,
    )


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def search_by_keys(
    client: JiraLike,
    keys: list[str],
    extra_fields: list[str] | None = None,
    sprint_field_id: str | None = None,
    story_points_field_id: str | None = None,
    skills_field_id: str | None = None,
) -> list[IssueDTO]:
    """Fetch many issues by key via JQL, chunking the key list to stay within request limits."""
    out: list[IssueDTO] = []
    for chunk in _chunks(keys, JQL_CHUNK):
        out.extend(search_by_jql(
            client, jql_key_in(chunk),
            extra_fields=extra_fields,
            sprint_field_id=sprint_field_id,
            story_points_field_id=story_points_field_id,
            skills_field_id=skills_field_id,
        ))
    return out


def jql_key_in(keys: list[str]) -> str:
    """Build a JQL `key in (...)` clause. Empty input yields a clause that matches nothing."""
    if not keys:
        return "key in (NONEXISTENT-0)"
    quoted = ",".join(keys)
    return f"key in ({quoted})"


def search_by_jql(
    client: JiraLike,
    jql: str,
    extra_fields: list[str] | None = None,
    sprint_field_id: str | None = None,
    story_points_field_id: str | None = None,
    skills_field_id: str | None = None,
) -> list[IssueDTO]:
    """Run a JQL query and return normalized DTOs, paginating until exhausted.

    Uses JIRA Cloud's token-based pagination (`enhanced_jql`): each response
    carries `nextPageToken` + `isLast`, replacing the deprecated `startAt/total` shape.
    """
    fields = _compose(SEARCH_FIELDS, extra_fields)
    out: list[IssueDTO] = []
    token: str | None = None
    while True:
        page = client.enhanced_jql(
            jql, fields=fields, nextPageToken=token, limit=JQL_CHUNK, expand=CHANGELOG_EXPAND,
        )
        issues = page.get("issues") or []
        out.extend(
            normalize_issue(
                p,
                sprint_field_id=sprint_field_id,
                story_points_field_id=story_points_field_id,
                skills_field_id=skills_field_id,
            )
            for p in issues
        )
        if page.get("isLast"):
            break
        token = page.get("nextPageToken")
        if not token:
            break
    return out
