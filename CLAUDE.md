# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Tendril is a personal, keyboard-driven JIRA companion: a local SQLite cache mirrors whole JIRA projects, a Textual TUI browses them offline, and a narrow write layer (comment / link / feature-flags / sprint-rollover) pushes back to JIRA. Scope is deliberately personal — it is not a team dashboard.

Python 3.12+, managed with `uv`. Entry point is the `tendril` console script (`tendril.cli:app`).

## Common commands

```sh
uv sync                                     # install deps into .venv
uv run tendril                              # launch the TUI (default when no subcommand)
uv run tendril config init                  # first-time setup (URL, email, API token)
uv run tendril whoami                       # verify auth against JIRA
uv run tendril project sync MMINT           # full project pull (paginated)
uv run tendril project drop MMINT           # purge every cached row for the project (no confirmation)
uv run tendril sync                         # refresh only issues changed since last sync (all synced projects)
uv run tendril sync issue MMINT-42          # single-issue fallback (follows JIRA renames)
uv run tendril show MMINT-42                # print cached issue
uv run tendril search --project=MMINT --status="In Progress" --json  # filter the cache (lists OR, options AND)
uv run tendril changes --days=7 --project=MMINT --json  # field changes + new comments, newest first (--limit 50)
uv run tendril watchlist add MMINT-42       # marker only; never touches JIRA
uv run pytest                               # unit + Textual Pilot smoke tests
uv run pytest tests/test_sync_pipeline.py::test_name  # single test
TENDRIL_LIVE=1 TENDRIL_LIVE_ISSUE=SANDBOX-1 uv run pytest tests/integration  # live tests
```

Config lives at `~/.config/tendril/config.toml` (XDG-respecting). The API token is stored via `keyring` under service `tendril`, keyed by email. The SQLite cache is at `~/.local/share/tendril/tendril.db`. Tests use the `isolated_xdg` fixture to redirect both dirs to `tmp_path`.

## Architecture

Layered, one direction of dependency: `cli.py` / `tui/` → `operations/` and `sync/` → `jira/` + `db/`.

