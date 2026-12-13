# Changelog

## Unreleased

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
