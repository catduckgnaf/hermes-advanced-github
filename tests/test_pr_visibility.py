import sqlite3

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
