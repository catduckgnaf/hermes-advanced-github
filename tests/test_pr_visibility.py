import json
import sqlite3

import pytest

from advanced_github import core, service


def test_existing_database_migrates_without_dropping_rows(tmp_path):
    db = sqlite3.connect(tmp_path / 'github.db')
    db.executescript(core.SCHEMA.replace(", unhide_snapshot TEXT NOT NULL DEFAULT '{}'", ''))
    db.execute("INSERT INTO pr(key, repo, number) VALUES('a/b#1', 'a/b', 1)")
    db.execute("INSERT INTO meta VALUES('schema', 'old')")
    db.commit()
    db.close()
    m = core.Mirror(path=tmp_path, conf={})
    assert m.db.execute('SELECT key FROM pr').fetchone()[0] == 'a/b#1'
    assert 'unhide_snapshot' in {r[1] for r in m.db.execute('PRAGMA table_info(pr)')}
    assert 'snapshot' in {r[1] for r in m.db.execute('PRAGMA table_info(pr_visibility)')}
    m.close()


# The tables as earlier releases created them.
THREAD_2 = ("id TEXT PRIMARY KEY, repo TEXT NOT NULL, type TEXT, title TEXT, reason TEXT, unread INTEGER NOT NULL, "
            "updated_at REAL, last_read_at REAL, url TEXT, api_url TEXT, comment_url TEXT, private INTEGER NOT NULL DEFAULT 0")
PR_2 = ("key TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, title TEXT, url TEXT, author TEXT, state TEXT, "
        "draft INTEGER NOT NULL DEFAULT 0, ci TEXT, review TEXT, updated_at REAL, mine INTEGER NOT NULL DEFAULT 0, "
        "review_requested INTEGER NOT NULL DEFAULT 0, in_inbox INTEGER NOT NULL DEFAULT 0")
PR_3 = PR_2 + ", in_my_repos INTEGER NOT NULL DEFAULT 0"
THREAD_4 = THREAD_2 + ", source TEXT NOT NULL DEFAULT 'GitHub'"


@pytest.mark.parametrize("version, thread, pr", [("2", THREAD_2, PR_2), ("3", THREAD_2, PR_3), ("4", THREAD_4, PR_3)])
def test_every_released_schema_gets_all_current_columns(tmp_path, version, thread, pr):
    db = sqlite3.connect(tmp_path / 'github.db')
    db.executescript(f"CREATE TABLE thread({thread}); CREATE TABLE pr({pr}); CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);")
    db.execute("INSERT INTO pr(key, repo, number) VALUES('a/b#1', 'a/b', 1)")
    db.executemany("INSERT INTO meta VALUES(?, ?)", [('schema', version), ('modified', 'yesterday'), ('prs_at', '5')])
    db.commit()
    db.close()
    current = sqlite3.connect(':memory:')
    current.executescript(core.SCHEMA)
    m = core.Mirror(path=tmp_path, conf={})
    for table in ('thread', 'pr'):
        def columns(source):
            return {r[1] for r in source.execute(f'PRAGMA table_info({table})')}
        assert columns(m.db) == columns(current)
    assert m.db.execute('SELECT comments FROM pr').fetchone()[0] == '[]'
    assert not m.meta('modified') and not m._f('prs_at')
    m.close()


def test_shared_mirror_migration_checks_columns_under_write_lock(tmp_path, monkeypatch):
    db = sqlite3.connect(tmp_path / 'github.db')
    db.executescript(core.SCHEMA.replace(", unhide_snapshot TEXT NOT NULL DEFAULT '{}'", ''))
    db.close()
    connect = sqlite3.connect
    checked = []

    class CheckingConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql == 'PRAGMA table_info(pr)':
                checked.append(self.in_transaction)
            return super().execute(sql, *args, **kwargs)

    def checked_connect(*args, **kwargs):
        return connect(*args, factory=CheckingConnection, **kwargs)

    monkeypatch.setattr(core.sqlite3, 'connect', checked_connect)
    first = core.Mirror(path=tmp_path, conf={})
    second = core.Mirror(path=tmp_path, conf={})
    assert checked == [True, True]
    first.close()
    second.close()


def test_hide_saves_baseline_separately_from_later_mirror_rows(tmp_path):
    m = core.Mirror(path=tmp_path, conf={})
    activity = json.dumps({'activity': {'alice': '2026-01-01T00:00:00Z'}})
    m.db.execute("INSERT INTO pr(key,repo,number,state,ci,review,review_requested,unhide_snapshot) "
                 "VALUES(?,?,?,?,?,?,?,?)", ('a/b#1', 'a/b', 1, 'open', 'pending', 'approved', 0, activity))
    assert m.set_pr_visibility(['a/b#1'], True) == ['a/b#1']
    m.db.execute("UPDATE pr SET unhide_snapshot='{}',ci='success' WHERE key='a/b#1'")
    m.close()
    m = core.Mirror(path=tmp_path, conf={})
    saved = json.loads(m.db.execute("SELECT snapshot FROM pr_visibility WHERE key='a/b#1'").fetchone()[0])
    assert saved['activity'] == {'alice': '2026-01-01T00:00:00Z'}
    assert saved['ci'] == 'pending'
    assert saved['review'] == 'approved'
    assert not saved['review_requested']
    m.close()


def test_poll_compares_hidden_pr_to_hide_time_snapshot(tmp_path):
    m = core.Mirror(path=tmp_path, conf={})
    m.db.execute("INSERT INTO pr(key,repo,number,state,ci,review,review_requested,unhide_snapshot) "
                 "VALUES(?,?,?,?,?,?,?,?)", ('a/b#1', 'a/b', 1, 'open', 'pending', 'approved', 0, '{"activity": {}}'))
    m.set_pr_visibility(['a/b#1'], True)
    # A concurrent mirror writer may have already stored the latest poll row.
    m.db.execute("UPDATE pr SET ci='failure' WHERE key='a/b#1'")
    current = dict(m.db.execute("SELECT * FROM pr WHERE key='a/b#1'").fetchone())
    m._replace('pr', [current])
    assert 'a/b#1' not in m.hidden_pr_keys()
    m.close()


def test_visibility_persists_and_counts_exclude_hidden(tmp_path, monkeypatch):
    m = core.Mirror(path=tmp_path, conf={})
    m.db.execute("INSERT INTO pr(key,repo,number,state,mine) VALUES('a/b#1','a/b',1,'open',1)")
    m.db.execute("INSERT INTO thread(id,repo,type,unread,api_url) VALUES('1','a/b','PullRequest',1,'https://api.github.com/repos/a/b/pulls/1')")
    calls = []
    monkeypatch.setattr(service, 'broadcast', lambda: calls.append(True))
    assert service.pr_visibility(['a/b#1', 'a/b#1'], True, mirror=m)['changed'] == ['a/b#1']
    assert calls == [True]
    assert m.threads()[0]['pr']['hidden'] is True
    assert m.counts()['unread'] == 0
    m.close()
    m = core.Mirror(path=tmp_path, conf={})
    assert m.pull_requests()['maintainer'][0]['hidden'] is True
    assert service.pr_visibility(['a/b#1'], False, mirror=m)['changed'] == ['a/b#1']
    m.close()
