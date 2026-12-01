# Changelog

All notable changes to Tendril will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.7.4] - 2026-12-01

### Added
- Crash reports: when the TUI crashes, tendril writes `crash.log` (the full traceback, which stays on your machine) and a content-free crash report next to the cache. The next start offers once to open a prefilled GitHub bug issue from that report; skipping it also clears it. The report holds the same allowlisted context as **Send feedback…**, with the crash type and code locations instead of the last background error. See `docs/feedback.md`.

## [1.7.3] - 2026-12-01

### Added
- `tendril changes` lists what changed in the cache over the last `--days N` (default 1), newest first: one entry per changed field from JIRA's changelog, one per new comment, and one per comment edited in the window. It takes the same filters as `tendril search` (`--status`, `--project`, `--assignee`, `--sprint`, `--tag`), all optional and matched against the issue's current state. `--limit` (default 50) caps the entries. `--json` emits `{"since", "until", "changes": [...]}` with `kind`, key, project, summary, status, time, author and `field`/`from`/`to` or `body` for LLM pipelines. In JSON, long values stop at 500 characters with `truncated: true`; `--full` prints them whole.
- `[changes].hide_fields` in `config.toml` lists changelog fields `tendril changes` hides, by default Rank and time tracking (`Rank`, `timespent`, `WorklogId`, `WorklogTimeSpent`, `RemoteWorkItemLink`). `--all-fields` shows them for one run.

### Changed
- Every sync now stores the issue's JIRA changelog in the new `issue_change` table (migration `0007`). JIRA sends only the 40 newest history entries per issue, so tendril keeps every entry it has seen and the history grows with each sync. Run `tendril project sync KEY` once per project to fill it; history older than those 40 entries at that first sync is not fetched. `tendril project drop` also removes a project's changelog rows.

## [1.7.2] - 2026-11-10

### Added
- Feedback: **Send feedback…** in the command palette shows a preview of a content-free report and opens a prefilled GitHub issue in the browser. The report holds only versions, terminal size, screen and widget class names, recent action names, config shape as yes/no, and the type and code locations of the last background error. It never includes JIRA data, URLs, names, exception messages or absolute paths. See `docs/feedback.md`.

### Fixed
- Treat project keys literally in `tendril project drop`, so SQL wildcard characters cannot match unrelated cached projects.

## [1.7.1] - 2026-11-10

