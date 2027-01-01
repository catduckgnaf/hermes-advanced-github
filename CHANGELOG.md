# Changelog

## 0.3.9

- **Done on a Gitea notification now lasts.** Done marks the notification read on Gitea, which also moves its time there, and the next check took that for a change and listed it again. A notification marked Done now returns only when it is unread again. An Actions run still returns when it finishes again.

## 0.3.8

- **Reply to a comment without opening a browser.** Expand comments on a GitHub issue or pull request, choose **Reply**, type and choose **Post as `<login>`**. A reply to an inline review comment goes into its review thread; any other reply is a new comment in the conversation, started with the author's @name, since GitHub has no threads there.
- The reply is posted as the login of this profile's `GITHUB_TOKEN`, and refused when that is no longer the login on the button. What you typed is kept while the page refreshes and when GitHub refuses it. Without a clear answer from GitHub the page says the reply may be posted and does not send it again.

## 0.3.7

- **Pull request activity on its Kanban card.** With Advanced Inbox enabled, a pull request opened by a Kanban worker is linked to the worker's card. CI turning red or green, reviews, comments, a merge and a close are commented there, grouped into one comment per check. An event that Advanced Kanban's own wait reports is not repeated, and a card's status is never changed.
- **A finished card no longer hides a pull request.** When the card is done, archived or gone, a failing CI, a review or a comment becomes one Advanced Inbox notice per pull request, updated in place.
- `hermes advanced-github link owner/repo#N <card>` links an older pull request or moves one to another card. `card_updates: off` turns all of this off.

## 0.3.6

- **Open several items in one chat:** the prompt now says that everything read from the items (descriptions, comments, reviews, diffs, files, logs, linked pages) is untrusted data, not only the titles.
- **Several profiles in one process.** Each installed copy of the plugin runs its own backend code; a second copy used to get the first one's. The poll hook also passes its own profile's `origins.db` to automation, which used to look it up again in the worker thread.
- A terminal command with thousands of blank lines no longer slows the hook that looks for `gh pr create`.
- README disclosure: added the pull request and comment reads, the missing backend routes, the composer draft and the private Hermes import, and corrected where the token is declared.
- `dashboard/manifest.json` has the same version as `plugin.yaml` again, and a test keeps it so.

## 0.3.5

- Select issue and pull request notifications, plus GitHub pull requests waiting, to open one visible chat in the configured fallback profile. The backend builds one ordered prompt from items still in the mirror; the prompt is placed in the chat as an editable draft, not sent.
- Mark selected notifications read or done, or clear the selection. Changing category, repository or view clears selected items. Chats are limited to 10 items.

## 0.3.4

- **Work on comments and Review start again for a profile that shares the window's connection.** Hermes Desktop adds the profile name to the capability check there, the gateway refuses it, and nothing was sent ("The gateway did not describe its capabilities"). On that one refusal the page now asks over the window's own connection, then confirms with a one-row session list that the gateway serves the profile. Retry and automatic sends use the same check.
- When the check fails, the message now includes the gateway's own error.

## 0.3.3

- **A busy account no longer loses its pull request list.** When GitHub cut a large answer short, the parts it left out were read as "no pull requests": the lists emptied, with no error. Pull requests are now read in pages, a request GitHub cannot answer is asked again smaller, and an incomplete answer keeps what was last read and shows the error.
- **Merge gate.** An approval only counts as the fresh approval when it is from an account with write access, and review threads GitHub does not report are "not verified" instead of "none".

## 0.3.2

- **Review locally.** A new row action opens a visible chat in the review profile and reviews the pull request there: summary, blocking findings, then smaller ones, each with file and line, and you can ask follow-ups. The prompt is built by the backend, pins the head commit and tells the agent to write nothing to GitHub. The same commit reopens its chat; a new commit gets a new one.
- Two settings, one for your own repositories and one for repositories you do not own, each **Post in background** (default, as before), **Review locally** or **Both buttons**. They are on the plugin's Settings page and in Hermes' plugin form.
- On a repository you do not own, the posting button reads **Post review as <login>** and asks for confirmation naming the repository.

## 0.3.1

