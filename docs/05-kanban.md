# Kanban cards

With Advanced Inbox enabled, a pull request a Kanban worker opens with `gh pr create` is linked to that worker's card. This only happens when `card_updates` is `auto` in the worker's own profile as well as in the profile whose gateway runs the board. `off` disables it. The default is `auto`.

About every two minutes, the gateway that runs the board reads the linked pull requests and reports what is new.

| On the pull request | Card still open | Card done, archived or gone |
| --- | --- | --- |
| CI failed, a review, a comment | A comment on the card | One Inbox notice per pull request, updated in place |
| CI passed, merged, closed | A comment on the card | Nothing |

- One comment per card and check, with the pull request, a short head, the event and the login. Never the text of a comment or review.
- Activity by the token's own login is skipped, because that is what the workers post. A review by a configured reviewer (`review_account` or `review_accounts`) always counts.
- When the card is parked on an Advanced Kanban wait for the same event, that wait reports it. If the wait never does, the event is commented once the wait is gone.
- It only comments. It never unblocks, reopens or moves a card.
- A merged or closed pull request is followed for three more days, in case of a late comment. At most 40 linked pull requests are read per check, least recently read first.

The Inbox notice, when the card is already finished, is one command: that profile's `plugins/advanced-inbox/inbox_spool.py notify`, with `--route inbox`, and an environment of only `HERMES_HOME` (and `ADVANCED_INBOX_DIR` when that is set). No token.

## Link one yourself

```bash
hermes advanced-github link owner/repo#N <card> --board <board>
```

The card has to exist on that board. The board defaults to `default`. What is on the pull request now is the baseline; later activity is what gets reported. Run `hermes advanced-github link` with no arguments to list the links.

`cards.db` is always under the root home, because the board is shared by every profile. It holds, for each linked pull request, its card, board and profile, and the ids, logins, states and times of activity not delivered yet. Deleting it drops the links. It does not touch the board.

## See also

[Merge and automation](03-merge.md), [Settings](06-settings.md).
