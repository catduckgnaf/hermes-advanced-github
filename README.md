![advanced-github](assets/catalog-banner.png)

# Advanced GitHub

Your GitHub notification inbox, the open pull requests you are waiting on, and optional notifications and Actions runs from a self-hosted Gitea, on one page in Hermes Desktop. It sits in the sidebar as **Advanced Git** with the unread count. The page is at `/advanced-github`, under Advanced Inbox when that is installed, and the header names the account in use.

The GitHub bell turned out to be a second inbox nobody checks. This puts it on the page I already have open.

![The GitHub page in Hermes Desktop](assets/screenshot.png)

*Sample data, rendered by `tools/make_screenshot.py`; no real account.*

The long reference lives in [docs/](docs/01-inbox.md) and on the [docs site](https://catduckgnaf.github.io/hermes-advanced-docs/advanced-github/). Released behavior is in [CHANGELOG.md](CHANGELOG.md).

## Install

Needs Hermes Agent and Hermes Desktop 1.0.0 or newer.

1. On the machine that runs the gateway:

   ```bash
   hermes plugins install advanced-github --enable
   ```

   That installs the commit reviewed for the [Hermes plugin catalog](https://github.com/NousResearch/hermes-agent/tree/main/plugin-catalog), which can be older than this repository. To follow this repository instead: `hermes plugins install catduckgnaf/hermes-advanced-github --enable`.

   A gateway that serves several profiles loads each profile's plugins from that profile's `plugins.enabled`. Enable it in every profile you point Desktop at: `hermes -p <profile> plugins enable advanced-github`, after linking or installing it there. Each profile keeps its own mirror unless `shared_mirror` is on. See [Settings](docs/06-settings.md).

2. Set `GITHUB_TOKEN` for each profile that shows the page: `hermes config set GITHUB_TOKEN` (or `hermes -p <profile> config set GITHUB_TOKEN`), or the plugin's secret field in Desktop. Use a classic token with `notifications` and `repo`. Fine-grained tokens and GitHub App tokens cannot read notifications. Profiles do not share the root profile's token.

3. Restart the gateway once. The backend (`dashboard/plugin_api.py`) mounts only at start-up.

4. When Desktop runs on a different machine than the gateway, install the page there too: **Hermes Market → Plugins → Install from Git**, enter `catduckgnaf/hermes-advanced-github`, keep the Desktop target checked, then switch it on under **Plugins**. It ships switched off.

**Advanced Git** then appears in the sidebar.

Update the agent half with `hermes plugins update advanced-github` and restart the gateway. Desktop has no Update button for a page installed from Git: run **Install from Git** again with the same repository and check **force reinstall**. The page reloads by itself.

## How you use it

**Inbox.** Unread and All, then All, Comments, Issues, PRs CI failing, PRs CI green and PRs waiting. Filter to one repository; the choice is remembered on this computer. Open, Mark read, Done and Unsubscribe change the inbox on github.com. Pop-ups default to Important. Auto hides them while Advanced Inbox is on, unless the app cannot say whether it is on; then they still show. [The inbox](docs/01-inbox.md#pop-ups).

**Pull requests.** PRs waiting is three lists: yours that still need a maintainer's review, open pull requests other people opened in your repositories, and reviews asked of you. Hide is local. It does not close, mute or change anything on GitHub or Gitea. [The inbox](docs/01-inbox.md#pull-requests-waiting).

**Review and merge.** A row can post a review in the background, review in a chat, work on comments, or merge. **Review locally** is an instruction to the agent, not a technical block: the chat is an ordinary session, and Hermes cannot take that session's GitHub write access away. [Reviews and comments](docs/02-reviews.md). [Merge and automation](docs/03-merge.md).

**Gitea, if you want it.** Set both HTTPS URLs and `GITEA_TOKEN`. Empty URLs leave it off, and GitHub keeps working when Gitea does not answer. [Gitea](docs/04-gitea.md).

## Settings most people change

On the page: **Settings** (Back, Save, Cancel) holds the pop-ups and the two review-button choices. **Edit in Settings** opens Hermes' form for the token and the rest (Settings → Plugins → Advanced GitHub). `hermes plugins config advanced-github` is the same form from a terminal.

| What | Default |
| --- | --- |
| Pop-ups | Important. Off, or everything, are the other choices. Auto hides them while Advanced Inbox is on, unless the app cannot say so. |
| Review on your repositories (`own_repo_review`) | `post` (background review that posts). `local` or `both`. |
| Review on other repositories (`outside_repo_review`) | `post`. On a repository you do not own, the posting button asks you to confirm, and **Review locally** is listed first when both are on. |
| Who reviews (`review_account`, `review_profile`) | Empty uses this profile's own login. Reviews go to the `coding` profile unless you name another. |
| Repositories to hide (`ignored_repositories`) | Empty. `owner/repo`, comma or space separated, case insensitive. Nothing is changed on GitHub. |
| Gitea | Off until `gitea_api_url`, `gitea_web_url` and `GITEA_TOKEN` are all set. |

Every key, default and limit is in [Settings](docs/06-settings.md). Kanban comments on linked pull requests are [their own page](docs/05-kanban.md) (`card_updates` defaults to `auto`).

## Commands

| Command | What it does |
| --- | --- |
| `hermes advanced-github poll` | Poll now. Ignores the interval. Prints the result and exits 1 when the poll failed. |
| `hermes advanced-github list [--all]` | Unread rows from the mirror. `--all` includes read ones. A Gitea row is prefixed with its source. |
| `hermes advanced-github status` | Login, unread count, how many rows the mirror holds, last good poll, the interval, and the last error. |
| `hermes advanced-github link owner/repo#N <card> [--board <board>]` | Link that pull request to a Kanban card, or move the link. What is on the pull request now is the baseline. With no arguments, list the links. |

## Requirements

Hermes Agent and Hermes Desktop 1.0.0 or newer (`requires_hermes: >=1.0.0`).

Background Review and Work on comments also need Desktop's `host.requestProfile` and `host.profileRoutes`, and a gateway that lists `durable-admission-v1` in `runtime.describe`. Without that, the run is marked failed and nothing is sent. There is no fallback that types into the open chat.

## Disclosure

- **GitHub network:** `api.github.com` only: `GET /notifications`, `GET /user`, `POST /graphql` (read-only queries); `GET /repos/<repo>/pulls/<n>` when you use Review, Review locally, Work on comments or Merge (is it still open, and at which commit); `GET /repos/<repo>/issues/<n>/comments`, `/pulls/<n>/reviews` and `/pulls/<n>/comments` when you expand a row's comments; `GET /repos/<repo>/pulls/comments/<id>` when you post a reply to an inline comment (is it on this pull request, and which comment started its thread); and, only when you press a button, `POST /repos/<repo>/issues/<n>/comments` or `POST /repos/<repo>/pulls/<n>/comments/<id>/replies` with the reply you typed, `PATCH`/`DELETE /notifications/threads/<id>`, `PUT /notifications/threads/<id>/subscription`, `PUT /repos/<repo>/notifications` for Mark all read (once per repository with unread items), and `PUT /repos/<repo>/pulls/<n>/merge` for a confirmed Merge. Automation, when you list a repository, is in [Merge and automation](docs/03-merge.md). The Merge gate also reads the pull request's head, CI, review decision, threads and merge state with one more read-only GraphQL query. Same-origin API redirects are followed; cross-origin redirects are refused so the GitHub token is never sent to another origin. Nothing else, no telemetry, no model calls.
- **Optional Gitea network:** only when a self-hosted Gitea source is configured, read-only `GET /notifications` and `GET /user/actions/runs` (one page, `limit=100`, each) and `GET /user` (once, to show which account the token belongs to) go to its configured API URL; Mark read, Done and Mark all read send `PATCH /notifications/threads/<id>` for each notification concerned. Gitea has no Done, so Done also keeps the item out of this inbox (a row in `github.db`) until it has something new: a notification that is unread again, or a run that finished again; Actions runs are marked read and done in this inbox only. Gitea API credentials stay scoped to that HTTPS origin; links use the separately configured HTTPS web URL. While a Gitea pull request is hidden, and only then, the poll also sends read-only `GET /repos/<repo>/pulls/<n>`, `.../issues/<n>/comments`, `.../pulls/<n>/reviews`, `.../pulls/<n>/reviews/<id>/comments` (when a review's inline comment count changes) and `.../commits/<sha>/status`, for at most 10 hidden pull requests per poll; review and status lists are read up to 10 pages of 50; Gitea returns the two comment lists whole.
- **Credentials:** the active profile's `GITHUB_TOKEN` (the `token` secret in the plugin's `config_schema`), read with `agent.secret_scope.get_secret`. Never read from a file or another tool's login, never written anywhere. Optional Gitea credentials use the same profile-scoped secret store as `GITEA_TOKEN`.
- **Files written:** `<profile home>/plugin-data/advanced-github/github.db` (+ `-wal`/`-shm`), resolved through `get_hermes_home()` on every call; under the root home instead only for a profile that sets `shared_mirror: true`. It holds the mirrored threads, pull request state, the pull requests you hid with what was seen of each (logins and times, review decision, CI) and poll bookkeeping, including each account's login with a short one-way mark of its token (16 hex characters of a SHA-256) so a changed token is noticed and the account looked up again. It is a cache; deleting it is safe and only forgets what you hid and the other local state. Also `<profile home>/plugin-data/advanced-github/origins.db` and `runs.db`: session origins and background run records are private to the active profile by default; `shared_mirror: true` opts into the root-home stores with other opting-in profiles. `origins.db` holds for each pull request a session opened the repository, number, session id, conversation id and profile name, plus recent requests (to ignore double clicks; for a reply, a short one-way mark of its text). No command, output, token or text. `cards.db`, always under the root home because the Kanban board is shared by every profile, holds for each linked pull request its card, board and profile, the ids, logins, states and times of its activity, and events not delivered yet. Deleting `origins.db` only means Work on comments uses the fallback profile.
- **Backend:** `GET /api/plugins/advanced-github/items`, `GET /comments` (a row's recent comments, read from GitHub when you expand it), `POST /reply` (posts the reply you typed, as the login the page showed), `POST /act`, `POST /pr-visibility` (hide or unhide, local only), `POST /read-all`, `POST /refresh`, `GET /settings` (read only: the profile's settings and whether its token is set), `POST /run-start` (plans, opens the one run for the head and returns the prompt and target), `POST /run-report`, `POST /run-cancel` and `GET /runs` (the run's state), `POST /open-items` (builds the prompt for selected items from the local mirror; sends nothing), `POST /local-review` and `POST /local-review-record` (plan and remember a local review chat; neither writes to GitHub), `POST /review-plan` and `POST /agent-plan` (plan only, kept for 1.0.0 callers: they return a prompt and a target, and post nothing), `POST /merge-check` (read only) and `POST /merge` (needs `confirmed: true` and the exact head), inside Hermes' authenticated dashboard mount. After a change it broadcasts `plugin.advanced-github.changed` to connected Desktop windows (no payload).
- **Automation (only for listed repositories):** from the same `on_kanban_dispatch_tick` hook, at most once a minute per mirror, it reads each listed repository's open pull requests with read-only GraphQL queries, a page at a time until every one is read (up to 1,000 per repository; past that the page and the last pass's error say how many were read, and nothing queued for an unread pull request is dropped), and for `merge` may call `PUT /repos/<repo>/pulls/<n>/merge` after the live gate. The page adds `POST /auto-next`, `POST /auto-verify`, `POST /auto-run` and `POST /auto-ack` (hand over, re-check, open the run for and settle the due review and work sends; nothing is posted to GitHub by them). A claimed send's head is read from GitHub when it is handed over and again by the page just before it sends; a moved head or closed pull request settles it as skipped, and a read that fails leaves it queued, so nothing is sent for a head that was not confirmed current. `origins.db` also holds one ledger row per repository, pull request, head and step (state, attempts, a short reason, a queued prompt and target; no token, command or output), kept 30 days.
- **Hooks:** two. `on_kanban_dispatch_tick` (at most every 30 s per mirror): settings, the paths of the mirror and `origins.db`, and the token are resolved in the hook's profile scope, then the poll runs in a background thread with only those values. `post_tool_call`: reads a finished tool call's name, command and result in memory to spot a successful `gh pr create`, and stores only the ids described above, with the card and board of a Kanban worker (`HERMES_KANBAN_TASK`, `HERMES_KANBAN_BOARD`).
- **Desktop page (`desktop/plugin.js`):** imports only `@hermes/plugin-sdk`, `react` and `react/jsx-runtime`; talks only to its own backend through `ctx.rest`; opens links with `ctx.os.openExternal`; starts Review and Work on comments in the background through the gateway's session API (`host.profileRoutes`, `host.requestProfile`, `host.retainProfile`), without opening a chat or using the composer; opens a finished run with `host.openSession` when you choose Open result; for Review locally creates a visible session, opens it with `host.openSession` and submits the backend's prompt with `host.composer.submit`; for Open N in one chat creates a visible session, opens it and puts the backend's prompt in its composer as a draft with `host.composer.setDraft`, without sending it; may read the window's own gateway connection (`host.getGateway`) for the capability check described above; saves the two review choices with the gateway's `plugins.manage` settings call when you press Save; asks for confirmation with the SDK's `ConfirmDialog` before Merge; registers one page, one sidebar row, one palette command and one settings page; the open page refetches its list every 30 seconds; the sidebar unread count and pop-ups are checked once a minute; keeps its view choices and the pop-up settings in `ctx.storage`; reads `host.pluginDecisions` (read only) to see whether Advanced Inbox is on.
- **Kanban (with `card_updates: auto` and Advanced Inbox enabled):** one read-only GraphQL query per linked pull request, and more only to read back a burst of reviews or comments; reads the linked card and its comments, and Advanced Kanban's `plugin-data/advanced-kanban/waits.json`; writes comments as `advanced-github` on the linked card. It changes nothing else on the board.
- **Commands run:** one. For a finished card it runs the profile's own `plugins/advanced-inbox/inbox_spool.py notify` with this Python, `--route inbox`, and an environment of only `HERMES_HOME` (and `ADVANCED_INBOX_DIR` when set), no token.
- **Core modules used:** `hermes_cli.kanban_db` and `hermes_cli.kanban_db_connect` (linked cards only), `hermes_constants` (`get_hermes_home`, `get_default_hermes_root`), `hermes_cli.config` (`load_config_readonly`), `agent.secret_scope.get_secret` and `hermes_cli.plugin_events.broadcast_plugin_event`. One private import: `ledger.py` uses `persistence_assembly.open_persistence_reader`, read-only, to look up in the run's profile store how an admitted background run ended (status, outcome, session and request ids). If it is missing or fails, the run stays open until the six-hour rule.

## Uninstall

`hermes plugins disable advanced-github`, switch its Desktop half off under Plugins, and delete `plugin-data/advanced-github/` in each profile home (and the root home if you used `shared_mirror`).

## License

MIT
