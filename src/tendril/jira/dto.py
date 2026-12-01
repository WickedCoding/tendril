from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class UserDTO(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    account_id: str = Field(alias="accountId")
    display_name: str | None = Field(default=None, alias="displayName")
    email: str | None = Field(default=None, alias="emailAddress")


class CommentDTO(BaseModel):
    id: str
    author: UserDTO | None = None
    body: str
    body_raw: Any = None
    created: datetime | None = None
    updated: datetime | None = None


class ChangeDTO(BaseModel):
    """One changed field from a JIRA changelog history.

    A history (one edit by one person) can change several fields; each becomes
    its own ChangeDTO, keyed by the history id plus `seq`, the item's index.
    `from_string` / `to_string` are JIRA's human values (`fromString`/`toString`).
    """

    history_id: str
    seq: int
    author: UserDTO | None = None
    created: datetime | None = None
    field: str
    field_id: str | None = None
    from_string: str | None = None
    to_string: str | None = None


class LinkDTO(BaseModel):
    """One issue link as we care about it: normalized direction + target key."""

    jira_link_id: str
    link_type: str
    direction: str  # "outward" or "inward"
    target_key: str


class LinkTypeDTO(BaseModel):
    """A JIRA link type: the `name` used in write payloads plus its human phrases."""

    name: str
    outward: str
    inward: str


class SprintDTO(BaseModel):
    """One JIRA sprint as it appears on an issue's customfield.

    `state` is `"active"`, `"closed"`, or `"future"` — lowercased on parse so
    the modern (dict) and legacy (toString) shapes normalize to the same value.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: int
    name: str
    state: str
    board_id: int | None = Field(default=None, alias="boardId")
    goal: str | None = None
    start_date: datetime | None = Field(default=None, alias="startDate")
    end_date: datetime | None = Field(default=None, alias="endDate")
    complete_date: datetime | None = Field(default=None, alias="completeDate")


class IssueDTO(BaseModel):
    key: str
    summary: str | None = None
    status: str | None = None
    issuetype: str | None = None
    assignee: UserDTO | None = None
    reporter: UserDTO | None = None
    created: datetime | None = None
    updated: datetime | None = None
    duedate: date | None = None
    parent_key: str | None = None
    story_points: float | None = None
    skills: list[str] = Field(default_factory=list)
    sprints: list[SprintDTO] = Field(default_factory=list)
    links: list[LinkDTO] = Field(default_factory=list)
    comments: list[CommentDTO] = Field(default_factory=list)
    changes: list[ChangeDTO] = Field(default_factory=list)
    raw: dict[str, Any]


# JIRA Cloud's `POST /rest/api/3/search/jql` (enhanced_jql) returns ONLY what
# you name — `*all` there means "all navigable fields" and silently drops
# description plus every custom field. So both endpoints get explicit lists.
# Kept as two literals (not one shared list) so search vs single-issue can
# diverge later without a refactor.
#
# Config-driven custom fields (sprint id, feature-flags id) are appended per
# call via `extra_fields` in fetch.py — see sync.commands._extras_for_cfg.

SEARCH_FIELDS: list[str] = [
    "summary", "status", "issuetype",
    "assignee", "reporter",
    "created", "updated", "duedate",
    "parent", "description",
    "issuelinks", "comment",
]

ISSUE_FIELDS: list[str] = [
    "summary", "status", "issuetype",
    "assignee", "reporter",
    "created", "updated", "duedate",
    "parent", "description",
    "issuelinks", "comment",
]


def _get(d: dict | None, *path: str, default: Any = None) -> Any:
    cur: Any = d
    for p in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(p)
        if cur is None:
            return default
    return cur


def _body_to_text(body: Any) -> str:
    """JIRA Cloud returns comment bodies as ADF (dict). Fall back to a JSON dump."""
    if isinstance(body, str):
        return body
    if isinstance(body, dict):
        return adf_to_text(body)
    return str(body) if body is not None else ""


def adf_to_text(node: dict) -> str:
    """Best-effort flatten of Atlassian Document Format to plain text."""
    parts: list[str] = []
    if node.get("type") == "text" and isinstance(node.get("text"), str):
        parts.append(node["text"])
    for child in node.get("content") or []:
        if isinstance(child, dict):
            parts.append(adf_to_text(child))
    return "".join(parts)


def _parse_user(raw: dict | None) -> UserDTO | None:
    if not raw or not raw.get("accountId"):
        return None
    return UserDTO.model_validate(raw)


def _parse_links(payload: dict) -> list[LinkDTO]:
    result: list[LinkDTO] = []
    for link in _get(payload, "fields", "issuelinks", default=[]) or []:
        type_name = _get(link, "type", "name", default="Relates") or "Relates"
        link_id = str(link.get("id", ""))
        outward = link.get("outwardIssue")
        inward = link.get("inwardIssue")
        if outward and outward.get("key"):
            result.append(LinkDTO(
                jira_link_id=link_id,
                link_type=type_name,
                direction="outward",
                target_key=outward["key"],
            ))
        if inward and inward.get("key"):
            result.append(LinkDTO(
                jira_link_id=link_id,
                link_type=type_name,
                direction="inward",
                target_key=inward["key"],
            ))
    return result


# Legacy JIRA (pre-GDPR-migration and some on-prem tenants) returns each sprint
# as the `toString()` output of a Java object rather than a JSON object. Modern
# Cloud returns dicts. We accept both.
_LEGACY_SPRINT_RE = re.compile(r"\[(.*)\]$")


def _parse_legacy_sprint(raw: str) -> dict[str, Any] | None:
    """Parse a `com.atlassian.greenhopper.service.sprint.Sprint@…[k=v,…]` string.

    Returns the k/v pairs as a plain dict (values that are literally `<null>`
    are dropped). Returns None if the shape isn't recognised so the caller can
    skip it rather than raise.
    """
    m = _LEGACY_SPRINT_RE.search(raw)
    if m is None:
        return None
    result: dict[str, Any] = {}
    for pair in m.group(1).split(","):
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        v = v.strip()
        if v == "<null>" or v == "":
            continue
        result[k.strip()] = v
    if "id" not in result or "name" not in result or "state" not in result:
        return None
    return result


def _parse_sprints(payload: dict, field_id: str | None) -> list[SprintDTO]:
    """Extract the configured sprint customfield into `SprintDTO`s.

    No field_id (unconfigured) or field missing/null → empty list. Handles both
    the modern list-of-dicts and legacy list-of-toString-strings shapes.
    """
    if not field_id:
        return []
    raw = _get(payload, "fields", field_id, default=None)
    if not raw:
        return []
    out: list[SprintDTO] = []
    for item in raw:
        if isinstance(item, dict):
            data = dict(item)
        elif isinstance(item, str):
            parsed = _parse_legacy_sprint(item)
            if parsed is None:
                continue
            data = parsed
        else:
            continue
        state = data.get("state")
        if isinstance(state, str):
            data["state"] = state.lower()
        try:
            out.append(SprintDTO.model_validate(data))
        except Exception:
            continue
    return out


def _parse_story_points(payload: dict, field_id: str | None) -> float | None:
    """Read the configured Story Points custom field as a float.

    JIRA stores SP as a numeric field. Missing/null/unparseable → None so the
    row lands as NULL in the cache rather than crashing the sync.
    """
    if not field_id:
        return None
    value = _get(payload, "fields", field_id, default=None)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_skills(payload: dict, field_id: str | None) -> list[str]:
    """Read the configured Skills multi-select as a list of option labels.

    JIRA multi-selects arrive as a list of `{value: ..., ...}` option objects;
    some tenants flatten to plain strings. Both shapes normalize to a plain list
    of labels. Unset field → empty list.
    """
    if not field_id:
        return []
    raw = _get(payload, "fields", field_id, default=None)
    if not raw:
        return []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            label = item.get("value") or item.get("name")
            if label is not None:
                out.append(str(label))
        elif isinstance(item, str):
            out.append(item)
    return out


def _parse_comments(payload: dict) -> list[CommentDTO]:
    comments = _get(payload, "fields", "comment", "comments", default=[]) or []
    result: list[CommentDTO] = []
    for c in comments:
        result.append(CommentDTO(
            id=str(c.get("id", "")),
            author=_parse_user(c.get("author")),
            body=_body_to_text(c.get("body")),
            body_raw=c.get("body"),
            created=c.get("created"),
            updated=c.get("updated"),
        ))
    return result


def _parse_changelog(payload: dict) -> list[ChangeDTO]:
    """Flatten `changelog.histories[].items[]` into one ChangeDTO per changed field."""
    histories = _get(payload, "changelog", "histories", default=[]) or []
    result: list[ChangeDTO] = []
    for history in histories:
        if not isinstance(history, dict) or history.get("id") is None:
            continue
        author = _parse_user(history.get("author"))
        for seq, item in enumerate(history.get("items") or []):
            if not isinstance(item, dict) or not item.get("field"):
                continue
            result.append(ChangeDTO(
                history_id=str(history["id"]),
                seq=seq,
                author=author,
                created=history.get("created"),
                field=item["field"],
                field_id=item.get("fieldId"),
                from_string=item.get("fromString"),
                to_string=item.get("toString"),
            ))
    return result


def normalize_issue(
    payload: dict,
    sprint_field_id: str | None = None,
    story_points_field_id: str | None = None,
    skills_field_id: str | None = None,
) -> IssueDTO:
    """Turn a raw v3 issue payload (single GET or `enhanced_jql` page) into a flat IssueDTO.

    The three `*_field_id` params are configured customfield ids
    (e.g. `customfield_10020`); when None, the corresponding IssueDTO field
    stays at its empty default regardless of what the payload carries.
    """
    fields = payload.get("fields") or {}
    return IssueDTO(
        key=payload["key"],
        summary=fields.get("summary"),
        status=_get(fields, "status", "name"),
        issuetype=_get(fields, "issuetype", "name"),
        assignee=_parse_user(fields.get("assignee")),
        reporter=_parse_user(fields.get("reporter")),
        created=fields.get("created"),
        updated=fields.get("updated"),
        duedate=fields.get("duedate"),
        parent_key=_get(fields, "parent", "key"),
        story_points=_parse_story_points(payload, story_points_field_id),
        skills=_parse_skills(payload, skills_field_id),
        sprints=_parse_sprints(payload, sprint_field_id),
        links=_parse_links(payload),
        comments=_parse_comments(payload),
        changes=_parse_changelog(payload),
        # The changelog lives in `issue_change`; keeping it in raw_json too
        # would add up to 40 histories to every cached issue row.
        raw={k: v for k, v in payload.items() if k != "changelog"},
    )
