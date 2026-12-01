# tendril

A keyboard-driven JIRA companion. A local SQLite cache mirrors whole JIRA projects; a Textual TUI browses them offline; a small set of write operations (comment, link, feature-flags) lets you push back without leaving the terminal. Local **tags** surface related issues as you browse — the coworker's "logos need light/dark alternatives" issue pops up as a card when you open the PO's "add logo to layout" ticket, ready to link in one keystroke.

Deliberately narrow: this is a personal tool, not a team dashboard.

## Install

```sh
uv tool install tendril-jira        # or: pipx install tendril-jira
tendril config init                 # walks through URL, email, API token
tendril whoami                      # verifies auth
```

Both installers put `tendril` on your `PATH`. Config lives at `~/.config/tendril/config.toml`; the API token in the OS keyring; the cache at `~/.local/share/tendril/tendril.db`. See [docs/config.md](docs/config.md) for token rotation, manual TOML editing, and per-instance settings.

For a throwaway trial without installing, `uvx tendril-jira config init` works too — but the config, keyring entry, and cache still persist on disk between runs.

## First sync

```sh
tendril project sync MMINT   # pulls every issue in MMINT into the cache (paginated)
tendril show MMINT-42        # prints an issue from the cache
tendril sync                 # from then on, refreshes only what changed (all synced projects)
tendril sync link-types      # caches the instance's issue-link types (Blocks, Relates, …)
tendril project drop MMINT   # purge every cached row for MMINT (no confirmation)
```

Run `sync link-types` at least once so the link modal in the TUI can offer a real chooser instead of a free-text field. Re-run only when your JIRA admin adds or renames a link type.

See [docs/sync.md](docs/sync.md) for `sync issue` (single-issue fallback), the rename-migration behavior, and the intended workflow in detail.

## Search

Filter the cache offline. Every option is optional, but give at least one.

```sh
tendril search --project=MMINT --status="In Progress,In Review"
tendril search --assignee="Jane Doe" --sprint="MMINT Sprint 12"
tendril search --tag=logo,branding --json
```

- `--status`, `--project`, `--tag` take a comma-separated list; an issue matches if it has **any** of the values.
- `--assignee` (display name) and `--sprint` (sprint name, any state) take one value.
- Different options combine with **AND**. All matching is exact but case-insensitive.
- `--json` prints `{"issues": [{"key", "project", "summary", "status", "issuetype", "assignee", "sprints", "tags", "updated"}, …]}`.

## Changes