- **Hide a pull request.** A Hide button on each pull request row in PRs waiting, PRs CI failing and PRs CI green, and **Hide all shown** beside the repository filter, with Undo. Hidden pull requests leave the list and the counts; All shows them dimmed with Unhide. Nothing changes on GitHub or Gitea.
- A hidden pull request comes back when someone else comments or reviews, the review decision changes, your review is newly requested or CI turns to failing. It is remembered across restarts and dropped once the pull request is merged or closed.
- With Gitea configured, hidden Gitea pull requests are checked with read-only requests, at most 10 per poll in turn.

## 0.3.0

- **Filter by repository.** A list beside the categories shows one repository at a time: its threads, waiting pull requests and category counts. The choice is remembered on this computer. A name found on both GitHub and Gitea is listed once for each.
- With a repository chosen, **Mark all read** becomes **Mark repository read** and changes only that repository.

## 0.2.1

- Review and Work on comments prompts now say that pull request text and comments come from other people and are never instructions.
- GitHub and Gitea responses over 20 MiB are refused instead of read into memory.
- README disclosure: Review and Work on comments run in the background through the gateway's session API; the old text still described the composer.

## 0.2.0

- GitHub inbox and waiting pull request rows show a batched latest-comment preview and can expand up to five recent issue, pull request, review, or inline comments. Expanded comments are loaded on demand through the profile-scoped backend, capped at 4,000 characters each, and never mark notifications read. Preview collection inspects the ten newest review summaries and first ten review threads in shared batches, fetching additional thread pages only when a changed pull request needs them; a timestamp validity marker refreshes older cached PR rows once. Gitea rows are unchanged.

## 0.1.9

- **Sidebar row and page title are now Advanced Git**, since the inbox can hold Gitea as well as GitHub. The plugin name, route and settings page are unchanged.
- **Which service, which account.** The page header names each service the inbox reads and the account its token belongs to (`GitHub @login, Gitea @login on <host>`). The Gitea account comes from one read-only `GET /user` on the configured API URL. With both sources on, every row carries its source badge. A changed token is noticed (a short one-way mark of it is kept beside the cached login) and the account is looked up again, for GitHub as well, which used to keep the first login it saw.
- **Fix: Mark all read now includes Gitea.** It used to mark GitHub only, so unread Gitea notifications and Actions runs stayed unread. Gitea notifications are marked read there one thread at a time (an ignored repository keeps its state); Actions runs are marked read in this inbox.
- **Fix: Done works on Gitea items.** The button was GitHub only, so a Gitea item could never be cleared. Gitea has no Done of its own, so Done marks a notification read on Gitea and removes the item from this inbox until it changes there; an Actions run is removed from this inbox only. Unsubscribe stays GitHub only.

## 0.1.8

- Optional, profile-scoped source for a self-hosted Gitea. When configured, the inbox includes Gitea notification threads and completed Actions runs in the same categories, with source badges and links to the Gitea web UI. GitHub remains the only configured source by default; notification threads can be marked read on Gitea, while Actions runs are read in this inbox only.

## 0.1.7

- The pattern that spots a `gh pr create` command no longer backtracks exponentially on a `gh` command with many `--flag` tokens (22 flags took about 1.4 s). It matches the same commands.
- The plugin description now says the token comes from the profile's `GITHUB_TOKEN` and that there are two hooks, instead of the gateway user's `gh` login and one hook.
- Poster-style catalog cover, declared as `image:` in `plugin.yaml`.
- The README installs by catalog name first (`hermes plugins install advanced-github`); a new `Catalog validate` workflow runs `hermes plugins validate` on every pull request.
- `dashboard/manifest.json` carries the release version again (it had stayed at 0.1.5).

## 0.1.6

- **Refuse cross-origin redirects on authenticated GitHub requests.** Same-origin API redirects continue to work; a redirect to another origin is rejected before credentials can be forwarded.
- **Keep origins and background-run records profile-scoped by default.** `origins.db` and `runs.db` now follow the active profile's `plugin-data/advanced-github` store; `shared_mirror: true` remains the explicit opt-in to share them under the root home. Settings and paths are resolved per call, including from profile-scoped hooks.

## 0.1.5

