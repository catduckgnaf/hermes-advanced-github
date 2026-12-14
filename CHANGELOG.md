# Changelog

## Unreleased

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
