"""The repository filter on the Advanced Git page, run against the real ``desktop/plugin.js`` under node with a stubbed
SDK (skipped when node is not installed)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

HARNESS = r"""
import { __t } from './plugin.mjs'
const out = {}
const flat = n => n == null || typeof n !== 'object' ? [] : Array.isArray(n) ? n.flatMap(flat) : [n, ...flat(n.props?.children)]
const th = (id, repo, categories, unread = true, source = 'GitHub') => ({ id, repo, source, unread, categories: ['all', ...categories], updated_at: 1 })
const data = { unread: 5, category_unread: { all: 5, issues: 2, waiting: 2 }, sources: [{}, {}],
  categories: [{ id: 'all', label: 'All' }, { id: 'issues', label: 'Issues' }, { id: 'waiting', label: 'PRs waiting' }],
  threads: [th('1', 'sample/app', ['issues']), th('2', 'sample/app', []), th('3', 'sample/app', ['issues'], false),
    th('4', 'other/tool', ['issues']), th('gitea:n:5', 'sample/app', [], true, 'Gitea'), th('gitea:n:6', 'sample/app', [], true, 'Gitea')],
  pull_requests: { maintainer: [{ key: 'a', repo: 'far/away' }], my_repos: [{ key: 'b', repo: 'sample/app' }], review: [] } }
const calls = []
let answer = () => ({ ok: true })
const store = new Map()
const ctx = { rest: async (path, o) => { calls.push([path, o?.body]); return answer(o?.body) },
  storage: { get: (k, d) => (store.has(k) ? store.get(k) : d), set: (k, v) => store.set(k, v) } }
const chosen = []
const inbox = (repo, category = 'all') => flat(__t.Inbox({ ctx, data, category, setCategory: () => {}, repo, setRepo: v => chosen.push(v), view: 'unread' }))
const ids = tree => tree.filter(n => n.type === __t.Thread).map(n => n.props.t.id)
const tabs = tree => tree.find(n => n.type === __t.SegmentedControl).props.options.map(o => o.label)
const press = async tree => { calls.length = 0; await tree.find(n => n.type === __t.Button).props.onClick(); return [...calls] }
const label = tree => tree.find(n => n.type === __t.Button).props.children

out.options = inbox('all').filter(n => n.type === __t.SelectItem).map(n => [n.props.value, n.props.children])
out.gone = inbox('GitHub:gone/repo').filter(n => n.type === __t.SelectItem).map(n => n.props.value).includes('GitHub:gone/repo')
inbox('all').find(n => n.type === __t.Select).props.onValueChange('GitHub:other/tool'); out.chosen = chosen
out.all = [ids(inbox('all')), tabs(inbox('all')), label(inbox('all'))]
out.one = [ids(inbox('GitHub:sample/app')), tabs(inbox('GitHub:sample/app')), label(inbox('GitHub:sample/app'))]
out.oneIssues = ids(inbox('GitHub:sample/app', 'issues'))
out.gitea = ids(inbox('Gitea:sample/app'))
const waiting = inbox('GitHub:sample/app', 'waiting').find(n => n.type === __t.PullRequests).props
out.waiting = Object.values(waiting.data.pull_requests).flat().map(p => p.key)
out.empty = inbox('GitHub:gone/repo').find(n => n.type === __t.EmptyState).props.description
out.readAll = await press(inbox('all'))
out.readOne = await press(inbox('GitHub:sample/app'))
out.readGitea = await press(inbox('Gitea:sample/app'))
answer = body => (body?.thread === 'gitea:n:5' ? { ok: false, message: 'refused' } : { ok: true })
calls.length = 0
out.partial = await __t.readRepo(ctx, 'Gitea:sample/app', data.threads.filter(t => t.source === 'Gitea'))
out.partialTried = calls.length