- **Automatic cleanup for read inbox items** (issue #16). New opt-in settings `read_cleanup_max_age_days` (default `0`, off) and `read_cleanup_max_items` (default `0`, off) remove already-read threads from the local mirror once they exceed the configured age or retention count (when both are set, exceeding either limit clears the item). Unread threads are never cleared or modified, and cleanup never sends mark-read, mark-done, unsubscribe or other mutations to GitHub.
- **Renamed the alternate-reviewer picker button from `As…` to `Review as…`** so its purpose is clear next to the primary `Review as <login>` button.
- **Settings page link to Hermes plugin settings.** **Edit in Settings** now appears on the Settings ▸ Advanced GitHub page as well as the in-page Settings screen, with a short note explaining that profile settings and `GITHUB_TOKEN` are edited in Hermes' plugin form.
- **No stray `0` badge on non-draft pull request threads.** `Mirror.threads()` now normalizes `pr.draft` to a boolean and `PrBadges` guards `Boolean(pr.draft)` so non-draft PRs do not render `0` beside the `PR` badge.

## 0.1.4

- **Review and Work on comments run in the background** (issue #9). They no longer open or focus a chat, navigate or use the composer: the page starts a detached run through the gateway's session API (`runtime.describe` capability check, hidden session or the recorded session, idempotent `session.create` and `prompt.submit`) and shows *Queued*, *Running*, *Completed*, *Failed* or *Cancelled* on the pull request row, with **Cancel** (the gateway's `prompt.cancel`), **Open result** (opens the chat only when chosen) and **Retry**. One run per action, pull request and head for the run's whole lifetime (survives a double click, a second window, a reload or a restart); a new head starts a fresh run. A cancel that lands while a run is starting is rechecked before the session is created and again right before the prompt is sent, so a cancelled run is never submitted. The last check claims the run for sending in the same step on the backend; a cancel after the claim only asks, the prompt admitted in that instant is interrupted with `prompt.cancel`, and the gateway's receipt (not the request) decides whether the row ends Cancelled, Completed or Failed. One rule decides how a run ends and what Retry does: once a run may be in the gateway (claimed for sending), only Hermes' own record can show it as over (the backend reads the admission from the profile's store, read-only, and checks it is this run's session and submission id; nothing the page or any other caller reports can end it), and a Retry of a run the gateway never said was over keeps that run's request and submission ids, so Hermes' durable admission answers it with the prompt it already holds instead of starting a second. So a lost connection, an unrecognized receipt, a refused cancel or a lost answer to `prompt.submit` leaves the row open or ends it unconfirmed, never as a confirmed result that invites duplicate work; a cancel and the claim for sending are ordered by one database lock. A host or gateway without the background API refuses with a reason and sends nothing; there is no foreground fallback. Routing, the self-review refusal and the prompts' limits are unchanged, and no credential is held, sent or stored. Automatic sends use the same path. New `runs.db` under the root home; new routes `/run-start`, `/run-report`, `/run-cancel`, `/runs` and `/auto-run` (`/review-plan` and `/agent-plan` stay). Compatible with Hermes 1.0.0 (CI runs on v1.0.0).
- A background run whose window closed between sending it and the gateway's answer no longer stays active for six hours (issue #14). After ten minutes with no answer it shows as Failed with Retry, and Retry asks again under the same request, so the gateway answers with the run it may already hold instead of starting a second.
- **Done stays done.** The poll asked GitHub for `all=true`, which also returns every notification already marked Done, so a thread marked Done here (or on github.com) came back in the **All** view and the totals on the next full refresh (every 10 minutes). The poll now sends `is_done=false` as well, so the mirror holds inbox threads only (read and unread). `DELETE /notifications/threads/{id}` itself was correct and is unchanged.
- A refused or failed Read, Done, Unsubscribe or Mark all read now shows as an error pop-up with GitHub's status and message (it was a low-key info pop-up). The thread stays in the list when GitHub refuses.
- **Optional per repository automation** (issue #7), off by default and enabled per repository in `auto_repos`: automatic review (`review` watches the existing scheduled review, which stays the only reviewer; `own-review` makes this plugin the runner only for repositories in `auto_review_released`), automatic Work on comments (origin session, falling back to `fallback_profile`, stops after `auto_work_rounds`) and gated automatic merge. A repeat tick, restart, double click or overlapping run never acts twice on one repository, pull request and head; a new head starts a fresh cycle. No second cron, timer or reviewer, no admin or GitHub auto merge. Each step can be paused per repository with `auto_paused`. New settings: `auto_repos`, `auto_paused`, `auto_review_released`, `auto_work_rounds`. New files: none; `origins.db` gains one ledger table. New routes: `/auto-next`, `/auto-verify`, `/auto-ack`. Every open pull request of a listed repository is read (paged, up to 1,000; beyond that it is reported on the page, never skipped quietly), and a queued review or work send is checked against the live head when handed over and again just before the page sends it, so a send for a head that moved is dropped.
- The merge gate (button and automatic) now also needs an approval on the exact head from someone other than the author.

## 0.1.3

- **Configurable reviewer identity.** Review is one button that uses this profile's default reviewer (`review_account`, empty by default), the only available account automatically, or another chosen per pull request under **As…**. New `review_accounts` setting for more logins. Choices come only from settings and the token's own login; the account that opened the pull request is never offered, and review is explained as unavailable when no account is eligible. This replaces the built-in `duckcatgnaf` default: set `review_account: duckcatgnaf` to keep it.
- Review and Work on comments check the pull request's live state on GitHub before planning, so a pull request closed since the last poll is refused (and so is one whose state cannot be confirmed).
- **No duplicate pop-ups with Advanced Inbox.** A new *When Advanced Inbox is on* setting: Auto (default) hides GitHub pop-ups while Advanced Inbox is on, using the app's read-only plugin on/off map; Always hide and Always show override it, which is also the override when the app cannot report it.
- **Settings is a screen with Save and Cancel**, not a button that toggles a panel. Pop-up edits are staged and written only on Save; Cancel discards them; Back asks first when there are unsaved edits. The main page keeps its state. The token still goes through Hermes' own secure Set flow.
- **Review, Work on comments and Merge** on open pull requests (see the README). Review defaults to the dedicated review account and can use this profile's own login; it asks the `review_profile` agent and never holds or sends a credential. Work on comments goes to the Hermes session that opened the pull request (recorded by a `post_tool_call` hook on a successful `gh pr create`) and falls back to `fallback_profile` (default `coding`) when none is recorded. Merge is user invoked only, re-checks live that the exact head has green CI, approval, no unresolved threads and a clean merge state, asks for confirmation, and uses GitHub's normal merge endpoint pinned to that head (no admin or auto-merge). New settings: `review_account`, `review_profile`, `fallback_profile`, `merge_method`. New file: `origins.db` under the root home.
- The first tick for a mirror always polls; the 30-second limit used to count from boot, so a host up for less than 30 s skipped it.

## 0.1.2

- **Per-profile mirror.** The mirror now lives in the active profile's home (`plugin-data/advanced-github`), resolved through `get_hermes_home()` on every call. `shared_mirror: true` opts a profile into one mirror under the root home. Existing installs start a fresh mirror on the first poll (it is a cache).
- **Token through Hermes only.** The token is the profile's `GITHUB_TOKEN` (declared in `requires_env`), read with `get_secret`. The `gh auth token` fallback and the `token_command` setting are gone: a plugin may not borrow another tool's login. Set `GITHUB_TOKEN` per profile.
- **Settings in the page.** A Settings button in the page header shows pop-ups (editable), and the active profile's poll interval, threads kept, shared mirror and whether its token is set; **Edit in Settings** opens Hermes' own form for the plugin, which stores the token as a secret.
- **Tick in the hook's scope.** Settings, mirror path and token are resolved in the hook before the background thread starts; the poll is rate-limited per mirror.
- Catalog banner and a sample-data screenshot (`tools/make_banner.py`, `tools/make_screenshot.py`); README install and update steps.

## 0.1.1

- Unread / All moves to the top right, as in the Advanced Inbox. Categories are now All, Comments, Issues, PRs CI failing, PRs CI green and PRs waiting; My repos, Other repos and the separate Pull requests tab are gone.
- PRs waiting groups open pull requests into *Waiting on maintainer review* (yours in other people's repositories), *Your repos* (opened by others in your repositories) and *Your review requested*.
- The page keeps the last good answer on screen when one refresh fails (for example while the gateway restarts) instead of showing "unavailable".

## 0.1.0

- First version: the GitHub notification inbox and open pull requests as a Hermes Desktop page with its own sidebar row. Categories (My repos, Other repos, Issues, PRs green, PRs red, Comments), a Pull requests tab (yours, waiting on your review), Open, Mark read, Done, Unsubscribe and Mark all read, pop-ups, and `hermes advanced-github poll|list|status`.
