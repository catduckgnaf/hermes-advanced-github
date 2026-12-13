# Changelog

## Unreleased

- Catalog banner (`assets/catalog-banner.png`) in the Advanced plugins style, rendered by `tools/make_banner.py`.

## 0.1.1

- Unread / All moves to the top right, as in the Advanced Inbox. Categories are now All, Comments, Issues, PRs CI failing, PRs CI green and PRs waiting; My repos, Other repos and the separate Pull requests tab are gone.
- PRs waiting groups open pull requests into *Waiting on maintainer review* (yours in other people's repositories), *Your repos* (opened by others in your repositories) and *Your review requested*.
- The page keeps the last good answer on screen when one refresh fails (for example while the gateway restarts) instead of showing "unavailable".

## 0.1.0

- First version: the GitHub notification inbox and open pull requests as a Hermes Desktop page with its own sidebar row. Categories (My repos, Other repos, Issues, PRs green, PRs red, Comments), a Pull requests tab (yours, waiting on your review), Open, Mark read, Done, Unsubscribe and Mark all read, pop-ups, and `hermes advanced-github poll|list|status`.
