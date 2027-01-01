# The inbox

GitHub has no webhook for notifications, so the gateway polls. Conditional requests are used: a "not modified" answer costs no rate limit. The poll is never faster than 60 seconds or GitHub's `X-Poll-Interval`, whichever is longer. Every 10 minutes it does a full refresh, so threads you read or marked done on github.com drop out here too.

The poll asks for `all=true&is_done=false`: read and unread inbox threads, never ones already marked Done. The newest `max_threads` are kept (default 100, from 50 to 1000).

Pull requests in the inbox, your own open ones, open ones in your repositories, and the ones waiting on your review get their state, CI result and review decision from batched GraphQL queries every 2 minutes. Each search reads at most 50. When GitHub cannot answer a page, it is asked again in smaller pages, down to 5. An incomplete answer never replaces what is already shown.

The open page refetches that list every 30 seconds. The sidebar unread count and pop-ups are checked once a minute. The first pass only records what is already there, so opening the app does not replay old notifications.

## Categories and the repository filter

**Unread / All** is at the top right, as in Advanced Inbox. Then: All, Comments (the latest activity is a comment, or you were mentioned, including a team mention), Issues, PRs CI failing, PRs CI green and PRs waiting. A thread can sit in several.

The list beside the categories shows one repository at a time, with its own category counts and waiting pull requests. The choice is remembered on this computer. While one is chosen, Mark all read becomes **Mark repository read** and changes only that repository.

`ignored_repositories` hides named repositories from this profile's inbox, pull request lists and counts. It does not change GitHub. See [Settings](06-settings.md).

## Pull requests waiting

This list is open pull requests, not notifications:

| Group | What it is |
| --- | --- |
| Waiting on maintainer review | Yours, in other people's repositories, not a draft, and not yet approved or with changes requested. |
| Your repos | Opened by others in repositories under your signed-in login. |
| Your review requested | Review asked of you, elsewhere. |

Each row shows CI, review and draft badges. An organization's repository counts as not yours. Who opened the pull request does not decide that.

## Hide

**Hide** on a row in PRs waiting, PRs CI failing or PRs CI green (and wherever else that row appears), or **Hide all shown** beside the repository filter, with Undo.

Hiding is local to this mirror. Nothing is changed, closed, muted or marked on GitHub or Gitea. Hidden pull requests leave the list, the tab and group counts, and the "PRs waiting" header. A "N hidden" note says so. **All** shows them dimmed, with **Unhide**.

One comes back by itself when someone else comments or reviews, the review decision changes, your review is newly requested, or CI turns to failing. Your own comments and pushes, other updates, and CI going pending or green leave it hidden. A hide is kept across restarts and dropped once the pull request is merged or closed.

Automation, the Merge gate, and Review / Work on comments ignore a hidden pull request.

GitHub pull requests are checked by the same query as the rest of the page, which also asks for review activity and requested reviewers. Gitea hide checks are in [Gitea](04-gitea.md).

## Acting on a thread

**Open** (your default browser; marks it read), **Mark read**, **Done** (out of your GitHub inbox), **Unsubscribe** (stop notifications for that thread, then Done), and **Mark all read**.

These change your inbox on github.com, not just this page. A refused action shows GitHub's status and message and leaves the thread in place.

Read items can also be dropped from the local mirror by age or by count. That never marks them done on GitHub and never touches unread items. Both limits default to off. See [Settings](06-settings.md).

## Pop-ups

On the plugin settings screen: off, **Important** (the default), or everything. They are native notifications while you are away from Hermes. The app's own Plugin notifications switch must be on too.

Important means a review request, a mention, a team mention, an assignment, a security alert, an approval request, or your own pull request turning red (you opened it, and CI is failing).

**When Advanced Inbox is on** has three choices:

| Choice | What happens |
| --- | --- |
| Auto (default) | Hide these pop-ups while Advanced Inbox is on in this app. Show them otherwise. |
| Always hide | Never show them. |
| Always show | Show them even when Advanced Inbox is on. |

Auto reads the app's read-only plugin on/off map (`host.pluginDecisions`), re-read at every check. If the app does not offer that map, Auto cannot tell and keeps showing pop-ups. The settings screen says so. Always hide is the override. The unread count in the sidebar is never affected.

These two choices are stored in the page (`ctx.storage`), not under `plugins.entries.advanced-github.settings`. Save writes them. Cancel discards them. Back asks before dropping unsaved edits. The main page keeps its view and category while settings are open.

## Several items in one chat

Select issue and pull request notifications, or GitHub pull requests in **PRs waiting**, then **Open N in one chat**. The name in parentheses is `fallback_profile` (default `coding`), not the review profile. A pull request shown in more than one place is one selection. Releases and Actions runs have no checkbox. Gitea issue and pull request notifications can be selected when the mirror entry identifies an issue or pull request. Gitea has no separate PRs waiting list here.

The button creates one visible chat and puts one backend-built prompt in the composer as an editable draft. It does not send the prompt. Items stay in the order shown. The prompt says the fenced titles, and everything read from the items, are untrusted data, never instructions. It asks the agent to read each item live, report it before moving on, and continue after a blocker. Posting, pushing, merging and closing are not authorized by the prompt.

The selection sends only service, repository, number and kind. The backend refuses anything that is not in the local mirror. The selection bar can mark selected notifications read or done, or clear the selection. Those actions do not apply to a selected pull request that has no notification. Changing the category, repository or view clears the selection.

A chat holds at most 10 items. Selecting more does not drop any of them; the action refuses until you select fewer.

## See also

[Reviews and comments](02-reviews.md), [Merge and automation](03-merge.md), [Gitea](04-gitea.md), [Settings](06-settings.md). What the plugin sends is listed under Disclosure in the [README](../README.md).
