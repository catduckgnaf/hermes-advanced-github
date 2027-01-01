"""Replying to a comment: where it is posted, what is refused, and that it is never sent twice."""
import json
import urllib.error
from pathlib import Path

import pytest

from tests.test_github import core, gh, note, pr_node, service

ROOT = Path(__file__).resolve().parents[1]
REPO = "sample/app"


@pytest.fixture
def env(gh, tmp_path):
    """A mirror that knows pull request 7 and issue 1, and a GitHub that records what is posted."""
    fake, mirror, _ = gh
    mirror._replace("pr", [core.pr_row(pr_node(REPO, 7, "Invented request"))])
    mirror._replace_source("GitHub", [core.thread_row(note(12, REPO, "Issue", "Invented issue"))])

    class Env:
        posts, comment = [], {"id": 55, "pull_request_url": f"{core.API}/repos/{REPO}/pulls/7"}
        answer, read_status = (201, None), 200

        def send(self, number=7, body="Thanks", login="catduck", **kwargs):
            return service.reply(REPO, number, body, login, mirror=mirror, origins=book, **kwargs)

    book, out = core.Origins(tmp_path / "o.db"), Env()
    out.posts, out.mirror = [], mirror

    def fetch(method, url, headers, body):
        path = url[len(core.API):]
        if method == "POST":
            out.posts.append((path, json.loads(body)))
            if isinstance(out.answer, Exception):
                raise out.answer
            status, data = out.answer
            data = data if data is not None else {"id": 99, "body": json.loads(body)["body"], "user": {"login": "catduck"},
                                                  "created_at": "2026-12-20T12:00:00Z", "html_url": "https://github.com/x"}
            return status, {}, json.dumps(data).encode()
        if "/pulls/comments/" in path:
            return out.read_status, {}, json.dumps(out.comment).encode()
        return fake(method, url, headers, body)

    mirror.fetch = fetch
    return out


def test_a_conversation_reply_is_a_new_comment_with_the_exact_text(env):
    out = env.send(body="  Thanks\n")
    assert out["ok"] and out["comment"]["kind"] == "conversation" and out["comment"]["author"] == "catduck"
    assert env.posts == [(f"/repos/{REPO}/issues/7/comments", {"body": "  Thanks\n"})]


@pytest.mark.parametrize("extra, root", [({}, 55), ({"in_reply_to_id": 40}, 40)])
def test_an_inline_reply_goes_to_the_comment_that_started_the_thread(env, extra, root):
    env.comment = {**env.comment, **extra}
    assert env.send(comment=55)["comment"]["kind"] == "inline"
    assert env.posts == [(f"/repos/{REPO}/pulls/7/comments/{root}/replies", {"body": "Thanks"})]


def test_an_issue_reply_leaves_the_notification_unread(env):
    assert env.send(number=1, thread="12")["ok"]
    assert env.posts[0][0] == f"/repos/{REPO}/issues/1/comments"
    assert env.mirror.db.execute("SELECT unread FROM thread WHERE id='12'").fetchone()[0] == 1


def test_nothing_is_posted_when_the_request_is_not_valid(env):
    assert not env.send(body=" \n")["ok"]
    assert not env.send(body="x" * (core.REPLY_MAX_CHARS + 1))["ok"]
    assert "Unknown" in env.send(number=8)["message"]
    assert "Unknown" in env.send(number=7, thread="12")["message"]
    assert "no inline" in env.send(number=1, thread="12", comment=55)["message"]
    env.comment = {"id": 55, "pull_request_url": f"{core.API}/repos/{REPO}/pulls/70"}
    assert "not on this pull request" in env.send(comment=55)["message"]
    assert env.posts == []


def test_it_posts_only_as_the_login_the_button_named(env):
    for login in ("someone-else", ""):
        out = env.send(login=login)
        assert "Not posted" in out["message"] and out["login"] == "catduck"
    env.mirror.set_meta(login="someone-else", login_for="another token")  # a shared mirror, last used by another profile
    assert "Not posted" in env.send(login="someone-else")["message"]
    assert env.posts == []
    assert env.send()["ok"]


def test_the_same_text_is_not_posted_twice_but_another_reply_is(env):
    assert env.send()["ok"]
    assert "a moment ago" in env.send()["message"]
    assert env.send(body="One more thing")["ok"] and len(env.posts) == 2


def test_a_refused_reply_can_be_sent_again_at_once(env):
    env.answer = (403, {"message": "Locked"})
    assert "Locked" in env.send()["message"]
    env.answer = (307, {"message": "Moved"})
    assert "moved" in env.send()["message"]
    env.answer = (201, None)
    assert env.send()["ok"]


@pytest.mark.parametrize("answer", [core.GitHubUnconfirmed("GitHub unreachable: timed out"), (502, {}), (201, {})])
def test_an_unclear_answer_says_it_may_be_posted_and_is_not_sent_again(env, answer):
    env.answer = answer
    assert "may be posted" in env.send()["message"]
    assert "a moment ago" in env.send()["message"]
    assert len(env.posts) == 1


def test_a_failed_lookup_before_the_post_is_not_called_unconfirmed(env):
    env.read_status = 502
    assert "may be posted" not in env.send(comment=55)["message"] and env.posts == []


def test_a_network_failure_is_unconfirmed(monkeypatch):
    class Down:
        def open(self, *_a, **_k):
            raise urllib.error.URLError("down")
    monkeypatch.setattr(core, "_GITHUB_OPENER", Down())
    with pytest.raises(core.GitHubUnconfirmed):
        core.http_fetch("POST", f"{core.API}/x", {}, b"{}")


def test_only_the_page_route_can_post_a_reply():
    for name in ("auto.py", "cards.py", "runs.py", "__init__.py"):
        assert ".reply(" not in (ROOT / name).read_text(), name
    assert (ROOT / "dashboard" / "plugin_api.py").read_text().count("_service().reply(") == 1
