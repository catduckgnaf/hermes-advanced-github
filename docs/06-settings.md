# Settings

Stored under `plugins.entries.advanced-github.settings`, except the pop-ups, which live in the Desktop page's own storage. The token and `GITEA_TOKEN` are secrets in the profile's `.env`, never in `config.yaml`.

The **Settings** button in the page header opens Back, Save and Cancel. Pop-ups are staged there and written only by Save. Cancel discards them. Back asks before dropping unsaved edits. The token and the table below are shown read only; **Edit in Settings** opens Hermes' own form (Settings → Plugins → Advanced GitHub). `hermes plugins config advanced-github` opens that form from a terminal.

`own_repo_review`, `outside_repo_review` and `merge_method` treat anything outside the listed choices as the default. `card_updates` is on only for `auto`, and only while Advanced Inbox is enabled in that profile; anything else is off. A number outside its range is clamped. A value that is not a number uses the default.

| Key | Default | Meaning |
| --- | --- | --- |
| `token` | unset | Secret. The profile's `GITHUB_TOKEN`. Classic token with `notifications` and `repo`. Fine-grained tokens and GitHub App tokens cannot read notifications. |
| `gitea_api_url` | empty | Optional HTTPS API base. Empty disables Gitea. See [Gitea](04-gitea.md). |
| `gitea_web_url` | empty | HTTPS web root for links, not the API URL. Empty disables Gitea. |
| `gitea_token` | unset | Secret. `GITEA_TOKEN` in this profile. The source is on only when both URLs and this token are set. |
| `poll_seconds` | `60` | How often to ask GitHub, from 60 to 3600. The wait is also never shorter than GitHub's `X-Poll-Interval`. |
| `max_threads` | `100` | Newest notification threads mirrored. Clamped to 50 through 1000. |
| `shared_mirror` | `false` | `true` keeps the mirror, `origins.db` and `runs.db` under the root home, shared only with profiles that also set it. Anything else, including the string `yes`, stays per profile. |
| `ignored_repositories` | empty | `owner/repo`, comma or space separated, case insensitive. Hidden from this profile's inbox, pull request lists and counts. Empty shows everything. GitHub is not changed. |
| `read_cleanup_max_age_days` | `0` | `0` disables age cleanup. Otherwise, already-read mirror rows older than this many days are dropped, up to 3650. Local only. Unread rows stay. A boolean or a decimal is treated as off. |
| `read_cleanup_max_items` | `0` | `0` disables count cleanup. Otherwise at most this many of the newest read rows are kept, up to 10000. If both limits are set, exceeding either one drops the row. A boolean or a decimal is treated as off. |
| `review_account` | empty | Default reviewer login. Never a credential. Empty means this profile's own login is the only configured choice. A login that is not a valid GitHub login is ignored. |
| `review_accounts` | empty | More reviewer logins, comma or space separated. At most 8, including the default. Shown under **Review as…**. |
| `review_profile` | `coding` | Profile a Review request is sent to. An invalid profile id falls back to `coding`. |
| `fallback_profile` | `coding` | Where Work on comments goes when no session is recorded, and the profile named on **Open N in one chat**. |
| `own_repo_review` | `post` | Review buttons on repositories you own: `post`, `local` or `both`. |
| `outside_repo_review` | `post` | Review buttons on every other repository. Same three choices. |
| `card_updates` | `auto` | `auto` or `off`. See [Kanban cards](05-kanban.md). |
| `merge_method` | `squash` | `squash`, `merge` or `rebase`. Used by Merge and by automatic merge. |
| `auto_repos` | empty | Off until a repository is listed. See [Merge and automation](03-merge.md). |
| `auto_paused` | empty | `owner/repo` pauses every step. `owner/repo:step` pauses one. |
| `auto_review_released` | empty | Repositories whose scheduled review you have switched off. `own-review` runs only for these. |
| `auto_work_rounds` | `3` | Most automatic Work on comments sends per pull request, from 1 to 10. |

Pop-ups are not in that table. They default to Important, and the Advanced Inbox overlap defaults to Auto. Both are on the same settings screen. See [The inbox](01-inbox.md#pop-ups).

## Commands

| Command | What it does |
| --- | --- |
| `hermes advanced-github poll` | Poll GitHub now. Ignores the interval. Prints the result; exit 1 on failure. |
| `hermes advanced-github list [--all]` | Unread notifications from the mirror. `--all` adds read ones. |
| `hermes advanced-github status` | Login, unread of total, last good poll, interval in seconds, last error. |
| `hermes advanced-github link` | With no arguments, list links (`pull request`, card, board, pending count). |
| `hermes advanced-github link owner/repo#N <card> [--board <board>]` | Link or move a link. The card must exist. What is on the pull request now is the baseline. |

## Where the files are

Under `<profile home>/plugin-data/advanced-github/`, or the root home when `shared_mirror` is true:

| File | Holds |
| --- | --- |
| `github.db` | The mirror, hidden pull requests, poll bookkeeping, and a 16-character SHA-256 mark of each token so a changed token is noticed. Safe to delete. That forgets local state, including hides. |
| `origins.db` | Which session opened a pull request, double-click guards, and the automation ledger (kept 30 days). Deleting it only means Work on comments uses `fallback_profile`. |
| `runs.db` | Background runs (finished ones kept 7 days) and local-review chats (90 days). No prompt and no token. |

`cards.db` is always under the root home. Deleting it drops Kanban links only.

The full list of network calls, hooks and core modules is under Disclosure in the [README](../README.md).

## See also

[The inbox](01-inbox.md), [Reviews and comments](02-reviews.md), [Merge and automation](03-merge.md), [Gitea](04-gitea.md), [Kanban cards](05-kanban.md).
