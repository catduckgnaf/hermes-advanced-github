![advanced-github](assets/catalog-banner.png)

# Advanced GitHub

Your GitHub notification inbox and your open pull requests, as their own page in Hermes Desktop. It sits in the sidebar as **GitHub** with the unread count (route `/advanced-github`), right under Advanced Inbox if you have it.

The GitHub bell turned out to be a second inbox nobody checks. This puts it on the page I already have open.

![The GitHub page in Hermes Desktop](assets/screenshot.png)

*Sample data, rendered by `tools/make_screenshot.py`; no real account.*

## How it works

- **No webhook exists for notifications**, so the gateway polls GitHub's Notifications API the way GitHub asks clients to: conditional requests (a "not modified" answer costs no rate limit), never faster than GitHub's `X-Poll-Interval` (normally 60 s). Every 10 minutes it does a full refresh, so threads you read or marked done on github.com drop out here too.
- **Pull requests** in the inbox, your own open ones, open ones in your repositories and the ones waiting on your review get their state, CI result and review decision from one batched GraphQL query every 2 minutes.
- **Unread / All** at the top right, as in the Advanced Inbox, then the categories: All, Comments (the latest activity is a comment, or you were mentioned), Issues, PRs CI failing, PRs CI green and PRs waiting. A thread can sit in several.
- **PRs waiting** lists open pull requests rather than notifications: *Waiting on maintainer review* (yours in other people's repositories, not a draft, no approval or changes requested yet), *Your repos* (opened by others in your repositories) and *Your review requested* (elsewhere), each with CI, review and draft badges.
- **Act on a thread:** Open (in your default browser; marks it read), Mark read, Done (out of your GitHub inbox), Unsubscribe (stop notifications for that thread, then Done), and Mark all read. These change your inbox on github.com, not just this page.
- **Pop-ups** (Settings ▸ Plugins ▸ Advanced GitHub): off, *Important* (the default: review requests, mentions, assignments, security alerts, your own pull requests turning red) or everything, as native notifications while you are away from Hermes. The app's own *Plugin notifications* switch must be on too.

## Install

Needs Hermes Agent and Hermes Desktop 1.0 or newer.

1. **Agent half**, on the machine that runs the gateway:

   ```bash
   hermes plugins install catduckgnaf/hermes-advanced-github --enable
   ```

   A gateway serving several profiles loads each profile's dashboard plugins from that profile's `plugins.enabled`, so enable it in every profile you point Desktop at too: `hermes -p <profile> plugins enable advanced-github`, after linking or installing it there. Each profile keeps its own mirror; set `shared_mirror: true` in the profiles that should share one.

2. **GitHub access.** The gateway user's `gh` login (`gh auth login`) works as is. Otherwise set `GH_TOKEN` or `GITHUB_TOKEN` in the profile's `.env` (or the gateway's environment): a classic token with `notifications` (to read the inbox) and `repo` (private pull requests). Fine-grained tokens and GitHub App tokens cannot read notifications.

3. **Restart the gateway** once. The backend (`dashboard/plugin_api.py`) mounts only at start-up.

4. **Desktop half.** When Desktop runs on a different machine than the gateway, install the page there too: **Hermes Market → Plugins → Install from Git**, enter `catduckgnaf/hermes-advanced-github`, keep the Desktop target checked, then switch it on under **Plugins** (it ships switched off).

**GitHub** appears in the sidebar with the unread count.

### Updating

- **Agent half:** `hermes plugins update advanced-github`, then restart the gateway.
- **Desktop half:** Desktop has no Update button for pages installed from Git. Run **Install from Git** again with the same repository and check **force reinstall**. The page reloads by itself.

## Configure

Under `plugins.entries.advanced-github.settings`, or `hermes plugins config advanced-github`:

| Key | Default | Meaning |
| --- | --- | --- |
| `poll_seconds` | `60` | how often to ask GitHub; never below 60 or GitHub's `X-Poll-Interval` |
| `max_threads` | `100` | newest notification threads mirrored (50 to 1000) |
| `token_command` | `gh auth token` | prints a token when `GH_TOKEN` and `GITHUB_TOKEN` are unset |
| `shared_mirror` | `false` | `true` keeps the mirror under the root home, shared with every profile that also sets it |

## Commands

| Command | What it does |
| --- | --- |
| `hermes advanced-github poll` | Poll GitHub now (ignores the interval) |
| `hermes advanced-github list [--all]` | Unread notifications from the mirror (`--all` adds read ones) |
| `hermes advanced-github status` | Login, unread count, last good poll, last error |

## Disclosure

- **Network:** `api.github.com` only: `GET /notifications`, `GET /user`, `POST /graphql` (read-only queries), and, only when you press a button, `PATCH`/`DELETE /notifications/threads/<id>`, `PUT /notifications/threads/<id>/subscription` and `PUT /notifications` (or `/repos/<repo>/notifications`) for Mark all read. Nothing else, no telemetry, no model calls.
- **Credentials:** reads the active profile's `GH_TOKEN` or `GITHUB_TOKEN` through Hermes' scoped lookup (`hermes_cli.config.get_env_value`), else the output of `token_command`, held in memory for ten minutes. Never written anywhere.
- **Files written:** `<profile home>/plugin-data/advanced-github/github.db` (+ `-wal`/`-shm`), resolved through `get_hermes_home()` on every call; under the root home instead only for a profile that sets `shared_mirror: true`. It holds the mirrored threads, pull request state and poll bookkeeping. It is a cache; deleting it is safe.
- **Backend:** `GET /api/plugins/advanced-github/items`, `POST /act`, `POST /read-all`, `POST /refresh`, inside Hermes' authenticated dashboard mount. After a change it broadcasts `plugin.advanced-github.changed` to connected Desktop windows (no payload).
- **Hooks:** one, `on_kanban_dispatch_tick` (at most every 30 s per mirror): settings, mirror path and token are resolved in the hook's profile scope, then the poll runs in a background thread with only those values.
- **Desktop page (`desktop/plugin.js`):** imports only `@hermes/plugin-sdk`, `react` and `react/jsx-runtime`; talks only to its own backend through `ctx.rest`; opens links with `ctx.os.openExternal`; registers one page, one sidebar row, one palette command and one settings page; polls its backend once a minute for the unread count and pop-ups; keeps its view choices and the pop-up setting in `ctx.storage`.
- **Commands run:** `token_command` (default `gh auth token`, set only in your config) when the profile has no token.
- **Core modules used:** `hermes_constants` (`get_hermes_home`, `get_default_hermes_root`), `hermes_cli.config` (`load_config_readonly`, `get_env_value`) and `hermes_cli.plugin_events.broadcast_plugin_event`. No private Hermes internals.

## Uninstall

`hermes plugins disable advanced-github`, switch its Desktop half off under Plugins, and delete `plugin-data/advanced-github/` in each profile home (and the root home if you used `shared_mirror`).

## License

MIT