const page = saved => {
  store.clear(); if (saved !== undefined) store.set('repo', saved)
  globalThis.__data = data; globalThis.__query = null
  return flat(__t.GitHubPage({ ctx })).find(n => n.type === __t.Inbox).props
}
page('GitHub:sample/app').setRepo('Gitea:sample/app'); out.saved = store.get('repo')
out.restored = [page('GitHub:sample/app').repo, page('nonsense').repo, page(7).repo, page().repo]
calls.length = 0; await globalThis.__query.queryFn(); out.asks = [calls[0][0], globalThis.__query.queryKey]
console.log(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("repo_filter")
    names = [n.strip() for n in re.search(r"import\s*\{([^}]*)\}\s*from\s*'@hermes/plugin-sdk'", SRC).group(1).split(",") if n.strip()]
    special = {
        "atom": "v => { let x = v; return { get: () => x, set: n => { x = n } } }",
        "useValue": "a => a?.get?.()",
        "useQuery": "o => { globalThis.__query = o; return { data: globalThis.__data } }",
        "useMutation": "o => ({ isPending: false, mutate: async v => o.onSuccess?.(await o.mutationFn(v)) })",
        "host": "{ notify() {}, notifyError() {} }",
        "queryClient": "{ invalidateQueries() {} }",
    }
    (tmp / "sdk.mjs").write_text("\n".join(
        f"export const {n} = " + special.get(n, repr(n) if n.endswith("_AREA") else f"function {n}() {{ return null }}") for n in names))
    (tmp / "react.mjs").write_text("export const useState = v => [typeof v === 'function' ? v() : v, () => {}]")
    (tmp / "jsx.mjs").write_text("export const jsx = (type, props, key) => ({ type, props, key }); export const jsxs = jsx")
    source = (SRC.replace("'@hermes/plugin-sdk'", "'./sdk.mjs'").replace("from 'react'", "from './react.mjs'")
              .replace("'react/jsx-runtime'", "'./jsx.mjs'"))
    source += ("\nexport const __t = { Inbox, GitHubPage, PullRequests, Thread, readRepo, Button, EmptyState, SegmentedControl, "
               "Select, SelectItem }\n")
    (tmp / "plugin.mjs").write_text(
        "globalThis.document = { createElement: () => ({ remove() {} }), head: { append() {} } }\n" + source)
    (tmp / "run.mjs").write_text(HARNESS)
    done = subprocess.run(["node", "run.mjs"], cwd=tmp, text=True, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_list_offers_every_repository_in_view(page):
    assert page["options"] == [["all", "All repositories"], ["GitHub:far/away", "far/away"], ["GitHub:other/tool", "other/tool"],
                               ["Gitea:sample/app", "sample/app (Gitea)"], ["GitHub:sample/app", "sample/app (GitHub)"]]
    assert page["gone"] and page["chosen"] == ["GitHub:other/tool"]


def test_one_repository_filters_rows_counts_and_waiting_pull_requests(page):
    assert page["all"] == [["1", "2", "3", "4", "gitea:n:5", "gitea:n:6"], ["All 5", "Issues 2", "PRs waiting 2"], "Mark all read"]
    assert page["one"] == [["1", "2", "3"], ["All 2", "Issues 1", "PRs waiting 1"], "Mark repository read"]
    assert page["oneIssues"] == ["1", "3"] and page["gitea"] == ["gitea:n:5", "gitea:n:6"]
    assert page["waiting"] == ["b"] and page["empty"] == "Nothing from gone/repo in this view."


def test_mark_read_touches_only_the_chosen_repository(page):
    assert page["readAll"] == [["/read-all", {}]]
    assert page["readOne"] == [["/read-all", {"repo": "sample/app"}]]
    assert page["readGitea"] == [["/act", {"thread": "gitea:n:5", "action": "read"}], ["/act", {"thread": "gitea:n:6", "action": "read"}]]
    assert page["partialTried"] == 2
    assert page["partial"] == {"ok": False, "message": "1 of 2 were not marked read: refused"}


def test_the_choice_is_remembered_and_a_bad_one_is_ignored(page):
    assert page["saved"] == "Gitea:sample/app"
    assert page["restored"] == ["GitHub:sample/app", "all", "all", "all"]
    assert page["asks"] == ["/items?view=unread&category=all", ["advanced-github", "items", "unread"]]
