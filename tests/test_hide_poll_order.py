"""Rules for a hidden pull request: only a poll that started after the hide may end it, the newest poll owns the
mirror, and an attention signal is a change since the last poll, not since the hide."""
import pytest

from tests.test_github import core, gh, pr_node  # noqa: F401 (gh is a fixture)

KEY = "sample/app#7"


def start(mirror, node, **fields):
    mirror.set_meta(login="owner")
    mirror._replace("pr", [{**core.pr_row(node), **fields}])
    mirror.set_pr_visibility([KEY], True)


def poll(mirror, monkeypatch, node, now=1, during=None):
    def graphql(query, variables):
        if during:
            during()
        return {"mine": {"nodes": [node]}}

    monkeypatch.setattr(mirror, "_graphql", graphql)
    mirror._poll_prs(now)


def test_an_older_poll_landing_last_does_not_overwrite_a_newer_one(gh, monkeypatch):
    _, mirror, _ = gh
    older = pr_node("sample/app", 7, "Invented request", review="REVIEW_REQUIRED")
    newer = pr_node("sample/app", 7, "Invented request", review="APPROVED")

    poll(mirror, monkeypatch, older, during=lambda: poll(mirror, monkeypatch, newer))
    assert mirror.pr_row("sample/app", 7)["review"] == "approved"


def test_ci_failing_again_after_recovering_unhides(gh, monkeypatch):
    _, mirror, _ = gh
    start(mirror, pr_node("sample/app", 7, "Invented request", ci="FAILURE"))
    poll(mirror, monkeypatch, pr_node("sample/app", 7, "Invented request", ci="SUCCESS"), 1)
    assert KEY in mirror.hidden_pr_keys()
    poll(mirror, monkeypatch, pr_node("sample/app", 7, "Invented request", ci="FAILURE"), 2)
    assert KEY not in mirror.hidden_pr_keys()


def test_review_requested_again_after_being_withdrawn_unhides(gh, monkeypatch):
    _, mirror, _ = gh
    node = pr_node("sample/app", 7, "Invented request")
    start(mirror, node, review_requested=1)
    poll(mirror, monkeypatch, node, 1)
    assert KEY in mirror.hidden_pr_keys()
    node["reviewRequests"] = {"nodes": [{"requestedReviewer": {"login": "owner"}}]}
    poll(mirror, monkeypatch, node, 2)
    assert KEY not in mirror.hidden_pr_keys()


@pytest.mark.parametrize("snapshot", ["{}", '{"activity": {}, "reviews": {}}'])
def test_old_activity_first_seen_after_the_hide_does_not_unhide(gh, monkeypatch, snapshot):
    """A migrated row has no activity yet, and a failed thread page leaves some out."""
    _, mirror, _ = gh
    node = pr_node("sample/app", 7, "Invented request")
    start(mirror, node, unhide_snapshot=snapshot)
    node["activityReviews"] = {"nodes": [{"submittedAt": "2026-12-01T00:00:00Z", "author": {"login": "reviewer"}}]}
    poll(mirror, monkeypatch, node)
    assert KEY in mirror.hidden_pr_keys()


def test_team_review_request_in_an_owned_repository_is_kept(gh, monkeypatch):
    """The search knows about team requests; the pull request's own reviewer list only names users."""
    _, mirror, _ = gh
    mirror.set_meta(login="owner")
    node = pr_node("sample/app", 7, "Invented request")
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"review": {"nodes": [node]}, "owned": {"nodes": [node]}})
    mirror._poll_prs(1)
    assert mirror.pr_row("sample/app", 7)["review_requested"] == 1


def test_a_hidden_pull_request_missing_from_one_poll_can_still_come_back(gh, monkeypatch):
    """GitHub can answer null for one pull request; without its row the hide could never be polled or undone."""
    _, mirror, _ = gh
    start(mirror, pr_node("sample/app", 7, "Invented request", ci="SUCCESS"))
    monkeypatch.setattr(mirror, "_graphql", lambda query, variables: {"mine": {"nodes": []}, "t0": {"pullRequest": None}})
    mirror._poll_prs(1)
    assert mirror.prs()[KEY]["hidden"]
    poll(mirror, monkeypatch, pr_node("sample/app", 7, "Invented request", ci="FAILURE"), 2)
    assert not mirror.prs()[KEY]["hidden"]
    mirror.set_pr_visibility([KEY], True)
    mirror._graphql = lambda query, variables: {}
    mirror._poll_prs(3)
    assert mirror.set_pr_visibility([KEY], False) == [KEY]
