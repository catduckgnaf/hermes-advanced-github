# Advanced GitHub for Hermes

This plugin combines GitHub activity with an optional Gitea source. See [README.md](README.md) for setup and [CHANGELOG.md](CHANGELOG.md) for released behavior.

## Changes that cross providers

- Start with `gitea.py` for Gitea notifications and Actions runs. Trace the result through `service.py` and `desktop/plugin.js` before changing the response shape.
- Keep the provider in the identity of a run or notification. The same repository name or numeric ID can exist on both hosts. Never send a credential to the other provider.
- Keep GitHub usable when Gitea is disabled or unavailable. Test partial failures with fixtures rather than a real inbox.
- When changing hide behavior, check both poll orders. A late response must not resurrect an item the user just hid. See `tests/test_hide_poll_order.py` and `tests/test_hide_signals.py`.

## Verification

- Check the Desktop module with `node --check --input-type=module < desktop/plugin.js`.
- With the sibling Hermes checkout prepared as in `.github/workflows/tests.yml`, run `../hermes-agent/.venv/bin/python -m pytest -q` from the plugin root.
- Catalog validation uses its own Hermes checkout. Keep `plugin.yaml` consistent with the plugin's actual capabilities. A catalog update is separate from this repository's PR.
