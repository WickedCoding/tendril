from __future__ import annotations

from importlib.metadata import version as _pkg_version
from typing import Callable

import typer
from rich.console import Console
from rich.prompt import Prompt
from rich.table import Table
from sqlalchemy import select
from sqlalchemy.orm import Session
from typer.core import TyperGroup

from tendril import config as cfg_mod
from tendril import version_check
from tendril.config import Config, ConfigError, FieldsConfig, JiraConfig, LinksConfig, SyncConfig
from tendril.tags import ops as tag_ops
from tendril.db.engine import build_engine, session_factory
from tendril.db.comments import comment_body, format_comments, issue_comments
from tendril.db.links import link_phrase, link_phrases
from tendril.db.models import Comment, Issue, IssueLink, WatchlistEntry
from tendril.db.schema import init_schema
from tendril.db.users import format_user, resolve_display_names
from tendril.jira import client as jira_client
from tendril.jira.render import render_description
from tendril.sync import commands as sync_ops
from tendril.text import local_time, plural



class _RootGroup(TyperGroup):
    """Root group that keeps the raw argv in `ctx.meta` for the root callback.

    Click no longer exposes the subcommand's arguments to the group callback, and
    `_root` needs them to skip the update notice for `--json` output.
    """

    def parse_args(self, ctx, args):
        ctx.meta["argv"] = list(args)
        return super().parse_args(ctx, args)


app = typer.Typer(help="tendril — a keyboard-driven JIRA companion.", cls=_RootGroup)
config_app = typer.Typer(help="Manage tendril configuration.", no_args_is_help=True)
sync_app = typer.Typer(
    help=(
        "Refresh the local cache from JIRA. Bare `tendril sync` refetches every "
        "issue changed since the last sync, across every project you've synced."
    ),
    invoke_without_command=True,
)
project_app = typer.Typer(help="Manage cached JIRA projects.", no_args_is_help=True)
watchlist_app = typer.Typer(help="Manage the curated issue watchlist.", no_args_is_help=True)
tag_app = typer.Typer(help="Manage local tags on cached issues (never pushed to JIRA).", no_args_is_help=True)
app.add_typer(config_app, name="config")
app.add_typer(sync_app, name="sync")
app.add_typer(project_app, name="project")
app.add_typer(watchlist_app, name="watchlist")
app.add_typer(tag_app, name="tag")

console = Console()
err_console = Console(stderr=True)


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"tendril {_pkg_version('tendril-jira')}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def _root(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the installed tendril version.",
    ),
) -> None:
    """Launch the TUI when no subcommand is given."""
    if ctx.invoked_subcommand is not None:
        # JSON output must stay machine-parseable, so it never gets the notice.
        if "--json" not in ctx.meta.get("argv", []):
            update_available = version_check.check()
            if update_available:
                console.print(f"[yellow]{version_check.notice(update_available)}[/yellow]", soft_wrap=True)
        return
    cfg = _load_config_or_die()
    from tendril.tui.app import TendrilApp
    TendrilApp(cfg, update_available=version_check.check()).run()


def _load_config_or_die() -> Config:
    try:
        return cfg_mod.load()
    except ConfigError as e:
        err_console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)


def _open_session() -> tuple[Session, Callable[[], None]]:
    engine = build_engine()
    init_schema(engine)
    Factory = session_factory(engine)
    session = Factory()
    return session, lambda: session.close()


@config_app.command("init")
def config_init() -> None:
    """Interactively write ~/.config/tendril/config.toml and store the API token."""
    console.print("[bold]tendril config[/bold] — first-time setup")
    url = Prompt.ask("JIRA URL (e.g. https://acme.atlassian.net)").rstrip("/")
    email = Prompt.ask("Your Atlassian email")
    token = Prompt.ask("API token (create at id.atlassian.com)", password=True)

    cfg = Config(
        jira=JiraConfig(url=url, email=email),
        fields=FieldsConfig(),
        links=LinksConfig(),
        sync=SyncConfig(),
    )
    path = cfg_mod.save(cfg)
    try:
        cfg_mod.set_token(email, token)
    except ConfigError as e:
        err_console.print(f"[red]{e}[/red]")
        err_console.print(f"[dim]Config file at {path} was still written.[/dim]")
        raise typer.Exit(1)
    console.print(f"[green]Wrote[/green] {path}")
    console.print(f"[green]Stored token in keyring[/green] (service={cfg_mod.KEYRING_SERVICE}, user={email})")
    console.print("Try: [cyan]tendril whoami[/cyan]")