- **`config.py`** — dataclass config + XDG paths + keyring wrapper. Raises `ConfigError` for missing files or locked keychain.
- **`jira/`** — `client.build()` returns an `atlassian.Jira`; `fetch.py` (reads) and `write.py` (writes) speak through `Protocol`s (`JiraLike`, `JiraWriteLike`) so tests can inject `FakeJira`. `dto.py` normalizes raw JIRA payloads into `IssueDTO`. `fetch.search_by_jql` paginates with JIRA Cloud's token-based `enhanced_jql` (`nextPageToken` + `isLast`), not the deprecated `startAt/total`.
- **`db/`** — SQLAlchemy 2 declarative models (`Issue`, `IssueLink`, `Comment`, `IssueChange`, `User`, `WatchlistEntry`, `ProjectSyncState`, `Sprint`, `IssueSprint`, `IssueTag`, `LinkType`, `RolloverAttempt`, `RolloverLog`). `engine.build_engine()` sets SQLite WAL + `synchronous=NORMAL` so the background sync worker doesn't block the UI thread. `schema.init_schema()` runs `alembic upgrade head` against the passed engine (URL is handed to `env.py` via the `TENDRIL_DB_URL` env var). Migrations live in `src/tendril/migrations/versions/`; `alembic.ini` at repo root points there so `uv run alembic ...` from the shell works too.
- **`sync/pipeline.py`** — `upsert_issue()` writes the Issue + related User rows + comments, and **replaces links and sprint join rows wholesale** (JIRA doesn't tell us about deleted links or sprint changes, so diffing is unsafe). Sprint metadata rows are upserted so state changes propagate to every issue in the sprint.
- **`sync/commands.py`** — the higher-level ops: `sync_issue`, `sync_project`, `drop_project`, `incremental_sync`, plus watchlist add/remove/list. Incremental sync only touches projects that have a `ProjectSyncState` row (i.e. `project sync` has run for them at least once) and uses a 5-minute safety buffer on the `updated >=` clause. `drop_project` purges cache rows for a project (issues, comments, changelog rows, links, sprint join rows, sync state); it leaves user data (watchlist, tags), shared sprint metadata, and rollover history alone.
- **`sync/rollover.py`** — cache-local helpers for the sprint-rollover screen. Predicts the next sprint's name from the per-board `sprint_pattern`, resolves it against the cached `Sprint` rows, and computes source / projected-target Story-Point totals (split per status bucket and per configured skill). Pure read-only; no JIRA I/O.
- **`operations/ops.py`** — the single write layer. Every write is `jira write → sync_issue(refetch)`. **No local mutation bypasses JIRA**; the cache stays honest by re-reading after every push. Sprint rollover lives here as two functions: `start_rollover` seeds/refreshes the `RolloverAttempt` row, `execute_rollover` runs the four ordered steps (move → close source → start target → log) with per-step commits so a failure can be resumed.
- **`tui/`** — Textual `App`, screens (`watchlist`, `issue_detail`, `sprint_rollover`), modals (comment / link / flags / add / project / rollover-picker / rollover-preview / rollover-reduction). All JIRA I/O in the TUI goes through `TendrilApp.run_worker(..., thread=True)` and marshals results back with `call_from_thread`. The Jira client is built lazily so the empty-cache first run doesn't hit the keyring.

> [!info] Database schema is present in `.claude/docs/database.md`

## Querying the cache as JSON

Prefer these over raw SQLite queries. All read the local cache only; run `tendril sync` first if freshness matters.

| Command | Output | Use it for |
|---|---|---|
| `tendril show KEY --json [--no-comments]` | One object: `key`, `project`, `summary`, `status`, `issuetype`, `assignee`, `reporter`, `parent`, dates, `description`, `links[]` (`key`, `type`, `direction`, `phrase`, `summary`, `status`, `cached`), `children[]` (`key`, `summary`, `status`), `comment_count`, `comments[]` | Full detail on one issue; list an epic's or parent's children with their status; walk links |
| `tendril search [--status] [--project] [--assignee] [--sprint] [--tag] --json` | `{"issues": [...]}`, each with `key`, `project`, `summary`, `status`, `issuetype`, `assignee`, `sprints[]`, `tags[]`, `updated` | Filter across the cache. `--status`, `--project`, `--tag` take comma-separated values (any of: `--status="Draft,Ready for Acc"`); repeating the option keeps only the last value. `--assignee` and `--sprint` take one exact, case-insensitive name. Different options AND |
| `tendril changes [--days N] [--limit N] [search filters] [--full] [--all-fields] --json` | `{"since", "until", "changes": [...]}`, newest first; each has `kind` (`field` \| `comment` \| `comment_edit`), `key`, `project`, `summary`, `status`, `at`, `author`, `truncated`, plus `field`/`from`/`to` or `body` | What changed recently. Filters match `search` but are optional and read the issue's current state. `from`/`to`/`body` stop at 500 chars (`truncated: true`) unless `--full`; for a whole description prefer `show KEY --json`. `[changes].hide_fields` (default: Rank and time tracking) is skipped with `--all-fields`. History comes from the 40 newest changelog entries JIRA embeds per sync, accumulated over syncs |
| `tendril tag list [KEY] --json` | `{"KEY": ["tag", ...]}` for every tagged issue, or just `KEY` | Read local tags; confirm a `tag add` / `tag set` landed |

There is no parent filter on `search`: to act on an epic's children, read `children` from `show EPIC --json`, then loop over the keys with `tag add KEY TAG` (one key per call) or pass them to `watchlist add`, which takes several keys.

## Invariants worth respecting

- **Sync fills the cache; the watchlist is a marker on top.** Adding a watchlist key never fetches — if the key isn't cached, the CLI/TUI tells the user to `sync issue KEY`.
- **Whole-project sync is the intended path.** `sync issue KEY` exists as a fallback and to handle single-issue refresh after writes.
- **JIRA rename resilience** lives in `sync_issue`: when `dto.key != requested_key`, the watchlist entry migrates from old to new key before the upsert.
- **Links and sprint join rows get replaced, not diffed** (see `_replace_links`, `_replace_sprints`). Comments are upserted by JIRA comment id; sprint metadata rows are upserted by JIRA sprint id. Changelog rows (`issue_change`) are **insert-only** by `(history_id, seq)`: each fetch embeds only the newest histories, so a missing history is not a deleted one.
- **Every write refetches** the touched issue via `sync_issue`. Preserve this when adding new operations.
- **Feature flags** and **sprints** are configured per-instance: `[fields].feature_flags = "customfield_XXXXX"` and `[fields].sprint = "customfield_YYYYY"` in `config.toml`. Feature flags assume a labels-type custom field (plain `list[str]` payload); the `f` binding is a no-op without this. The sprint watchlist (`Shift+S` in the TUI) lists every cached issue in an active sprint — nothing else gates it. `cfg.jira.account_id` is populated by `tendril whoami` but not yet consumed anywhere.
- **Sprint rollover** (`Shift+R` in the TUI, `docs/rollover.md`) needs `[fields].story_points`, optionally `[fields].skills`, and `[rollover].statuses` / `[skills].totals` for the projected totals. Per-project sprint-name regex sits under `[boards.<PROJECT>].sprint_pattern` with named groups `prefix` and `number`; validated at config load. **Tendril never creates sprints** — a missing next sprint refuses the flow with a clear message. **SP reductions are local-only** — they shape the projected right-panel totals and never write back to JIRA. **Ordered writes are resumable, not reversible**: `RolloverAttempt` records `completed_step` between each of the four steps; a partial attempt is surfaced on re-entry and resumed via `Shift+R`. Preserve this pattern when adding new multi-step JIRA writes.
- **Schema changes go through Alembic.** Add a revision under `src/tendril/migrations/versions/`; `init_schema` runs `alembic upgrade head` on every startup, so a new revision applies on next launch.
- **`cli.json` must stay in lockstep with the CLI.** Whenever a `tendril` command or parameter is added, renamed, removed, or its description changes, update `cli.json` in the same commit. It is the machine-readable manifest of the CLI surface and drifts silently if forgotten.
- **Feedback is content-free and palette-only, plus a one-time crash offer** (`docs/feedback.md`). `FeedbackContext` in `feedback.py` is the allowlist of everything that may reach the public GitHub repo: class names, action names (never params), booleans, exception type plus sanitized frames (never messages or absolute paths). Adding a field means updating the pinned set in `tests/test_feedback.py`. The only user-initiated entry point is the "Send feedback…" command-palette hit; do not add a key binding, an `action_*` method or a CLI command for it. The one other entry point is automatic: `TendrilApp._handle_exception` (private Textual API, pinned by `tests/test_crash.py`) writes `crash.log` (full traceback, local only) and `crash-report.json` (sanitized `FeedbackContext`) to the data dir; the next start offers the report once via `crash.take_pending()`, which deletes it before the modal shows.

## Testing notes

- `tests/conftest.py` provides `FakeJira` (fixture-backed, speaks the `enhanced_jql` token-pagination contract and a tiny JQL subset: `key in (...)`, `project = "X"`, `updated >= "..."` captured-but-ignored) plus `isolated_xdg` and a fresh SQLite `session` per test.
- Textual smoke tests use `Pilot` (async — `asyncio_mode = "auto"` in `pyproject.toml`).
- Live tests in `tests/integration/` are gated on `TENDRIL_LIVE=1` and hit the real configured JIRA. Default to read-only.
