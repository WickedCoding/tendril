# Feedback

Open the command palette (`ctrl+p`) and pick **Send feedback…**. This is the only way in: there is no key binding and no CLI command.

Tendril shows a preview of the context it will add. Press `b` for a bug report or `i` for an idea. Tendril then opens a prefilled "new issue" page on [github.com/WickedCoding/tendril](https://github.com/WickedCoding/tendril) in your browser. Nothing is sent until you submit that page yourself, under your own GitHub account.

The repository is public. Do not type issue keys, names, customer data or JIRA URLs into the title or description.

## What Tendril adds

Tendril adds only the fields below. The set is fixed in `FeedbackContext` (`src/tendril/feedback.py`) and pinned by `tests/test_feedback.py`.

| Field | Example | Notes |
|---|---|---|
| tendril, python, os | `1.7.1`, `3.12.11`, `Darwin 27.2.0` | |
| terminal | `120x40` | Columns × rows |
| screens | `WatchlistScreen > IssueDetailScreen` | Screen class names only |
| focused | `DataTable` | Widget class name only, no id |
| recent actions | `open IssueDetailScreen`, `IssueDetailScreen.add_comment` | Last 10 screen opens/closes and tendril's own screen actions. Scrolling, cursor moves, Textual built-ins and the feedback preview itself are left out. Action parameters (such as issue keys) are dropped |
| config | `fields.sprint: yes` | Bug reports only. Whether optional settings are set. Never field ids, names or counts |
| last error | `requests.exceptions.HTTPError` plus frames such as `tendril/operations/ops.py:42 in add_comment` | Type and code locations of the last failed background job. Never the message. Paths outside tendril, installed packages and the standard library show as `<external>` |

## What Tendril never adds

- Anything from the cache: issue keys, summaries, descriptions, comments, people, sprint or board names, statuses
- Your JIRA URL, email or account id
- Exception messages
- Absolute file paths, including your home directory

## Example

```
tendril: 1.7.1
python: 3.12.11
os: Darwin 27.2.0
terminal: 80x24
screens: WatchlistScreen > SprintWatchlistScreen
focused: DataTable
recent actions:
  - open WatchlistScreen
  - TendrilApp.open_sprint_watchlist
  - open SprintWatchlistScreen
  - SprintWatchlistScreen.toggle_mine_filter
config:
  fields.feature_flags: no
  fields.sprint: no
  fields.story_points: no
  fields.skills: no
  skills.totals customised: no
  rollover.statuses customised: no
  boards: no
last error: json.decoder.JSONDecodeError
  <external>:17 in main
  <stdlib>/json/__init__.py:346 in loads
  <stdlib>/json/decoder.py:338 in decode
```

## After a crash

When the TUI crashes, Tendril writes two files to its data directory (`~/.local/share/tendril/`):

| File | Content | Leaves your machine? |
|---|---|---|
| `crash.log` | The full traceback, including the exception message | No. Read it yourself, or paste the parts you choose |
| `crash-report.json` | The same context as above, with `crash:` instead of `last error:` | Only through the GitHub page you submit |

The next start shows **Tendril crashed last time** with a preview of the report. Press `b` to open a prefilled bug issue, titled `[bug] crash in <Screen>:`, or `esc` to skip. Tendril deletes `crash-report.json` before it shows the offer, so you see it once per crash, whatever you pick. `crash.log` stays until the next crash overwrites it.

Crashes before the TUI starts, such as a broken config file, print to the shell as usual and are not recorded.

## Limits

- Labels come from the issue templates `.github/ISSUE_TEMPLATE/feedback-bug.md` (`bug`) and `feedback-idea.md` (`enhancement`), so they apply for everyone. GitHub uses a template only after it is on the default branch.