@config_app.command("show")
def config_show() -> None:
    """Print the current configuration (token is never printed)."""
    try:
        cfg = cfg_mod.load()
    except ConfigError as e:
        err_console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    console.print(f"config file: {cfg_mod.config_path()}")
    console.print(f"data dir:    {cfg_mod.data_dir()}")
    console.print(f"[bold]jira[/bold]   url={cfg.jira.url}  email={cfg.jira.email}")
    console.print(
        f"[bold]fields[/bold] feature_flags={cfg.fields.feature_flags}  "
        f"sprint={cfg.fields.sprint}  story_points={cfg.fields.story_points}  "
        f"skills={cfg.fields.skills}"
    )
    console.print(f"[bold]links[/bold]  default_link_type={cfg.links.default_link_type}")
    console.print(f"[bold]skills[/bold] totals={cfg.skills.totals}")
    console.print(f"[bold]rollover[/bold] statuses={cfg.rollover.statuses}")
    console.print(f"[bold]changes[/bold] hide_fields={cfg.changes.hide_fields}")
    if cfg.boards:
        for project_key, board in cfg.boards.items():
            console.print(
                f"[bold]boards.{project_key}[/bold] sprint_pattern={board.sprint_pattern!r}"
            )


@app.command()
def whoami() -> None:
    """Fetch and display the current JIRA user (verifies auth)."""
    cfg = _load_config_or_die()
    try:
        client = jira_client.build(cfg)
    except ConfigError as e:
        err_console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    try:
        me = jira_client.myself(client)
    except Exception as e:
        err_console.print(f"[red]JIRA request failed:[/red] {e}")
        raise typer.Exit(2)

    account_id = me.get("accountId")
    if account_id and cfg.jira.account_id != account_id:
        cfg.jira.account_id = account_id
        cfg_mod.save(cfg)

    console.print(f"[green]{me.get('displayName', '?')}[/green] <{me.get('emailAddress', '?')}>")
    console.print(f"accountId: {account_id or '?'}")
    console.print(f"timezone:  {me.get('timeZone', '?')}")


@sync_app.command("issue")
def sync_issue_cmd(
    keys: list[str] = typer.Argument(..., help="One or more JIRA issue keys."),
) -> None:
    """Fetch one or more JIRA issues and upsert them into the local cache.

    Each key is synced independently — a failure on one key logs the error
    and the batch continues. Exit code is 2 if any key failed.
    """
    cfg = _load_config_or_die()
    client = jira_client.build(cfg)
    session, close = _open_session()
    failures = 0
    try:
        for key in keys:
            try:
                row = sync_ops.sync_issue(client, session, key, cfg=cfg)
            except Exception as e:
                err_console.print(f"[red]Sync failed[/red] for {key}: {e}")
                failures += 1
                continue
            if row.key != key:
                console.print(
                    f"[yellow]Note:[/yellow] {key} has been moved to [bold]{row.key}[/bold]. "
                    "Watchlist entry migrated."
                )
            console.print(f"[green]Synced[/green] {row.key} — {row.summary}")
    finally:
        close()

    if failures:
        err_console.print(f"[red]{plural(failures, 'issue')} failed to sync.[/red]")
        raise typer.Exit(2)


@project_app.command("sync")
def project_sync_cmd(
    project_keys: list[str] = typer.Argument(..., help="One or more JIRA project keys."),
) -> None:
    """Fetch every issue in one or more JIRA projects into the local cache.

    Each project is synced independently — a failure on one project logs the
    error and the batch continues. Exit code is 2 if any project failed.
    """
    cfg = _load_config_or_die()
    client = jira_client.build(cfg)
    session, close = _open_session()
    failures = 0
    try:
        for project_key in project_keys:
            console.print(f"[dim]Syncing project[/dim] [bold]{project_key}[/bold]…")
            try:
                rows = sync_ops.sync_project(client, session, project_key, cfg=cfg)
            except Exception as e:
                err_console.print(f"[red]Sync failed[/red] for {project_key}: {e}")
                failures += 1
                continue
            console.print(
                f"[green]Synced[/green] {plural(len(rows), 'issue')} from project [bold]{project_key}[/bold]."
            )
    finally:
        close()

    if failures:
        err_console.print(f"[red]{plural(failures, 'project')} failed to sync.[/red]")
        raise typer.Exit(2)


