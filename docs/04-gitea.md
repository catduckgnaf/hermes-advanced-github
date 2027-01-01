# Gitea

Optional. GitHub keeps working when Gitea is off or does not answer. The same repository name or the same numeric id can exist on both, so a row always keeps which service it came from. A credential for one is never sent to the other.

## Turn it on

All three are required. Any one missing leaves the source off.

| Setting | What to put |
| --- | --- |
| `gitea_api_url` | HTTPS API base URL, ending in `/api/v1`. No query string, no fragment. |
| `gitea_web_url` | HTTPS site root used to build links. Not the API URL. |
| `gitea_token` | This profile's `GITEA_TOKEN`. Notification read and mark-read. For hidden pull requests, also `read:repository` and `read:issue` (`read:issue` covers the comments). |

Both URLs must be HTTPS. The token stays on the API origin. Links use the web URL.

Set them with `hermes plugins config advanced-github` or under Settings → Plugins → Advanced GitHub. The token is a secret, not a line in `config.yaml`.

## What the poll reads

Each poll asks for one page of notifications (`all=true`, `limit=100`) and one page of your Actions runs (`limit=100`). It also looks up `GET /user` once, so the header can name the account.

Gitea has no Done. **Done** here marks the notification read on Gitea and also keeps the row out of this inbox until something new happens: the notification is unread again, or a run finishes again. Actions runs are marked read and done only in this inbox.

Comment previews, expand and reply are GitHub only. Gitea rows do not show that control.

Issue and pull request notifications can be selected for [one chat](01-inbox.md#several-items-in-one-chat) when the mirror entry identifies an issue or a pull request. There is no separate PRs waiting list for Gitea.

## Hiding a Gitea pull request

Notification rows and Actions runs that name a pull request have the same **Hide** button as GitHub. Hiding is still local: nothing is closed or changed on Gitea. The rules for when a hidden pull request comes back are the same idea as on GitHub (someone else comments or reviews, the review decision changes, your review is newly requested, or CI turns to failing). A review requested from one of your teams does not bring a Gitea pull request back.

While any are hidden, each poll checks at most 10 of them, longest waiting first, with read-only requests. The rest wait for a later poll. A failed, refused or partial answer changes nothing, is named on the page, and is tried again.

Those checks read the pull request, its issue comments (the whole list, not paged), its reviews (up to 10 pages of 50), a review's inline comments when that review's comment count changed, and the head commit's status (up to 10 pages of 50).

## See also

[The inbox](01-inbox.md), [Settings](06-settings.md). The exact requests are under Disclosure in the [README](../README.md).
