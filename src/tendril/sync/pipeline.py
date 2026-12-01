from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session

from tendril.db.models import Comment, Issue, IssueChange, IssueLink, IssueSprint, Sprint, User
from tendril.jira.dto import IssueDTO, SprintDTO, UserDTO


def _upsert_user(session: Session, dto: UserDTO | None) -> str | None:
    if dto is None:
        return None
    existing = session.get(User, dto.account_id)
    if existing is None:
        session.add(User(
            account_id=dto.account_id,
            display_name=dto.display_name,
            email=dto.email,
        ))
    else:
        if dto.display_name is not None:
            existing.display_name = dto.display_name
        if dto.email is not None:
            existing.email = dto.email
    return dto.account_id


def upsert_issue(session: Session, dto: IssueDTO) -> Issue:
    """Upsert the Issue row and all its links + comments. Replaces links wholesale."""
    assignee_id = _upsert_user(session, dto.assignee)
    reporter_id = _upsert_user(session, dto.reporter)

    row = session.get(Issue, dto.key)
    if row is None:
        row = Issue(key=dto.key, raw_json=dto.raw, last_synced_at=datetime.now(timezone.utc))
        session.add(row)

    row.summary = dto.summary
    row.status = dto.status
    row.issuetype = dto.issuetype
    row.assignee_account_id = assignee_id
    row.reporter_account_id = reporter_id
    row.created = dto.created
    row.updated = dto.updated
    row.duedate = dto.duedate
    row.parent_key = dto.parent_key
    row.story_points = dto.story_points
    row.skills = list(dto.skills)
    row.raw_json = dto.raw
    row.last_synced_at = datetime.now(timezone.utc)

    _replace_links(session, dto)
    _replace_sprints(session, dto)
    _upsert_comments(session, dto)
    _upsert_changes(session, dto)
    return row


def _replace_links(session: Session, dto: IssueDTO) -> None:
    """Wipe this issue's outgoing/incoming links and reinsert from the DTO.

    JIRA's issuelinks payload is the current truth; deleted links won't appear,
    so a wholesale replace is safer than trying to diff.
    """
    session.execute(delete(IssueLink).where(IssueLink.source_key == dto.key))
    for link in dto.links:
        session.add(IssueLink(
            source_key=dto.key,
            target_key=link.target_key,
            link_type=link.link_type,
            direction=link.direction,
            jira_link_id=link.jira_link_id,
        ))


def _upsert_sprint(session: Session, sprint: SprintDTO) -> None:
    """Insert or refresh one Sprint row. State/dates change JIRA-side over time."""
    existing = session.get(Sprint, sprint.id)
    if existing is None:
        session.add(Sprint(
            id=sprint.id,
            name=sprint.name,
            state=sprint.state,
            board_id=sprint.board_id,
            goal=sprint.goal,
            start_date=sprint.start_date,
            end_date=sprint.end_date,
            complete_date=sprint.complete_date,
        ))
        return
    existing.name = sprint.name
    existing.state = sprint.state
    existing.board_id = sprint.board_id
    existing.goal = sprint.goal
    existing.start_date = sprint.start_date
    existing.end_date = sprint.end_date
    existing.complete_date = sprint.complete_date


def _replace_sprints(session: Session, dto: IssueDTO) -> None:
    """Refresh sprint metadata rows and replace the issue's join rows wholesale.

    Mirrors _replace_links: JIRA's customfield payload is the current truth,
    so diffing an issue's sprints is unsafe. Sprint rows themselves are upserted
    (many issues share them) so state changes propagate.
    """
    for sprint in dto.sprints:
        _upsert_sprint(session, sprint)
    session.execute(delete(IssueSprint).where(IssueSprint.issue_key == dto.key))
    for sprint in dto.sprints:
        session.add(IssueSprint(issue_key=dto.key, sprint_id=sprint.id))


def _upsert_comments(session: Session, dto: IssueDTO) -> None:
    for c in dto.comments:
        _upsert_user(session, c.author)
        row = session.get(Comment, c.id)
        if row is None:
            session.add(Comment(
                id=c.id,
                issue_key=dto.key,
                author_account_id=c.author.account_id if c.author else None,
                body=c.body,
                body_raw=c.body_raw,
                created=c.created,
                updated=c.updated,
            ))
        else:
            row.body = c.body
            row.body_raw = c.body_raw
            row.updated = c.updated
            row.author_account_id = c.author.account_id if c.author else row.author_account_id


def _upsert_changes(session: Session, dto: IssueDTO) -> None:
    """Insert changelog rows we haven't seen. Never deletes.

    Each fetch embeds only the newest histories, so a payload missing an old
    history does not mean it went away; replacing wholesale would throw away
    what earlier syncs collected. An existing row only gets its `issue_key`
    refreshed, which carries the history along when JIRA renames the issue.
    """
    for c in dto.changes:
        _upsert_user(session, c.author)
        row = session.get(IssueChange, (c.history_id, c.seq))
        if row is None:
            session.add(IssueChange(
                history_id=c.history_id,
                seq=c.seq,
                issue_key=dto.key,
                author_account_id=c.author.account_id if c.author else None,
                created=c.created,
                field=c.field,
                field_id=c.field_id,
                from_string=c.from_string,
                to_string=c.to_string,
            ))
        else:
            row.issue_key = dto.key