@project_app.command("drop")
def project_drop_cmd(
    project_keys: list[str] = typer.Argument(..., help="One or more JIRA project keys."),
) -> None:
    """Purge every cached row belonging to the named projects.

    Removes issues, comments, links, sprint join rows, and each project's
    sync-state marker. Watchlist entries, local tags, sprint metadata, and
    rollover history are user data / cross-project state and are left alone.
    Runs with no confirmation.
    """
    session, close = _open_session()
    try:
        for project_key in project_keys:
            removed = sync_ops.drop_project(session, project_key)
            console.print(
                f"[green]Dropped[/green] {plural(removed, 'issue')} from project [bold]{project_key}[/bold]."
            )
    finally:
        close()


@sync_app.callback(invoke_without_command=True)
def sync_root(ctx: typer.Context) -> None:
    """Refresh every previously-synced project incrementally when called bare."""
    if ctx.invoked_subcommand is not None:
        return
    cfg = _load_config_or_die()
    client = jira_client.build(cfg)
    session, close = _open_session()
    try:
        rows = sync_ops.incremental_sync(client, session, cfg=cfg)
        if not rows:
            console.print(
                "[dim]Nothing to sync. Run `tendril project sync KEY` at least once first.[/dim]"
            )
            return
        console.print(f"[green]Synced[/green] {plural(len(rows), 'changed issue')}.")
    except Exception as e:
        err_console.print(f"[red]Sync failed:[/red] {e}")
        raise typer.Exit(2)
    finally:
        close()


@sync_app.command("link-types")
def sync_link_types_cmd() -> None:
    """Fetch the JIRA instance's issue link types and replace the local cache."""
    cfg = _load_config_or_die()
    client = jira_client.build(cfg)
    session, close = _open_session()
    try:
        rows = sync_ops.sync_link_types(client, session)
        console.print(f"[green]Synced[/green] {plural(len(rows), 'link type')}.")
        for r in rows:
            console.print(f"  [bold]{r.name}[/bold] · {r.outward} · {r.inward}")
    except Exception as e:
        err_console.print(f"[red]Sync failed:[/red] {e}")
        raise typer.Exit(2)
    finally:
        close()


@watchlist_app.command("add")
def watchlist_add_cmd(
    keys: list[str] = typer.Argument(..., help="One or more JIRA issue keys."),
    note: str | None = typer.Option(None, "--note", "-n", help="Optional note attached to each entry."),
    tags: list[str] = typer.Option(
        [], "--tag", "-t",
        help="Optional tag applied to each key (repeat to add several).",
    ),
) -> None:
    """Add issue keys to the watchlist (idempotent).

    Does not fetch from JIRA. If a key isn't in the local cache yet, sync the
    project (`tendril project sync KEY`) or the single issue (`tendril sync issue KEY`).
    """
    session, close = _open_session()
    try:
        _, uncached = sync_ops.add_to_watchlist(session, keys, note=note, tags=tags)
        total = session.query(WatchlistEntry).count()
        console.print(f"[green]Watchlist size:[/green] {plural(total, 'entry', 'entries')} after add.")
        if uncached:
            console.print(
                f"[yellow]Not yet in cache:[/yellow] {', '.join(uncached)}\n"
                "[dim]Run `tendril project sync KEY` or `tendril sync issue KEY` to populate.[/dim]"
            )
    finally:
        close()


@watchlist_app.command("remove")
def watchlist_remove_cmd(
    keys: list[str] = typer.Argument(..., help="One or more JIRA issue keys."),
) -> None:
    """Remove issue keys from the watchlist. The cached issue rows are left alone."""
    session, close = _open_session()
    try:
        n = sync_ops.remove_from_watchlist(session, keys)
        console.print(f"[green]Removed[/green] {plural(n, 'entry', 'entries')}.")
    finally:
        close()