### Fixed
- Sprint rollover ranks issues through the Agile REST endpoint supported by the configured Jira client, avoiding the missing `rank_issues` method error ([#11](https://github.com/WickedCoding/tendril/issues/11)).

## [1.7.0] - 2026-10-22

### Added
- Update check: once a day tendril asks pypi.org for the latest `tendril-jira` release and records it in `~/.config/tendril/version-check.toml`. When a newer version exists, the TUI shows a popup on launch and every non-`--json` command prints a yellow notice as its first line. `TENDRIL_NO_VERSION_CHECK=1` turns it off ([#12](https://github.com/WickedCoding/tendril/issues/12)).
- Overview: `p` cycles through cached project prefixes and back to all projects, or opens a searchable picker above `[overview].project_picker_threshold` (default 5; 0 always uses the picker for a non-empty cache). The picker highlights the current selection, offers All projects, and cancels with Esc. The status line shows the selected project, and it composes with watchlist/open/mine filters ([#2](https://github.com/WickedCoding/tendril/issues/2)).
- Issue detail: `o` opens the current issue in the default browser, or the highlighted linked/child issue when the Links tab is active. Use `p` then `o` to open the parent. URLs use the configured JIRA base URL, including any context path ([#3](https://github.com/WickedCoding/tendril/issues/3)).

### Changed
- `tendril show KEY` prints the issue's comments (author, time, rendered body; oldest first) instead of only their count. `--json` adds a `comments` array (`id`, `author`, `created`, `updated`, `body` as plain text) next to `comment_count`. `--no-comments` restores the count-only output ([#13](https://github.com/WickedCoding/tendril/issues/13)).

### Fixed
- `watchlist add` reports the total persisted watchlist size, including previously stored entries and duplicate input keys ([#6](https://github.com/WickedCoding/tendril/issues/6)).

## [1.6.0] - 2026-10-05

### Added
- `tendril --version` prints the installed version.

### Changed
- `tendril show KEY` prints the description (wrapped to the terminal) and every linked issue with its phrase, summary and status, plus child issues. Assignee and reporter show display names instead of account IDs. `--json` emits the same data (description as plain text, `links`, `children`, `comment_count`) for LLM pipelines.
- Sprint rollover screen: `s` runs an incremental sync from JIRA and replaces `r` (reload from cache). Your selection and target ordering survive the sync.

### Fixed
- Refreshing an issue (`r` in the TUI, `tendril sync issue KEY`) and the refetch after every write (comment, link, flags, rollover) used JIRA's v2 API, which returns descriptions and comments as wiki markup. The issue then lost its formatting: tables and images showed as raw markup and every numbered item as `1.`. Single-issue fetches now use API v3 and get the same ADF as the project sync. Issues already affected recover on their next refresh, or all at once with `tendril project sync KEY`.
- ADF task lists in descriptions render one item per line as `☑` (done) or `☐` (to do), with nested task lists indented. They used to collapse into a single line with the state dropped.
- Info, note, warning, error and success panels in descriptions render as a coloured `│` bar with the panel's icon, keeping their content and styling. They used to show as `[panel skipped]`, so their content was lost in the TUI and in `tendril show` (including `--json`).
- Expand sections in descriptions render as `▾ Title` with the body indented underneath. The title used to vanish and the body's paragraphs and list items ran together into one line.
- Images and attached files in descriptions render as a placeholder with the filename and size, e.g. `[image: image-20260813-085514.png, 930×589]` or `[file: spec.pdf]`. They used to vanish without a trace. Open the issue in JIRA to see the image itself.
- Comments in the TUI render like descriptions: paragraphs, lists, panels, task lists, code, bold and links. They used to be flattened to one run-on line at sync time. Migration `0006` restores the structure for existing comments from the stored JIRA payload on next launch. Older comments beyond the ~20 JIRA embeds in an issue keep the flat text until `tendril sync issue KEY`.
- Status lozenges render as `[TEXT]` and date nodes as `YYYY-MM-DD`. Both used to vanish from the middle of a sentence.

## [1.5.0] - 2026-09-28

### Added
- `tendril search` filters the local cache offline by `--status`, `--project`, `--tag` (comma-separated lists, any value matches), `--assignee` (display name) and `--sprint` (sprint name, any state). Different options combine with AND; matching is exact but case-insensitive. At least one filter is required. `--json` emits `{"issues": [...]}` with key, project, summary, status, type, assignee, sprints, tags and updated time for LLM pipelines.
- `tendril project drop KEY...` purges every cached row for one or more projects: issues, comments, links, sprint join rows and the project's sync state. Watchlist entries, local tags, shared sprint metadata and rollover history stay. Runs with no confirmation.

### Changed
- Project-level commands now live under a `project` group: `tendril sync project KEY...` is now `tendril project sync KEY...`.
- Bare `tendril sync` is now the incremental refresh: it refetches issues changed since the last sync across every project you've synced. The `sync` group keeps only `sync issue` and `sync link-types`. TUI hints that named the old commands follow the new names.

### Removed
- `tendril sync project` and `tendril sync incremental`. Use `tendril project sync` and bare `tendril sync` instead.

### Fixed
- Issue and comment `created`/`updated` timestamps are now stored as UTC. The offset JIRA sends (`+0100`/`+0200`) used to be dropped, so the cache held wall-clock time that shifted by an hour across DST and could order issues edited around the switch incorrectly. Migration `0005` converts existing rows from the stored JIRA payload on next launch. Comments older than the 20 JIRA includes in an issue payload can't be converted this way; `tendril sync issue KEY` corrects them. The CLI and TUI render every timestamp in your local timezone.

## [1.4.1] - 2026-09-15

### Changed
- Sprint rollover target panel is now interactive: `PgUp`/`PgDn` on a focused row swaps it with its neighbour, letting you shape the exact order the target sprint will have after rollover. Arrows / `Home` / `End` keep native navigation; selection toggles still belong to the source panel. On confirm, a new `rank_issues` step pushes the panel's final order to JIRA via chunked `PUT /rest/agile/1.0/issue/rank` calls (bulk endpoint, chained for sprints of >50 issues) so JIRA's display order matches the preview. Persisted on `RolloverAttempt.target_order_keys` (migration `0004`) so a resume ranks identically to the first attempt.

## [1.4.0] - 2026-09-15

### Added
- Sprint rollover (`Shift+R` in the TUI): pick an active source sprint, review a two-panel view of source vs. projected next sprint, tune the carry-over selection and per-issue SP reductions, preview the full projected roster, and commit. On confirm, four ordered JIRA writes run — move issues → close source → start target → log — with per-step state persisted to a `rollover_attempt` row so failures can be resumed via `Shift+R` from the last successful step. Success appends a local `rollover_log` entry and a transient toast.
- Story Points and skill labels are now first-class columns on the `issue` row (`[fields].story_points` and `[fields].skills` in `config.toml`), backfilled on next sync.
- New config surfaces to drive the rollover screen: `[rollover].statuses` (preselected carry-over statuses), `[skills].totals` (per-skill roll-ups), and `[boards.<PROJECT>].sprint_pattern` (regex with named groups `prefix` and `number` for predicting the next sprint's name).

## [1.3.0] - 2026-09-01

### Added
- Command palette (`Ctrl+P`) now offers per-column sort entries for the active table — watchlist, sprint watchlist, and issue-detail Links tab. Each column exposes ascending and descending entries; the choice survives reloads and syncs.

### Removed
- The `alert` marker and its CLI (`tendril alert add/remove/list`) are gone. The Surfaces panel now fires on any shared tag by default — every tagged issue is effectively an "alert." The `A` binding on the Issue Detail screen is retired, and the `issue_alert` table is dropped by migration `0002`.

## [1.2.3] - 2026-08-26

### Added
- `watchlist add` accepts `--tag/-t` (repeatable) to apply tags to each added key.
- `watchlist list` shows a `tags` column alongside the existing note column.

## [1.2.2] - 2026-08-19

### Added
- `sync project` and `sync issue` now accept multiple keys in one invocation.
- Sprint watchlist shows the assignee column, matching the main watchlist.
- Surface-card modal shows a shortened description alongside the title.

### Changed
- Watchlist add/remove is cursor-driven and now works from the sprint watchlist too — no need to switch views to (un)watch an issue you're looking at.

## [1.2.1] - 2026-08-18

### Added
- TUI theme selection is persisted across sessions.
- PyPI publishing runs from GitHub Actions via a trusted publisher (OIDC), so releases no longer need a local API token.

### Changed
- Watchlist polish: footer key order, add-modal prefill from the current cursor, and better modal sizing.

## [1.2.0] - 2026-08-18

### Added
- Sprint watchlist (`Shift+S`): every cached issue in an active sprint, no configuration beyond the `[fields].sprint` custom-field id.
- `m` filter across the watchlist, sprint watchlist, and Links tab — narrows to "assignee = me" using the account id stored by `tendril whoami`.

### Changed
- User columns render display names instead of raw JIRA account ids.
- Watchlist columns rebalanced so summaries no longer get squeezed on narrow terminals.
- Schema management moved to Alembic — `init_schema` runs `alembic upgrade head` on every startup, so new revisions apply on the next launch.

## [1.1.0] - 2026-08-18

### Added
- JIRA link types are cached locally, and their configured phrases ("blocks", "is blocked by", …) are used across the Links tab and the link-write path instead of raw type names.
- Global search matches on local tags; the `#tag` prefix narrows the search to tags only.

### Changed
- README points at the installed `tendril` command; contributor / development setup moved to `CONTRIBUTING.md`.

## [1.0.0] - 2026-08-18

First public release on PyPI as `tendril-jira`.

### Added
- Local SQLite cache mirroring whole JIRA projects, with token-paginated `enhanced_jql` search and incremental refresh via `sync incremental`.
- Watchlist as a local marker on top of the cache — `watchlist add/remove/list` never touches JIRA, and rename-resilient `sync issue` migrates keys when JIRA renames an issue.
- Textual TUI over the cache: watchlist screen, issue detail with Links tab (including child issues, parent navigation, and status column), and command palette entry for project sync.
- Narrow write layer: comment, link, and feature-flags modals. Every write refetches the touched issue via `sync_issue` so the cache stays honest.
- Global `/` search modal that jumps to any cached issue by key or summary.
- "All issues" overview with watchlist and open-only filters.
- Local tags and alerts on issues, exposed via a Surfaces panel in issue detail.
- JIRA descriptions rendered with basic styling instead of a flat text dump; project sync caches descriptions so the styled render works offline.
- Keyring-backed API token storage (service `tendril`, keyed by email), XDG-respecting config at `~/.config/tendril/config.toml`, and a live-integration test scaffold gated on `TENDRIL_LIVE=1`.
- CLI reference split into `docs/` per command group; README trimmed to short pitches with links.
- SPDX metadata and project URLs; distribution renamed to `tendril-jira` (import name remains `tendril`).