What changed recently, newest first: one entry per changed field (from JIRA's changelog), one per new comment, and one per comment edited in the window. Reads the cache only, so run `tendril sync` first.

```sh
tendril changes                              # last day, 50 entries
tendril changes --days=7 --project=MMINT --limit=100
tendril changes --days=3 --assignee="Jane Doe" --json
```

- `--days N` (default 1) looks back N days from now; `--limit N` (default 50) caps the entries across both kinds.
- Takes the same filters as `search`, all optional. They match the issue's **current** state: `--status=Done` lists changes on issues that are Done now.
- `--json` prints `{"since", "until", "changes": [{"kind", "key", "project", "summary", "status", "at", "author", "truncated", …}]}`. `kind` is `field`, `comment` or `comment_edit`. Field entries add `field`, `from`, `to`; comment entries add `body`.
- In JSON, `from`, `to` and `body` stop at 500 characters and set `truncated: true`; a description edit otherwise carries the whole text twice. `--full` prints them whole.
- Rank moves and time tracking are hidden by default (`[changes].hide_fields`, see [docs/config.md](docs/config.md)). `--all-fields` shows them for one run.
- A `comment_edit` shows the comment's current text: the cache keeps no earlier version. JIRA embeds only an issue's most recent comments in a sync, so edits to older comments can be missed.
- JIRA embeds only the 40 newest histories per issue in a sync. Tendril keeps every history it has seen, so the record grows with each sync, but history older than that window at your first `project sync` is not fetched.

## Watchlist

A marker layer on top of the cache — adding a key never touches JIRA. Watchlisted rows show a `★` marker in the TUI overview and render in the accent color.

See [docs/watchlist.md](docs/watchlist.md) for `watchlist add`, `remove`, `list`, and the TUI shortcuts.

## TUI

Run with no subcommand:

```sh
tendril
```

Four screens plus a global search.

**Overview** — a table of every cached issue, with a `★` column marking watchlisted rows.

| key | binding                                      |
|-----|----------------------------------------------|
| a   | add issue key to watchlist                   |
| d   | drop watchlist marker on highlighted row     |
| w   | toggle watchlist-only filter                 |
| o   | toggle open-only filter (hides done statuses)|
| p   | filter by project: cycle a short list or search in a picker |
| s   | run incremental sync                         |
| r   | reload from cache                            |
| ↵   | open issue detail                            |
| q   | quit                                         |

The project filter uses cached project prefixes independently of the other
filters. With up to five projects, `p` cycles through the sorted prefixes and
back to all projects. Above five, it opens a searchable picker with the current
selection highlighted and an **All projects** option. Enter selects; Esc leaves
the filter unchanged. Configure the switch in `config.toml`:

```toml
[overview]
project_picker_threshold = 5
```

The picker opens when the number of cached projects exceeds this non-negative
integer. Set it to `0` to always use the picker when there are cached projects.
An empty cache remains a no-op. Existing configs default to `5`.

**Issue detail** — metadata plus tabs (Description, Comments, Links, Flags) on the left, a **Surfaces** panel on the right (7:3 split).

| key | binding                                       |
|-----|-----------------------------------------------|
| o   | open this issue in the browser (or the highlighted row when the Links tab is active); use `p` then `o` to open the parent |
| r   | refetch this issue from JIRA                  |
| c   | add a comment (ctrl+s in the modal to submit) |
| l   | link this issue to another key (chooser + ctrl+s to submit) |
| x   | remove the highlighted link (Links tab only)  |
| f   | edit the feature-flags custom field           |
| t   | edit local tags on this issue                 |
| s   | focus the Surfaces panel                      |
| p   | open this issue's parent                      |
| ↵   | (on a surface card) open the link modal       |
| esc | back                                          |

**Sprint watchlist** — every cached issue that sits in an active sprint. Populated dynamically from the cache; no manual add. Needs `[fields].sprint = "customfield_XXXXX"` in `config.toml` so the sync layer pulls the sprint customfield.

| key | binding                                    |
|-----|--------------------------------------------|
| s   | run incremental sync                       |
| r   | reload from cache                          |
| ↵   | open issue detail                          |
| esc | back to the previous screen                |

**Sprint rollover** — two-panel view for moving an active sprint's carry-over into the next one, then closing the source and starting the target. Pick a source sprint, tune the selection and per-issue SP reductions, preview, confirm. Needs `[fields].story_points`, `[rollover].statuses`, and (for a non-default naming scheme) `[boards.<PROJECT>].sprint_pattern`.

| key     | binding                                            |
|---------|----------------------------------------------------|
| space   | toggle selection on the source row                 |
| a       | reselect all rollover-status issues                |
| n       | clear selection                                    |
| e       | set / clear SP reduction on the cursor row         |
| c       | open the preview modal                             |
| s       | run incremental sync                               |
| shift+r | resume a partial rollover                          |
| esc     | back to the previous screen                        |

See [docs/rollover.md](docs/rollover.md) for the full config, the four ordered write steps, and failure recovery.

**Global** — works from any screen:

| key     | binding                                                |
|---------|--------------------------------------------------------|
| /       | search cached issues by key, tag, or summary (`#tag` narrows to tags only) |
| shift+s | open the sprint watchlist                              |
| shift+r | open the sprint rollover picker                        |
| ctrl+p  | command palette (`Sync project…` + one per synced project) |

## Tags

Free-form labels on cached issues (`logo`, `branding`, `deal-placement`, …). A local layer on top of the cache — never pushed to JIRA.

Every tagged issue with a shared tag surfaces automatically as a card on the right-hand Surfaces panel when you open a related issue. No opt-in marker, no rule files — tag overlap is the trigger. Press `↵` on a card to link the two issues.

See [docs/tags.md](docs/tags.md) for the full CLI (`tag add/remove/set/list`), the `--json` output shape for LLM pipelines, and the TUI shortcuts.

## Feature flags

The `f` binding in the TUI is only useful once you set the custom-field id for feature flags:

```toml
[fields]
feature_flags = "customfield_10457"
```

The field is assumed to be a JIRA labels-type custom field (payload shape `["flag_a", "flag_b"]`). Empty submit clears all flags. Full config layout: [docs/config.md](docs/config.md).

## Design notes

- **Sync fills the cache; the watchlist and tags sit on top.** Separate tables, each opt-in.
- **Every write refetches the touched issue.** No local mutation bypasses JIRA — the cache stays honest. Tags are local-only and never touch JIRA.
- **Whole-project sync only.** Per-issue single fetches exist (`sync issue KEY`) but are a fallback; the intended workflow is `project sync KEY` once, then `tendril sync` from there. `project drop KEY` reverses the first step.
- **JIRA rename resilience.** If JIRA has moved an issue to another project, `sync issue OLDKEY` follows the redirect, cache is upserted under the new key, and any watchlist entry for the old key is migrated.
- **Alembic runs on startup.** `init_schema` calls `alembic upgrade head` against the SQLite cache; every schema change is a migration in `src/tendril/migrations/versions/`.

## Contributing

Setup, tests, layout, and the release rite live in [CONTRIBUTING.md](CONTRIBUTING.md).