@watchlist_app.command("list")
def watchlist_list_cmd() -> None:
    """Print the watchlist with cached issue metadata (run `sync watchlist` to populate)."""
    session, close = _open_session()
    try:
        entries = sync_ops.list_watchlist(session)
        if not entries:
            console.print("[dim]Watchlist is empty.[/dim]")
            return
        table = Table(title="Watchlist")
        table.add_column("key")
        table.add_column("status")
        table.add_column("summary")
        table.add_column("updated")
        table.add_column("tags")
        table.add_column("note")
        for entry, issue, tags in entries:
            table.add_row(
                entry.issue_key,
                (issue.status if issue else "[dim]-not synced-[/dim]") or "-",
                (issue.summary if issue else "") or "",
                local_time(issue.updated if issue else None, missing="-"),
                ", ".join(tags),
                entry.note or "",
            )
        console.print(table)
    finally:
        close()


@app.command()
def show(
    key: str,
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    no_comments: bool = typer.Option(False, "--no-comments", help="Leave out the comments; only their count is shown."),
) -> None:
    """Print an issue from the local cache: fields, description, linked issues, and comments."""
    import json as _json

    session, close = _open_session()
    try:
        issue = session.get(Issue, key)
        if issue is None:
            err_console.print(f"[yellow]{key} not in local cache. Run `tendril sync issue {key}` first.[/yellow]")
            raise typer.Exit(1)

        comments = [] if no_comments else issue_comments(session, key)
        names = resolve_display_names(
            session,
            (issue.assignee_account_id, issue.reporter_account_id, *(c.author_account_id for c in comments)),
        )
        description = render_description(issue.raw_json)
        links = session.scalars(
            select(IssueLink).where(IssueLink.source_key == key).order_by(IssueLink.id)
        ).all()
        children = session.scalars(
            select(Issue).where(Issue.parent_key == key).order_by(Issue.key)
        ).all()
        targets = {
            i.key: i
            for i in session.scalars(
                select(Issue).where(Issue.key.in_({link.target_key for link in links}))
            ).all()
        }
        phrases = link_phrases(session)
        comment_count = session.query(Comment).filter(Comment.issue_key == key).count()

        def _user(account_id: str | None) -> str | None:
            return names.get(account_id, account_id) if account_id else None

        if json_out:
            payload = {
                "key": issue.key,
                "project": issue.key.rsplit("-", 1)[0],
                "summary": issue.summary,
                "status": issue.status,
                "issuetype": issue.issuetype,
                "assignee": _user(issue.assignee_account_id),
                "reporter": _user(issue.reporter_account_id),
                "parent": issue.parent_key,
                "created": issue.created.isoformat() if issue.created else None,
                "updated": issue.updated.isoformat() if issue.updated else None,
                "duedate": issue.duedate.isoformat() if issue.duedate else None,
                "synced": issue.last_synced_at.isoformat(),
                "description": description.plain if description is not None else None,
                "links": [
                    {
                        "key": link.target_key,
                        "type": link.link_type,
                        "direction": link.direction,
                        "phrase": link_phrase(link.link_type, link.direction, phrases),
                        "summary": targets[link.target_key].summary if link.target_key in targets else None,
                        "status": targets[link.target_key].status if link.target_key in targets else None,
                        "cached": link.target_key in targets,
                    }
                    for link in links
                ],
                "children": [
                    {"key": c.key, "summary": c.summary, "status": c.status}
                    for c in children
                ],
                "comment_count": comment_count,
            }
            if not no_comments:
                payload["comments"] = [
                    {
                        "id": c.id,
                        "author": _user(c.author_account_id),
                        "created": c.created.isoformat() if c.created else None,
                        "updated": c.updated.isoformat() if c.updated else None,
                        "body": comment_body(c).plain,
                    }
                    for c in comments
                ]
            console.print_json(_json.dumps(payload))
            return

        table = Table(show_header=False, box=None)
        table.add_row("[bold]key[/bold]", issue.key)
        table.add_row("[bold]summary[/bold]", issue.summary or "")
        table.add_row("[bold]status[/bold]", issue.status or "")
        table.add_row("[bold]type[/bold]", issue.issuetype or "")
        table.add_row("[bold]assignee[/bold]", format_user(issue.assignee_account_id, names))
        table.add_row("[bold]reporter[/bold]", format_user(issue.reporter_account_id, names))
        table.add_row("[bold]created[/bold]", local_time(issue.created, missing="-"))
        table.add_row("[bold]updated[/bold]", local_time(issue.updated, missing="-"))
        table.add_row("[bold]duedate[/bold]", str(issue.duedate) if issue.duedate else "-")
        table.add_row("[bold]parent[/bold]", issue.parent_key or "-")
        table.add_row("[bold]synced[/bold]", local_time(issue.last_synced_at))
        console.print(table)

        console.print("\n[bold]Description[/bold]")
        console.print(description if description is not None else "[dim]no description[/dim]")

        if links or children:
            console.print("\n[bold]Links[/bold]")
            links_table = Table(show_header=False, box=None)
            for link in links:
                target = targets.get(link.target_key)
                links_table.add_row(
                    link_phrase(link.link_type, link.direction, phrases),
                    link.target_key,
                    (target.summary or "—") if target else "[dim]not synced[/dim]",
                    (target.status or "-") if target else "",
                )
            for child in children:
                links_table.add_row("contains", child.key, child.summary or "—", child.status or "-")
            console.print(links_table)

        if no_comments:
            console.print(f"\n[dim]{plural(comment_count, 'comment')}[/dim]")
        else:
            console.print(f"\n[bold]Comments[/bold] [dim]({comment_count})[/dim]")
            console.print(format_comments(comments, names) if comments else "[dim]no comments[/dim]")
    finally:
        close()


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


