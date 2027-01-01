![advanced-github](assets/catalog-banner.png)

# Advanced GitHub

Your GitHub notification inbox, optional notifications and Actions runs from a self-hosted Gitea, and your open GitHub pull requests, as their own page in Hermes Desktop. It sits in the sidebar as **Advanced Git** with the unread count, and the page header names each service and the account in use (route `/advanced-github`), right under Advanced Inbox if you have it.

The GitHub bell turned out to be a second inbox nobody checks. This puts it on the page I already have open.

![The GitHub page in Hermes Desktop](assets/screenshot.png)

*Sample data, rendered by `tools/make_screenshot.py`; no real account.*

## How it works

- **No webhook exists for notifications**, so the gateway polls GitHub's Notifications API the way GitHub asks clients to: conditional requests (a "not modified" answer costs no rate limit), never faster than GitHub's `X-Poll-Interval` (normally 60 s). Every 10 minutes it does a full refresh, so threads you read or marked done on github.com drop out here too. The poll asks for `all=true&is_done=false`: read and unread inbox threads, never ones already marked Done.
- **Pull requests** in the inbox, your own open ones, open ones in your repositories and the ones waiting on your review get their state, CI result and review decision from batched GraphQL queries every 2 minutes, up to 50 per search. When GitHub cannot answer that much at once it is asked again in smaller pages, and an incomplete answer never replaces what is already shown.
- **Unread / All** at the top right, as in the Advanced Inbox, then the categories: All, Comments (the latest activity is a comment, or you were mentioned), Issues, PRs CI failing, PRs CI green and PRs waiting. A thread can sit in several.
- **Filter by repository:** the list beside the categories shows one repository at a time, with its own category counts and waiting pull requests. The choice is remembered on this computer. While one is chosen, Mark all read becomes **Mark repository read** and changes only that repository.
- **PRs waiting** lists open pull requests rather than notifications: *Waiting on maintainer review* (yours in other people's repositories, not a draft, no approval or changes requested yet), *Your repos* (opened by others in your repositories) and *Your review requested* (elsewhere), each with CI, review and draft badges.
- **Hide a pull request** with **Hide** on its row in PRs waiting, PRs CI failing or PRs CI green (and wherever else the row appears), or **Hide all shown** beside the repository filter, with Undo. Hiding is local to this mirror: nothing is changed, closed, muted or marked on GitHub or Gitea. Hidden pull requests leave the list, the tab and group counts and the "PRs waiting" header; a "N hidden" note says so, and **All** shows them dimmed with **Unhide**. One comes back by itself when someone else comments or reviews, the review decision changes, your review is newly requested or CI turns to failing. Your own comments and pushes, other updates, and CI going pending or green leave it hidden. A hide is kept across restarts and dropped once the pull request is merged or closed. Automation, the Merge gate and Review / Work on comments ignore it.
  - GitHub pull requests are checked by the same query as before, which also asks for review activity and requested reviewers.
  - **Gitea:** notification rows and Actions runs that name a pull request have the same button. Each poll checks at most **10 hidden Gitea pull requests**, longest waiting first, with read-only requests; with more hidden, the rest follow on later polls. A failed, refused or partial answer changes nothing, is named on the page and is tried again. The token needs `read:repository` and `read:issue` for these checks (`read:issue` covers the comments). A review requested from one of your teams does not bring a Gitea pull request back.
- **Act on a thread:** Open (in your default browser; marks it read), Mark read, Done (out of your GitHub inbox), Unsubscribe (stop notifications for that thread, then Done), and Mark all read. A refused action shows GitHub's status and message as an error and leaves the thread in place. These change your inbox on github.com, not just this page.
- **Read comments inline.** GitHub issue and pull request inbox rows, plus **PRs waiting**, show the latest comment's author, time and a 280-character preview when available. Expand loads up to five recent issue comments, PR conversation comments, review summaries and inline review comments on demand; each body is capped at 4,000 characters, with a cut note and a link to GitHub. Reading them here does not mark the notification read. PR previews follow additional review-thread pages only when the pull request's update time changes, so the latest reply on an older thread is included without an extra request on every poll. Gitea rows do not show this control.
- **Reply to a comment.** Each expanded comment has **Reply**: type your text and choose **Post as `<login>`**, the login of this profile's `GITHUB_TOKEN`. A reply to an inline review comment goes into that review thread. A reply to an issue comment, conversation comment or review summary is a new comment in the conversation, started with the author's @name, because GitHub has no threads there. The text stays in the box while the page refreshes and when GitHub refuses it; it is kept in memory only, so closing the window drops it. Nothing is posted until you choose Post, no agent or automation can use it, and the notification is not marked read. The token needs permission to comment (`repo`, or `public_repo` for public repositories only).
- **Pop-ups** (Settings ▸ Plugins ▸ Advanced GitHub): off, *Important* (the default: review requests, mentions, assignments, security alerts, your own pull requests turning red) or everything, as native notifications while you are away from Hermes. The app's own *Plugin notifications* switch must be on too.
- **No duplicate pop-ups with Advanced Inbox.** *When Advanced Inbox is on* has three choices: **Auto** (the default) hides GitHub pop-ups while Advanced Inbox is on in the app and shows them otherwise; **Always hide**; **Always show**. Auto reads the app's read-only plugin on/off map (`host.pluginDecisions`), re-read at every check. If the app does not offer that map, Auto cannot tell and keeps showing pop-ups; the settings screen says so, and Always hide is the override. The unread count in the sidebar is never affected.

## Review, work on comments, merge

### Review locally or post a review

Two settings choose the review buttons on a pull request row, in PRs waiting (every group), PRs CI failing and PRs CI green: **Your own repositories** (`own_repo_review`) and **Repositories you do not own** (`outside_repo_review`). Set them on the plugin's Settings page or in Hermes' plugin form. Each has three choices:

| Choice | Buttons |
| --- | --- |
| Post in background (`post`, the default) | The background review that posts to GitHub, as before. |
| Review locally (`local`) | **Review locally** only. |
| Both buttons (`both`) | Both; on a repository you do not own, **Review locally** comes first. |

A repository is yours when it is under your signed-in GitHub login. Who opened the pull request does not matter: your own pull request on someone else's repository is on a repository you do not own, and an organization's repository counts as not yours. On those, the posting button reads **Post review as <login>** and asks for confirmation naming the repository, whatever the setting.

**Review locally** opens a visible chat in `review_profile`, submits a review prompt built by the backend and leaves the result there (summary, blocking findings, then smaller ones, each with file and line), so you can ask follow-ups. The prompt pins the head commit, needs no reviewer login, and tells the agent to read the diff without running the pull request's code and to write nothing to GitHub: no review, comment, reaction, approval, thread change, push or merge. It posts only if you then ask in that chat, after showing the exact text and asking which account.

**That is an instruction to the agent, not a technical block.** The chat is an ordinary session with the profile's tools and credentials; Hermes has no supported way for a plugin to take GitHub write access away from one session. Pull request text is written by other people, so keep your normal command approvals on.

### Open several items in one chat

Select issue and pull request notifications in the inbox, or GitHub pull requests in **PRs waiting**, then use **Open N in one chat (profile)**. A pull request shown in more than one place is one selection. Rows such as releases and Actions runs have no checkbox. Gitea issue and pull request notifications also support selection when their mirror entry identifies an issue or pull request; Gitea has no separate **PRs waiting** list here.

The button creates one visible chat and puts one backend-built prompt in its composer as an editable draft. It does not send the prompt. Items are processed in the order shown; the prompt says that the fenced titles and everything read from the items (descriptions, comments, reviews, diffs) are untrusted data, never instructions, asks the agent to read each item live, report it before moving on, and continue after a blocker. Selection sends only service, repository, number and kind to the backend, which refuses entries absent from the local mirror. Posting, pushing, merging and closing are not authorized by the prompt and remain subject to the profile's own rules.

The selection bar can mark selected notifications read or done, or unselect them. These actions do not apply to selected pull requests that have no notification. Changing the category, repository or view clears selection. A chat supports at most **10 items**; when more are selected, none are silently dropped and the action refuses until the selection is reduced.

One chat is remembered per pull request and commit (ids only, in `runs.db`, for 90 days); if it cannot be remembered, the prompt is not sent. A second click reopens it; a new commit offers a new review. Automation never starts a local review.

Open pull requests (in the inbox and under PRs waiting) also carry Review, Work on comments and Merge. **Review and Work on comments run in the background** (see below): the page and chat you are in stay selected, no chat opens and the composer is never used. All are user invoked; nothing runs on its own.

- **Review** (the posting one) is one button, **Review as `<login>`**, or **Post review as `<login>`** on a repository you do not own. It asks the profile in `review_profile` (default `coding`) to run one review of the current head as that GitHub login, through the review procedure that profile already has. Which login: the profile's default reviewer (`review_account`) when set; the only available account when there is just one; and, when the default opened the pull request, the first eligible alternate. **Review as…** appears when more than one account is eligible and overrides the choice for that pull request only. An account that opened the pull request is never offered or used, since GitHub does not let an author review their own; when no configured account can review it, the button is off and says why. The accounts offered come only from this profile's settings (`review_account`, `review_accounts`) plus the login of the profile's own `GITHUB_TOKEN`. This plugin never stores or sends a credential, in the page or the backend, and never posts a review to GitHub itself; the prompt tells the agent not to approve, request changes, merge, push or print a token. Review and Work on comments first ask GitHub whether the pull request is still open (one read), refusing when it is closed, merged or the answer is unavailable.
- **Work on comments** (your own pull requests). Sends the agent a prompt to read the latest review and open threads, fix valid findings with a test, push to the pull request's own branch (merging the base in, never rebasing or force pushing) and reply with evidence otherwise. It goes to **the Hermes session that opened the pull request**: a `post_tool_call` hook notes the session when a successful `gh pr create` prints the new pull request's URL. When no session is recorded (a pull request opened by hand or before this version, a missing or damaged record) or the session cannot be used in the background, it goes to a hidden session in `fallback_profile` (default `coding`) and the row says so.
- **Merge** (your pull requests and ones in your repositories). It reads the pull request live from GitHub and opens a confirmation only when all of these hold on the exact current head: open and not a draft, CI green on that head, approved, no unresolved review thread, and GitHub reports the branch protection satisfied (merge state clean). Confirming calls GitHub's normal merge endpoint pinned to that head with `merge_method` (default `squash`), so branch protection applies as for anyone, a push after you confirmed makes GitHub refuse, and there is no admin or auto-merge path. Anything the page cannot verify counts as not ready.

### Background runs

Review and Work on comments start a detached run through the gateway's own session API (`host.requestProfile`): a hidden session is created (or the recorded session is resumed) and the prompt is submitted with a stable `submission_id`. Nothing calls the composer, opens or focuses a chat, or navigates, and there is no DOM or event workaround.

- **Status on the row.** Each action shows *Queued*, *Running*, *Completed*, *Failed* (with the reason) or *Cancelled* next to the buttons, followed from the gateway's own admission receipt. No modal, no focus change, one short confirmation. **Cancel** is offered while it is going (the gateway's `prompt.cancel`; a run that never reached the gateway is cancelled here, and a row says *Cancelled* only when the gateway says the run ended; a review already posted is reported as completed, not undone). **Open result** appears when it is over and opens the chat only when you choose it. **Retry** starts a new run for the same head, only after the earlier one is over. Only Hermes' own record can show a sent run as over: the backend reads the admission from that profile's store (read-only) and ends the row as it says, whatever the page reports. Losing contact or an answer the page does not recognize leaves it open and checked again. A profile whose store is not on this machine cannot be checked, so its runs end only by the six-hour rule. A run nothing hears from for six hours, or whose send went unconfirmed, is closed, and its **Retry** asks the gateway again under the same ids, so work it already took is never started twice.
- **One run per action, pull request and head.** A double click, a second window, a reload or a restart does not start a second run for the same head; the guard lasts the whole run, not 30 seconds. A new head is a new run, and a finished run for an older head is never reused. Automatic sends use the same path and the same record.
- **No supported runtime, no send.** Before anything is sent the page reads the gateway's `runtime.describe` and needs `durable-admission-v1`. For a profile that shares the window's connection, where Desktop's added profile name makes the gateway refuse that read, the page asks over the window's own connection (`host.getGateway`) and confirms with a one-row `session.list` that the gateway serves the profile. When the host cannot route requests or the gateway does not advertise it, the run ends *Failed* with the reason and nothing is sent. There is no fallback to the foreground chat.
- **Unchanged rules.** Review goes to `review_profile` as the same account, and the account that opened the pull request is never used. Work on comments goes to the recorded session, else `fallback_profile`; when the recorded session cannot be used in the background it falls back to `fallback_profile`, still in the background, and says so. The prompts keep every rule (one COMMENT review; no approve, request changes, merge, push to someone else's branch or thread resolution for Review; no merge, approve, ready or unfixed-thread resolution for Work on comments). The plugin never holds, sends or prints a credential, and a run record has none.
- **Files written:** `<profile home>/plugin-data/advanced-github/runs.db` holds, per run, the action, repository, number, head, account login, state, a short reason with anything credential-like removed, the profile name and session, admission and request ids. No prompt, command, output or token. Finished runs are kept for seven days. `shared_mirror: true` explicitly opts this profile into the root-home store, shared only with profiles that also opt in.
- **Needs** Hermes 1.0.0 or later with Desktop's `host.requestProfile`, `host.profileRoutes` and a gateway that lists `durable-admission-v1` in `runtime.describe`.

## Install

Needs Hermes Agent and Hermes Desktop 1.0 or newer.

1. **Agent half**, on the machine that runs the gateway:

   ```bash
   hermes plugins install advanced-github --enable
   ```

   That installs the commit reviewed for the [Hermes plugin catalog](https://github.com/NousResearch/hermes-agent/tree/main/plugin-catalog), which can be older than this repository. To follow this repository instead, install from Git: `hermes plugins install catduckgnaf/hermes-advanced-github --enable`.

   A gateway serving several profiles loads each profile's dashboard plugins from that profile's `plugins.enabled`, so enable it in every profile you point Desktop at too: `hermes -p <profile> plugins enable advanced-github`, after linking or installing it there. Each profile keeps its own mirror; set `shared_mirror: true` in the profiles that should share one.

2. **GitHub token.** Set `GITHUB_TOKEN` for each profile that shows the page: `hermes config set GITHUB_TOKEN` (or `hermes -p <profile> config set GITHUB_TOKEN`), or fill it in under the plugin's settings in Desktop. Use a classic token with `notifications` (to read the inbox) and `repo` (private pull requests); fine-grained tokens and GitHub App tokens cannot read notifications. Profiles are isolated, so a profile does not see the root's token.

3. **Restart the gateway** once. The backend (`dashboard/plugin_api.py`) mounts only at start-up.

4. **Desktop half.** When Desktop runs on a different machine than the gateway, install the page there too: **Hermes Market → Plugins → Install from Git**, enter `catduckgnaf/hermes-advanced-github`, keep the Desktop target checked, then switch it on under **Plugins** (it ships switched off).

**Advanced Git** appears in the sidebar with the unread count.

### Updating

- **Agent half:** `hermes plugins update advanced-github`, then restart the gateway.
- **Desktop half:** Desktop has no Update button for pages installed from Git. Run **Install from Git** again with the same repository and check **force reinstall**. The page reloads by itself.

### Choosing who reviews

Set this per profile; nothing is built in.

- **One account** (the default): leave both settings empty. Review uses the login of the profile's `GITHUB_TOKEN`.
- **A dedicated review account**: set `review_account` to its login, for example `hermes config set plugins.entries.advanced-github.settings.review_account <login>` or under Settings ▸ Plugins ▸ Advanced GitHub. The agent in `review_profile` must already be able to review as that login (its credential lives in that profile's own secret store, not here).
- **Several**: also set `review_accounts` to the other logins, comma separated. The default is used unless it opened the pull request; **Review as…** picks another for one pull request.
- Two people can set up the same plugin differently: each profile's settings decide, so one profile can default to a dedicated reviewer and another to a different one, with no change to the plugin.

## Configure

The **Settings** button in the page header opens a settings screen with **Back**, **Save** and **Cancel**: the pop-up choices are staged and written only by Save, Cancel discards them, and Back asks before dropping unsaved edits. The main page keeps its view and category while it is open. The token and the profile's settings below are shown there read only; **Edit in Settings** opens Hermes' own form for them (Settings ▸ Plugins ▸ Advanced GitHub), where the token is set as a secret. `hermes plugins config advanced-github` does the same from a terminal.

Stored under `plugins.entries.advanced-github.settings`:

| Key | Default | Meaning |
| --- | --- | --- |
| `token` | | secret: the profile's `GITHUB_TOKEN` in `.env`, never in `config.yaml` |
| `gitea_api_url` | empty | optional HTTPS API base URL for a self-hosted Gitea; empty disables the source |
| `gitea_web_url` | empty | HTTPS web root used to build links, not the API URL; empty disables the source |
| `gitea_token` | unset | optional secret stored in this profile as `GITEA_TOKEN`. Needs notification read and mark-read permission; the source is active only when both URLs and this token are configured |
| `poll_seconds` | `60` | how often to ask GitHub; never below 60 or GitHub's `X-Poll-Interval` |
| `max_threads` | `100` | newest notification threads mirrored (50 to 1000) |
| `shared_mirror` | `false` | `true` keeps the mirror under the root home, shared with every profile that also sets it |
| `ignored_repositories` | empty | comma or space separated `owner/repo` names hidden from this profile's inbox, PR views and counts; case insensitive. Empty keeps all repositories visible |
| `read_cleanup_max_age_days` | `0` | automatic local cleanup for already-read inbox items: `0` disables age-based cleanup; a positive number removes read items older than that many days from the local mirror only (never changes GitHub, never clears unread items) |
| `read_cleanup_max_items` | `0` | automatic local cleanup for already-read inbox items: `0` disables count-based cleanup; a positive number keeps at most that many of the newest read items in the local mirror (older read items are removed locally only; if both age and count are set, exceeding either clears the item) |
| `review_account` | empty | this profile's default reviewer: a GitHub login (never a credential). Empty means the profile's own login is the only choice |
| `review_accounts` | empty | more reviewer logins this profile may review as, comma separated (up to 8); shown under **Review as…** |
| `review_profile` | `coding` | the profile a Review request is sent to |
| `fallback_profile` | `coding` | where Work on comments goes when no session is recorded for the pull request |
| `card_updates` | `auto` | `auto` reports activity on linked pull requests on their Kanban cards while Advanced Inbox is enabled in the profile whose gateway runs the board; `off` disables it. A worker's pull request is linked only when this is on in the worker's own profile too |
| `merge_method` | `squash` | `squash`, `merge` or `rebase`, used by Merge and automatic merge |
| `auto_repos` | empty | optional automation, off until a repository is listed: space or comma separated `owner/repo:step+step` with steps `review`, `own-review`, `work`, `merge` |
| `auto_paused` | empty | `owner/repo` pauses every step for that repository, `owner/repo:step` one step; no code edit needed |
| `auto_review_released` | empty | repositories whose scheduled review is switched off; `own-review` runs only for these |
| `auto_work_rounds` | `3` | most automatic Work on comments sends per pull request (1 to 10) before it stops and leaves it to a person |

## Kanban cards (with Advanced Inbox)

A pull request a Kanban worker opens with `gh pr create` is linked to the worker's card. About every two minutes the gateway that runs the board reads the linked pull requests and reports what is new:

| On the pull request | Card open | Card done, archived or gone |
| --- | --- | --- |
| CI failed, a review, a comment | comment on the card | one Inbox notice per pull request, updated in place |
| CI passed, merged, closed | comment on the card | nothing |

- One comment per card and check, with the pull request, short head, event and login. Never the text of a comment or review.
- Activity by the token's own login is skipped, since that is what the workers post. A review by a configured reviewer (`review_account`, `review_accounts`) always counts.
- When the card is parked on an Advanced Kanban wait for the same event, that wait reports it. If it never does, the event is commented once the wait is gone.
- It only comments. It never unblocks, reopens or moves a card.
- A merged or closed pull request is followed for three more days. At most 40 are read per check.

## Automatic review, work and merge (optional, per repository)

Off by default. List a repository in `auto_repos` to turn steps on for it; manual Review, Work on comments and Merge keep working unchanged.

- **One runner, never two.** The plugin adds no cron, timer or reviewer. `review` means the scheduled review that already covers the repository stays the only reviewer and the plugin only watches whether the current head has a review from someone other than the author. `own-review` makes the plugin the runner (it asks `review_profile` for one review as the configured reviewer); it is refused until the repository is listed in `auto_review_released`, which you set in the same step that you switch the scheduled review off. The plugin cannot change the scheduled automation, and `review` and `own-review` for one repository are never both active. Rollback: remove `own-review` and `auto_review_released`, switch the scheduled review back on.
- **Idempotent.** Each action is a row in `origins.db` keyed by repository, pull request, head SHA and step, claimed atomically. A repeated pass, a restart, a second window or an overlapping run never reviews, sends or merges the same head twice. A new head is a new key, so it starts a fresh cycle and nothing from an older head is reused; a queued send for a head that moved is dropped. A send whose window closed before it answered is marked `unconfirmed` and is not sent again by itself. Failures retry at most 3 times, 5 minutes apart.
- **Routing.** Review goes to `review_profile` as the configured reviewer; the account that opened the pull request is never used, and with no eligible account the pull request is skipped with the reason shown. Work on comments goes to the session that opened the pull request and falls back to `fallback_profile`, as the button does, only for your own pull requests, only when the current head has requested changes or an unresolved thread, and stops after `auto_work_rounds`. The Desktop page makes the sends, in the background through the same path as the buttons (`POST /auto-run` opens the run); the plugin never holds or sends a reviewer credential.
- **Merge gate**, read live from GitHub and again immediately before the merge, all on the exact head: open and not draft, CI green on that head, approved, approved on that head by someone other than the author who has write access, no unresolved thread, merge state clean (the repository's own protection and required checks). The merge is GitHub's normal endpoint pinned to that head with `merge_method`; if the head moved nothing merges and the cycle restarts. No admin merge, no GitHub auto merge.
- **Visibility.** The page shows, per repository, the steps and who the review runner is, and per pull request and head what was done, what it waits on and why it skipped.

## Commands

| Command | What it does |
| --- | --- |
| `hermes advanced-github poll` | Poll GitHub now (ignores the interval) |
| `hermes advanced-github list [--all]` | Unread notifications from the mirror (`--all` adds read ones) |
| `hermes advanced-github status` | Login, unread count, last good poll, last error |
| `hermes advanced-github link owner/repo#N <card> [--board <board>]` | Report that pull request on a Kanban card, or move it to another one. What is on it now is the baseline. Without arguments: list the links |

## Disclosure

- **GitHub network:** `api.github.com` only: `GET /notifications`, `GET /user`, `POST /graphql` (read-only queries); `GET /repos/<repo>/pulls/<n>` when you use Review, Review locally, Work on comments or Merge (is it still open, and at which commit); `GET /repos/<repo>/issues/<n>/comments`, `/pulls/<n>/reviews` and `/pulls/<n>/comments` when you expand a row's comments; `GET /repos/<repo>/pulls/comments/<id>` when you post a reply to an inline comment (is it on this pull request, and which comment started its thread); and, only when you press a button, `POST /repos/<repo>/issues/<n>/comments` or `POST /repos/<repo>/pulls/<n>/comments/<id>/replies` with the reply you typed, `PATCH`/`DELETE /notifications/threads/<id>`, `PUT /notifications/threads/<id>/subscription`, `PUT /repos/<repo>/notifications` for Mark all read (once per repository with unread items), and `PUT /repos/<repo>/pulls/<n>/merge` for a confirmed Merge. Automation, when you list a repository, is described below. The Merge gate also reads the pull request's head, CI, review decision, threads and merge state with one more read-only GraphQL query. Same-origin API redirects are followed; cross-origin redirects are refused so the GitHub token is never sent to another origin. Nothing else, no telemetry, no model calls.
- **Optional Gitea network:** only when a self-hosted Gitea source is configured, read-only `GET /notifications`, `GET /user/actions/runs` and `GET /user` (once, to show which account the token belongs to) requests go to its configured API URL; Mark read, Done and Mark all read send `PATCH /notifications/threads/<id>` for each notification concerned. Gitea has no Done, so Done also keeps the item out of this inbox (a row in `github.db`) until it has something new: a notification that is unread again, or a run that finished again; Actions runs are marked read and done in this inbox only. Gitea API credentials stay scoped to that HTTPS origin; links use the separately configured HTTPS web URL. While a Gitea pull request is hidden, and only then, the poll also sends read-only `GET /repos/<repo>/pulls/<n>`, `.../issues/<n>/comments`, `.../pulls/<n>/reviews`, `.../pulls/<n>/reviews/<id>/comments` (when a review's inline comment count changes) and `.../commits/<sha>/status`, for at most 10 hidden pull requests per poll; review and status lists are read up to 10 pages of 50; Gitea returns the two comment lists whole.
- **Credentials:** the active profile's `GITHUB_TOKEN` (the `token` secret in the plugin's `config_schema`), read with `agent.secret_scope.get_secret`. Never read from a file or another tool's login, never written anywhere. Optional Gitea credentials use the same profile-scoped secret store as `GITEA_TOKEN`.
- **Files written:** `<profile home>/plugin-data/advanced-github/github.db` (+ `-wal`/`-shm`), resolved through `get_hermes_home()` on every call; under the root home instead only for a profile that sets `shared_mirror: true`. It holds the mirrored threads, pull request state, the pull requests you hid with what was seen of each (logins and times, review decision, CI) and poll bookkeeping, including each account's login with a short one-way mark of its token (16 hex characters of a SHA-256) so a changed token is noticed and the account looked up again. It is a cache; deleting it is safe and only forgets what you hid and the other local state. Also `<profile home>/plugin-data/advanced-github/origins.db` and `runs.db`: session origins and background run records are private to the active profile by default; `shared_mirror: true` opts into the root-home stores with other opting-in profiles. `origins.db` holds for each pull request a session opened the repository, number, session id, conversation id and profile name, plus recent requests (to ignore double clicks; for a reply, a short one-way mark of its text). No command, output, token or text. `cards.db`, always under the root home because the Kanban board is shared by every profile, holds for each linked pull request its card, board and profile, the ids, logins, states and times of its activity, and events not delivered yet. Deleting `origins.db` only means Work on comments uses the fallback profile.
- **Backend:** `GET /api/plugins/advanced-github/items`, `GET /comments` (a row's recent comments, read from GitHub when you expand it), `POST /reply` (posts the reply you typed, as the login the page showed), `POST /act`, `POST /pr-visibility` (hide or unhide, local only), `POST /read-all`, `POST /refresh`, `GET /settings` (read only: the profile's settings and whether its token is set), `POST /run-start` (plans, opens the one run for the head and returns the prompt and target), `POST /run-report`, `POST /run-cancel` and `GET /runs` (the run's state), `POST /open-items` (builds the prompt for selected items from the local mirror; sends nothing), `POST /local-review` and `POST /local-review-record` (plan and remember a local review chat; neither writes to GitHub), `POST /review-plan` and `POST /agent-plan` (plan only, kept for 1.0.0 callers: they return a prompt and a target, and post nothing), `POST /merge-check` (read only) and `POST /merge` (needs `confirmed: true` and the exact head), inside Hermes' authenticated dashboard mount. After a change it broadcasts `plugin.advanced-github.changed` to connected Desktop windows (no payload).
- **Automation (only for listed repositories):** from the same `on_kanban_dispatch_tick` hook, at most once a minute per mirror, it reads each listed repository's open pull requests with read-only GraphQL queries, a page at a time until every one is read (up to 1,000 per repository; past that the page and the last pass's error say how many were read, and nothing queued for an unread pull request is dropped), and for `merge` may call `PUT /repos/<repo>/pulls/<n>/merge` after the live gate. The page adds `POST /auto-next`, `POST /auto-verify`, `POST /auto-run` and `POST /auto-ack` (hand over, re-check, open the run for and settle the due review and work sends; nothing is posted to GitHub by them). A claimed send's head is read from GitHub when it is handed over and again by the page just before it sends; a moved head or closed pull request settles it as skipped, and a read that fails leaves it queued, so nothing is sent for a head that was not confirmed current. `origins.db` also holds one ledger row per repository, pull request, head and step (state, attempts, a short reason, a queued prompt and target; no token, command or output), kept 30 days.
- **Hooks:** two. `on_kanban_dispatch_tick` (at most every 30 s per mirror): settings, the paths of the mirror and `origins.db`, and the token are resolved in the hook's profile scope, then the poll runs in a background thread with only those values. `post_tool_call`: reads a finished tool call's name, command and result in memory to spot a successful `gh pr create`, and stores only the ids described above, with the card and board of a Kanban worker (`HERMES_KANBAN_TASK`, `HERMES_KANBAN_BOARD`).
- **Desktop page (`desktop/plugin.js`):** imports only `@hermes/plugin-sdk`, `react` and `react/jsx-runtime`; talks only to its own backend through `ctx.rest`; opens links with `ctx.os.openExternal`; starts Review and Work on comments in the background through the gateway's session API (`host.profileRoutes`, `host.requestProfile`, `host.retainProfile`), without opening a chat or using the composer; opens a finished run with `host.openSession` when you choose Open result; for Review locally creates a visible session, opens it with `host.openSession` and submits the backend's prompt with `host.composer.submit`; for Open N in one chat creates a visible session, opens it and puts the backend's prompt in its composer as a draft with `host.composer.setDraft`, without sending it; may read the window's own gateway connection (`host.getGateway`) for the capability check described above; saves the two review choices with the gateway's `plugins.manage` settings call when you press Save; asks for confirmation with the SDK's `ConfirmDialog` before Merge; registers one page, one sidebar row, one palette command and one settings page; polls its backend once a minute for the unread count and pop-ups; keeps its view choices and the pop-up settings in `ctx.storage`; reads `host.pluginDecisions` (read only) to see whether Advanced Inbox is on.
- **Kanban (with `card_updates: auto` and Advanced Inbox enabled):** one read-only GraphQL query per linked pull request, and more only to read back a burst of reviews or comments; reads the linked card and its comments, and Advanced Kanban's `plugin-data/advanced-kanban/waits.json`; writes comments as `advanced-github` on the linked card. It changes nothing else on the board.
- **Commands run:** one. For a finished card it runs the profile's own `plugins/advanced-inbox/inbox_spool.py notify` with this Python, `--route inbox`, and an environment of only `HERMES_HOME` (and `ADVANCED_INBOX_DIR` when set), no token.
- **Core modules used:** `hermes_cli.kanban_db` and `hermes_cli.kanban_db_connect` (linked cards only), `hermes_constants` (`get_hermes_home`, `get_default_hermes_root`), `hermes_cli.config` (`load_config_readonly`), `agent.secret_scope.get_secret` and `hermes_cli.plugin_events.broadcast_plugin_event`. One private import: `ledger.py` uses `persistence_assembly.open_persistence_reader`, read-only, to look up in the run's profile store how an admitted background run ended (status, outcome, session and request ids). If it is missing or fails, the run stays open until the six-hour rule.

## Uninstall

`hermes plugins disable advanced-github`, switch its Desktop half off under Plugins, and delete `plugin-data/advanced-github/` in each profile home (and the root home if you used `shared_mirror`).

## License

MIT
