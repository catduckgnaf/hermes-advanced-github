# Merge and automation

Merge is a button. Automatic review, work and merge are off until you list a repository. Manual Review, Work on comments and Merge keep working either way. How a review is sent is in [Reviews and comments](02-reviews.md).

## Merge

On your pull requests, and on pull requests in your repositories. It reads the pull request live from GitHub and opens a confirmation only when all of these hold on the exact current head:

- open, and not a draft
- CI green on that head
- approved
- no unresolved review thread
- GitHub reports the branch protection satisfied (merge state clean)

Anything the page cannot verify counts as not ready.

Confirming calls GitHub's normal merge endpoint, pinned to that head, with `merge_method` (default `squash`; also `merge` or `rebase`). Branch protection applies as it would for anyone. A push after you confirmed makes GitHub refuse. There is no admin merge and no GitHub auto-merge. GitHub also refuses a method the repository does not allow. An unknown `merge_method` is treated as `squash`.

## Automatic steps

List a repository in `auto_repos` to turn steps on. The form is `owner/repo:step+step`, separated by spaces, commas or semicolons. Steps are `review`, `own-review`, `work` and `merge`. Example shape: `owner/repo:review+work+merge`.

| Step | Who runs it |
| --- | --- |
| `review` | The scheduled review that already covers the repository stays the only reviewer. This plugin only watches whether the current head has a review from someone other than the author. |
| `own-review` | This plugin asks `review_profile` for one review as the configured reviewer. Refused until the repository is also listed in `auto_review_released`, which you set in the same step that you switch the scheduled review off. |
| `work` | Work on comments, only for your own pull requests, only when the current head has requested changes or an unresolved thread, and only up to `auto_work_rounds` (default 3, from 1 to 10). |
| `merge` | Merge when the gate below holds. |

`review` and `own-review` are never both active for one repository. If both are written, `own-review` replaces `review`. The plugin cannot change the scheduled review. To go back: remove `own-review` and the `auto_review_released` entry, and switch the scheduled review on again.

`auto_paused` takes effect on the next pass. `owner/repo` pauses every step. `owner/repo:step` pauses one.

There is one runner, never two. The plugin adds no cron, timer or reviewer of its own.

## The automatic merge gate

Read live from GitHub, and again immediately before the merge, all on the exact head:

- open, and not a draft
- CI green on that head
- approved
- approved on that head by someone other than the author who has write access
- no unresolved thread
- merge state clean (the repository's own protection and required checks)

The merge is GitHub's normal endpoint, pinned to that head, with `merge_method`. If the head moved, nothing merges and the cycle restarts. No admin merge. No GitHub auto-merge.

## How a pass behaves

Each action is a row in `origins.db`, keyed by repository, pull request, head SHA and step, claimed atomically. A repeated pass, a restart, a second window or an overlapping run does not review, send or merge the same head twice. A new head is a new key. A queued send for a head that moved is dropped. A send whose window closed before it answered is marked unconfirmed and is not sent again by itself. Failures retry at most 3 times, 5 minutes apart. An interrupted claim can be taken again after 10 minutes, and nothing is sent before a claim settles.

Review goes to `review_profile` as the configured reviewer. The account that opened the pull request is never used. With no eligible account the pull request is skipped and the reason is shown. Work on comments goes to the session that opened the pull request, else `fallback_profile`, same as the button.

The Desktop page makes the sends, in the background, through the same path as the buttons. `POST /auto-run` opens the run. The plugin never holds or sends a reviewer credential.

Passes run from the `on_kanban_dispatch_tick` hook, at most once a minute per mirror. Each listed repository's open pull requests are read with read-only GraphQL, a page at a time, up to 1,000 per repository (20 pages of 50). Past that, the page and the last pass's error say how many were read. Nothing queued for an unread pull request is dropped.

A claimed send's head is read from GitHub when it is handed over, and again by the page just before it sends. A moved head or a closed pull request is skipped. A read that fails leaves it queued, so nothing is sent for a head that was not confirmed current.

The page shows, per repository, the steps and who the review runner is, and per pull request and head what was done, what it waits on, and why it skipped.

Ledger rows (state, attempts, a short reason, a queued prompt and target; no token, command or output) are kept 30 days.

## See also

[Reviews and comments](02-reviews.md), [Settings](06-settings.md). The requests this makes are listed under Disclosure in the [README](../README.md).
