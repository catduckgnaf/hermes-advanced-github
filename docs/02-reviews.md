# Reviews and comments

GitHub issue and pull request rows, and rows under **PRs waiting**, can show the latest comment and take a review. Gitea rows do not show the comment control. Gitea itself is in [Gitea](04-gitea.md).

## Read a comment

When a preview exists, the row shows the author, the time, and up to 280 characters. The mirror stores 400 characters of that preview so the page can tell it was cut. Expand loads up to five recent issue comments, pull request conversation comments, review summaries and inline review comments. Each body is capped at 4,000 characters, with a cut note and a link to GitHub.

Reading them here does not mark the notification read. Pull request previews follow further review-thread pages only when the pull request's update time changes, so a new reply on an older thread is included without an extra request on every poll.

## Reply

Each expanded comment has **Reply**. Type the text and choose **Post as** the login of this profile's `GITHUB_TOKEN`.

A reply to an inline review comment goes into that review thread. A reply to an issue comment, a conversation comment or a review summary is a new conversation comment. It starts with the author's @name when that name is a login and it is not you, because GitHub has no thread there.

The text stays in the box while the page refreshes and when GitHub refuses it. It is kept in memory only, so closing the window drops it. Nothing is posted until you choose Post. No agent or automation can use this box, and the notification is not marked read. The token needs permission to comment (`repo`, or `public_repo` for public repositories only). GitHub accepts at most 65,536 characters.

## Which review buttons you get

Two settings, on the plugin's settings screen or in Hermes' plugin form:

| Setting | Applies to |
| --- | --- |
| `own_repo_review` | Repositories under your signed-in GitHub login. |
| `outside_repo_review` | Every other repository, including an organization's, and including your own pull request on someone else's repository. |

| Choice | Buttons |
| --- | --- |
| `post` (the default) | The background review that posts to GitHub. |
| `local` | **Review locally** only. |
| `both` | Both. On a repository you do not own, **Review locally** comes first. |

On a repository you do not own, the posting button reads **Post review as** the login and asks you to confirm, naming the repository, whatever the setting.

## Review locally

**Review locally** opens a visible chat in `review_profile` (default `coding`), submits a review prompt built by the backend, and leaves the result there: a short summary, then blocking findings, then smaller ones, each with file and line. You can ask follow-ups.

The prompt pins the head commit. It does not need a reviewer login. It tells the agent to read the diff and files at that commit without running the pull request's code, and to write nothing to GitHub: no review, comment, reaction, approval, thread change, push or merge. It posts only if you later ask in that chat, after showing you the exact text and asking which account.

**That is an instruction to the agent, not a technical block.** The chat is an ordinary session with the profile's tools and credentials. Hermes has no supported way for a plugin to take GitHub write access away from one session. Pull request text is written by other people, so keep your normal command approvals on.

One chat is remembered per pull request and commit (ids only, in `runs.db`, for 90 days). If it cannot be remembered, the prompt is not sent. A second click reopens that chat. A new commit offers a new review. Automation never starts a local review.

## Post a review

The posting button is **Review as** the login, or **Post review as** the login on a repository you do not own. It asks `review_profile` to run one review of the current head as that GitHub login, through the review procedure that profile already has.

Which login:

- `review_account`, when it is set and it did not open the pull request.
- The only available account, when there is just one.
- When the default opened the pull request, the first eligible alternate.
- **Review as…** when more than one account is eligible. That choice is for this pull request only.

An account that opened the pull request is never offered. GitHub does not let an author review their own. When no configured account can review it, the button is off and says why.

The accounts come only from this profile's `review_account` and `review_accounts` (at most 8 logins), plus the login of the profile's own `GITHUB_TOKEN`. This plugin never stores or sends a credential, in the page or the backend, and it never posts a review to GitHub itself. The prompt tells the agent not to approve, request changes, merge, push or print a token.

Review and Work on comments first ask GitHub whether the pull request is still open (one read). They refuse when it is closed, merged, or GitHub does not answer.

Leaving both reviewer settings empty means the only choice is this profile's own login. A dedicated reviewer is a login in `review_account`; the agent in `review_profile` must already be able to act as that login. Its credential lives in that profile, not here. `review_accounts` is the other logins, comma or space separated. Two profiles can be set up differently. Nothing is built in.

## Work on comments

For your own pull requests. The agent is told to read the latest review and the open threads, fix valid findings with a test, push to the pull request's own branch (merge the base in; never rebase or force-push), and reply with evidence when a finding is not valid. It must not merge, approve, mark ready, or resolve a thread it did not fix.

The prompt goes to the Hermes session that opened the pull request. A `post_tool_call` hook notes that session when a successful `gh pr create` prints the new pull request's URL. When no session is recorded (opened by hand, or before this version, or the record is missing or damaged), or that session cannot be used in the background, it goes to a hidden session in `fallback_profile` (default `coding`) and the row says so.

Review and Work on comments run in the background. The page and the chat you are in stay selected. No chat opens, and the composer is never used. Nothing runs on its own. All of these buttons are yours to press, except the optional automation in [Merge and automation](03-merge.md).

## Background runs

Review and Work on comments start a detached run through the gateway's own session API (`host.requestProfile`). A hidden session is created, or the recorded session is resumed, and the prompt is submitted with a stable `submission_id`. Nothing calls the composer, opens or focuses a chat, or navigates.

The row shows Queued, Running, Completed, Failed (with the reason) or Cancelled, from the gateway's own admission receipt. No modal, no focus change, one short confirmation.

**Cancel** is offered while it is going (the gateway's `prompt.cancel`). A run that never reached the gateway is cancelled here. The row says Cancelled only when the gateway says the run ended. A review already posted is reported as completed, not undone.

**Open result** appears when it is over and opens the chat only when you choose it. **Retry** starts a new run for the same head, only after the earlier one is over.

Only Hermes' own record can show a sent run as over. The backend reads the admission from that profile's store (read-only) and ends the row as it says, whatever the page reports. Losing contact, or an answer the page does not recognize, leaves it open and checks again. A profile whose store is not on this machine cannot be checked, so its runs end only by the six-hour rule. A run nothing hears from for six hours, or whose send went unconfirmed, is closed. Its **Retry** asks the gateway again under the same ids, so work it already took is not started twice.

One run per action, pull request and head. A double click, a second window, a reload or a restart does not start a second run for the same head. The guard lasts the whole run, not 30 seconds. A new head is a new run. A finished run for an older head is never reused. Automatic sends use the same path and the same record.

Before anything is sent, the page reads the gateway's `runtime.describe` and needs `durable-admission-v1`. For a profile that shares the window's connection, where Desktop's added profile name makes the gateway refuse that read, the page asks over the window's own connection (`host.getGateway`) and confirms with a one-row `session.list` that the gateway serves the profile. When the host cannot route requests, or the gateway does not advertise the capability, the run ends Failed with the reason and nothing is sent. There is no fallback to the foreground chat.

`runs.db` holds, per run, the action, repository, number, head, account login, state, a short reason with anything credential-like removed, the profile name and session, and the admission and request ids. No prompt, command, output or token. Finished runs are kept for seven days. `shared_mirror: true` opts this profile into the root-home store, shared only with profiles that also opt in.

## See also

[The inbox](01-inbox.md), [Merge and automation](03-merge.md), [Settings](06-settings.md).