@app.command()
def search(
    status: str | None = typer.Option(None, "--status", help="Comma-separated statuses (any of)."),
    project: str | None = typer.Option(None, "--project", help="Comma-separated project keys (any of)."),
    assignee: str | None = typer.Option(
        None, "--assignee", help="Assignee display name (exact, case-insensitive).",
    ),
    sprint: str | None = typer.Option(None, "--sprint", help="Sprint name (exact, case-insensitive)."),
    tag: str | None = typer.Option(None, "--tag", help="Comma-separated local tags (any of)."),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Find cached issues by status, project, assignee, sprint, or tag. Filters combine with AND."""
    import json as _json

    statuses = _split_csv(status)
    projects = _split_csv(project)
    tags = _split_csv(tag)
    assignee = (assignee or "").strip() or None
    sprint = (sprint or "").strip() or None
    if not (statuses or projects or assignee or sprint or tags):
        raise typer.BadParameter(
            "Give at least one of --status, --project, --assignee, --sprint, --tag."
        )

    session, close = _open_session()
    try:
        issues = sync_ops.find_issues(
            session,
            statuses=statuses,
            projects=projects,
            assignee=assignee,
            sprint=sprint,
            tags=tags,
        )
        keys = [i.key for i in issues]
        names = resolve_display_names(session, (i.assignee_account_id for i in issues))
        sprints = sync_ops.sprint_names_for(session, keys)
        tags_by_key = dict(tag_ops.list_all_tagged(session))

        if json_out:
            payload = {
                "issues": [
                    {
                        "key": i.key,
                        "project": i.key.rsplit("-", 1)[0],
                        "summary": i.summary,
                        "status": i.status,
                        "issuetype": i.issuetype,
                        "assignee": (
                            names.get(i.assignee_account_id, i.assignee_account_id)
                            if i.assignee_account_id else None
                        ),
                        "sprints": sprints.get(i.key, []),
                        "tags": tags_by_key.get(i.key, []),
                        "updated": i.updated.isoformat() if i.updated else None,
                    }
                    for i in issues
                ]
            }
            console.print_json(_json.dumps(payload))
            return

        if not issues:
            console.print("[dim]No matching issues.[/dim]")
            return
        table = Table(title=f"Search — {plural(len(issues), 'issue')}")
        table.add_column("key")
        table.add_column("status")
        table.add_column("assignee")
        table.add_column("sprints")
        table.add_column("tags")
        table.add_column("summary")
        for i in issues:
            table.add_row(
                i.key,
                i.status or "-",
                format_user(i.assignee_account_id, names),
                ", ".join(sprints.get(i.key, [])),
                ", ".join(tags_by_key.get(i.key, [])),
                i.summary or "",
            )
        console.print(table)
    finally:
        close()


# Longest `from` / `to` / `body` value `changes --json` prints without `--full`.
# A description edit carries the whole text on both sides (seen up to ~18.5k chars).
CHANGES_TEXT_LIMIT = 500


def _clip(value: str | None, full: bool) -> tuple[str | None, bool]:
    """Cut `value` to CHANGES_TEXT_LIMIT characters unless `full`; report whether it was cut."""
    if full or value is None or len(value) <= CHANGES_TEXT_LIMIT:
        return value, False
    return value[:CHANGES_TEXT_LIMIT], True


def _one_line(value: str | None, width: int = 60) -> str:
    """First line of `value`, cut to `width` characters for a table cell."""
    line = (value or "").strip().splitlines()[0] if (value or "").strip() else ""
    return line if len(line) <= width else line[: width - 1] + "…"


@app.command()
def changes(
    days: int = typer.Option(1, "--days", min=1, help="Look back this many days from now."),
    limit: int = typer.Option(50, "--limit", min=1, help="Show at most this many changes, newest first."),
    status: str | None = typer.Option(None, "--status", help="Comma-separated statuses (any of)."),
    project: str | None = typer.Option(None, "--project", help="Comma-separated project keys (any of)."),
    assignee: str | None = typer.Option(
        None, "--assignee", help="Assignee display name (exact, case-insensitive).",
    ),
    sprint: str | None = typer.Option(None, "--sprint", help="Sprint name (exact, case-insensitive)."),
    tag: str | None = typer.Option(None, "--tag", help="Comma-separated local tags (any of)."),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    full: bool = typer.Option(
        False, "--full", help=f"Print long values whole in JSON (cut at {CHANGES_TEXT_LIMIT} characters by default).",
    ),
    all_fields: bool = typer.Option(
        False, "--all-fields", help="Include the fields hidden by [changes].hide_fields.",
    ),
) -> None:
    """List field changes and new or edited comments from the last N days, newest first. Filters match `search` and are optional."""
    import json as _json
    from datetime import datetime, timedelta, timezone

    until = datetime.now(timezone.utc)
    since = until - timedelta(days=days)
    try:
        hide_fields = [] if all_fields else cfg_mod.load().changes.hide_fields
    except ConfigError:
        # The command reads only the cache; without a config file, use the default list.
        hide_fields = [] if all_fields else cfg_mod.ChangesConfig().hide_fields

    session, close = _open_session()
    try:
        entries = sync_ops.find_changes(
            session,
            since=since,
            limit=limit,
            statuses=_split_csv(status),
            projects=_split_csv(project),
            assignee=(assignee or "").strip() or None,
            sprint=(sprint or "").strip() or None,
            tags=_split_csv(tag),
            hide_fields=hide_fields,
        )
        issues = {
            i.key: i
            for i in session.scalars(
                select(Issue).where(Issue.key.in_({e.issue_key for e in entries}))
            ).all()
        }
        names = resolve_display_names(session, (e.author_account_id for e in entries))

        def _author(account_id: str | None) -> str | None:
            return names.get(account_id, account_id) if account_id else None

        if json_out:
            items = []
            for e in entries:
                issue = issues.get(e.issue_key)
                item = {
                    "kind": e.kind,
                    "key": e.issue_key,
                    "project": e.issue_key.rsplit("-", 1)[0],
                    "summary": issue.summary if issue else None,
                    "status": issue.status if issue else None,
                    "at": e.at.isoformat(),
                    "author": _author(e.author_account_id),
                }
                if e.change is not None:
                    before, cut_before = _clip(e.change.from_string, full)
                    after, cut_after = _clip(e.change.to_string, full)
                    item.update(field=e.change.field, **{"from": before, "to": after})
                    item["truncated"] = cut_before or cut_after
                if e.comment is not None:
                    item["body"], item["truncated"] = _clip(comment_body(e.comment).plain, full)
                items.append(item)
            console.print_json(_json.dumps(
                {"since": since.isoformat(), "until": until.isoformat(), "changes": items}
            ))
            return

        if not entries:
            console.print(
                f"[dim]No changes in the last {plural(days, 'day')}. "
                "Run `tendril sync` to pull recent ones.[/dim]"
            )
            return
        table = Table(title=f"Changes — last {plural(days, 'day')}, {plural(len(entries), 'entry', 'entries')}")
        table.add_column("when")
        table.add_column("key")
        table.add_column("author")
        table.add_column("field")
        table.add_column("change")
        table.add_column("summary")
        for e in entries:
            issue = issues.get(e.issue_key)
            if e.change is not None:
                field = e.change.field
                change = f"{_one_line(e.change.from_string, 30) or '∅'} → {_one_line(e.change.to_string, 30) or '∅'}"
            else:
                field = "comment" if e.kind == "comment" else "comment (edited)"
                change = _one_line(comment_body(e.comment).plain)
            table.add_row(
                local_time(e.at),
                e.issue_key,
                format_user(e.author_account_id, names),
                field,
                change,
                (issue.summary if issue else "") or "",
            )
        console.print(table)
    finally:
        close()


@tag_app.command("add")
def tag_add_cmd(
    key: str = typer.Argument(..., help="JIRA issue key."),
    tags: list[str] = typer.Argument(..., help="One or more tags to add."),
) -> None:
    """Add tags to a cached issue (idempotent). Tags are local — never pushed to JIRA."""
    session, close = _open_session()
    try:
        rows = tag_ops.add_tags(session, key, tags)
        console.print(
            f"[green]{key}[/green] now has {plural(len(rows), 'tag')}: "
            + (", ".join(sorted(r.tag for r in rows)) or "[dim]none[/dim]")
        )
    finally:
        close()


@tag_app.command("remove")
def tag_remove_cmd(
    key: str = typer.Argument(..., help="JIRA issue key."),
    tags: list[str] = typer.Argument(..., help="One or more tags to remove."),
) -> None:
    """Remove tags from a cached issue."""
    session, close = _open_session()
    try:
        n = tag_ops.remove_tags(session, key, tags)
        console.print(f"[green]Removed[/green] {plural(n, 'tag')} from {key}.")
    finally:
        close()


@tag_app.command("set")
def tag_set_cmd(
    key: str = typer.Argument(..., help="JIRA issue key."),
    tags: list[str] = typer.Argument(None, help="Tags to assign. Omit to clear all tags."),
) -> None:
    """Replace the full tag set for an issue. The bulk-write an LLM would use."""
    session, close = _open_session()
    try:
        rows = tag_ops.set_tags(session, key, tags or [])
        if rows:
            console.print(
                f"[green]{key}[/green] tags set to: "
                + ", ".join(sorted(r.tag for r in rows))
            )
        else:
            console.print(f"[green]Cleared[/green] all tags on {key}.")
    finally:
        close()


@tag_app.command("list")
def tag_list_cmd(
    key: str | None = typer.Argument(None, help="Limit to one issue key. Omit to list all tagged issues."),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List tagged issues. `--json` for machine consumption (LLM pipelines)."""
    import json as _json

    session, close = _open_session()
    try:
        if key:
            tags = tag_ops.list_tags_for(session, key)
            if json_out:
                console.print_json(_json.dumps({key: tags}))
                return
            if not tags:
                console.print(f"[dim]{key} has no tags.[/dim]")
                return
            console.print(f"[bold]{key}[/bold]: {', '.join(tags)}")
            return

        pairs = tag_ops.list_all_tagged(session)
        if json_out:
            console.print_json(_json.dumps({k: t for k, t in pairs}))
            return
        if not pairs:
            console.print("[dim]No tagged issues.[/dim]")
            return
        table = Table(title="Tagged issues")
        table.add_column("key")
        table.add_column("tags")
        for k, tags in pairs:
            table.add_row(k, ", ".join(tags))
        console.print(table)
    finally:
        close()


if __name__ == "__main__":
    app()
