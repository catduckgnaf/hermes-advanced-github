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

const selected = {}
for (const t of data.threads.slice(0, 2)) {
  t.type = 'Issue'; t.number = Number(t.id); t.comment_key = `${t.repo}#${t.number}`
  selected[`GitHub:${t.repo.toLowerCase()}#${t.number}:issue`] = true
}
answer = body => { if (body?.thread === '1') throw new Error('network failure'); return { ok: true } }
calls.length = 0; globalThis.__errors = []; globalThis.__invalidations = 0
const bulkTree = flat(__t.Inbox({ ctx, data, category: 'all', setCategory: () => {}, repo: 'all', setRepo: () => {}, view: 'unread', selected, toggle: () => {}, clearSelection: () => {} }))
await bulkTree.find(n => n.type === __t.Button && n.props.children === 'Mark done').props.onClick()
out.bulk = { calls: [...calls], errors: globalThis.__errors, invalidations: globalThis.__invalidations }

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
        "host": "{ notify() {}, notifyError(err, message) { globalThis.__errors.push([err.message, message]) } }",
        "queryClient": "{ invalidateQueries() { globalThis.__invalidations++ } }",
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


def test_bulk_actions_continue_after_a_thrown_request_and_invalidate(page):
    assert page["bulk"] == {
        "calls": [["/act", {"thread": "1", "action": "done"}], ["/act", {"thread": "2", "action": "done"}]],
        "errors": [["network failure", "Could not mark sample/app#1 done."]],
        "invalidations": 1,
    }




# These exercises render the real inbox and its row components, not an imitation
# of the visibility filtering. The fake server returns only keys it changed.
VISIBILITY_HARNESS = r"""
import { __t } from './plugin.mjs'
const calls = []
const pr = (number, hidden = false) => ({ key: `acme/app#${number}`, repo: 'acme/app', number,
  title: `PR ${number}`, state: 'open', hidden, updated_at: 1 })
const thread = (number, hidden, ci) => ({ id: String(number), source: 'GitHub', repo: 'acme/app',
  title: `Thread ${number}`, reason: 'mention', unread: true, categories: ['all', ci === 'failure' ? 'red' : 'green'], updated_at: 1,
  pr: { ...pr(number, hidden), ci } })
const data = { unread: 3, category_unread: { all: 3, waiting: 3 }, sources: [{}],
  categories: [{ id: 'all', label: 'All' }, { id: 'waiting', label: 'PRs waiting' }],
  threads: [thread(1, false, 'failure'), thread(2, false, 'success'), thread(3, true, 'success')],
  pull_requests: { maintainer: [pr(1), pr(3, true)], my_repos: [pr(2)], review: [] } }
const ctx = { rest: async (path, options) => {
  calls.push([path, options?.method, options?.body])
  // Model a concurrent hide of #2: it was requested but wasn't changed.
  return { ok: true, changed: options?.body?.hidden ? ['acme/app#1'] : options?.body?.keys }
}, storage: { get: (_, d) => d, set() {} } }
const flat = n => n == null || typeof n !== 'object' ? [] : Array.isArray(n) ? n.flatMap(flat) : [n, ...flat(n.props?.children)]
const expand = nodes => flat(nodes).flatMap(n => [n, ...([__t.PullRequests, __t.PullRequest, __t.Thread].includes(n.type)
  ? expand(n.type(n.props)) : [])])
const inbox = (view, category, repo = 'all') => {
  globalThis.__cursor = 0
  return expand(__t.Inbox({ ctx, data, view, category, repo, setRepo() {}, setCategory() {} }))
}
const buttons = tree => tree.filter(n => n.type === __t.Button)
const text = n => typeof n === 'string' ? n : Array.isArray(n) ? n.map(text).join(' ') : text(n?.props?.children || '')
const button = (tree, pattern) => {
  const b = buttons(tree).find(n => pattern.test(text(n.props.children)) || pattern.test(n.props['aria-label'] || ''))
  if (!b) throw Error(`Missing ${pattern}; got ${buttons(tree).map(n => text(n.props.children)).join(', ')}`)
  return b
}
const click = async b => { await b.props.onClick({ stopPropagation() {}, preventDefault() {} }); await Promise.resolve() }
const labels = tree => tree.find(n => n.type === __t.SegmentedControl).props.options.map(o => o.label)
const rows = tree => tree.filter(n => n.type === __t.Thread).map(n => n.props.t.id)
const waiting = tree => tree.filter(n => n.type === __t.PullRequest).map(n => n.props.pr.key)
const out = {}
out.unread = { rows: rows(inbox('unread', 'all')), waiting: waiting(inbox('unread', 'waiting')),
  labels: labels(inbox('unread', 'all')) }
out.all = { rows: rows(inbox('all', 'all')), waiting: waiting(inbox('all', 'waiting')) }
out.repoLabels = labels(inbox('unread', 'all', 'GitHub:acme/app'))
out.hiddenNotes = ['waiting', 'red', 'green'].map(category => text(inbox('unread', category)))
// A waiting row and both red/green notification rows must expose the same action.
for (const [category, key] of [['waiting', 'acme/app#1'], ['red', '1'], ['green', '2']]) {
  calls.length = 0
  const tree = inbox('all', category)
  const row = tree.find(n => category === 'waiting' ? n.type === __t.PullRequest && n.props.pr.key === key
    : n.type === __t.Thread && n.props.t.id === key)
  await click(button(expand(row), /^hide$/i))
  ;(out.single ||= []).push(calls.filter(c => c[0] === '/pr-visibility'))
}
calls.length = 0
const hiddenRow = inbox('all', 'waiting').find(n => n.type === __t.PullRequest && n.props.pr.key === 'acme/app#3')
await click(button(expand(hiddenRow), /^unhide$/i))
out.unhide = calls.filter(c => c[0] === '/pr-visibility')
calls.length = 0
await click(button(inbox('unread', 'waiting'), /hide all/i))
// React state set by the bulk action is visible on the next render.
await click(button(inbox('unread', 'waiting'), /undo/i))
out.bulk = calls.filter(c => c[0] === '/pr-visibility')
console.log(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def visibility(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pr_visibility")
    names = [n.strip() for n in re.search(r"import\s*\{([^}]*)\}\s*from\s*'@hermes/plugin-sdk'", SRC).group(1).split(",") if n.strip()]
    special = {
        "atom": "v => { let x = v; return { get: () => x, set: n => { x = n } } }",
        "useValue": "a => a?.get?.()",
        "useMutation": "o => ({ isPending: false, mutate: async v => o.onSuccess?.(await o.mutationFn(v), v) })",
        "host": "{ notify() {}, notifyError() {} }",
        "queryClient": "{ invalidateQueries() {} }",
    }
    (tmp / "sdk.mjs").write_text("\n".join(
        f"export const {n} = " + special.get(n, repr(n) if n.endswith("_AREA") else f"function {n}() {{ return null }}") for n in names))
    (tmp / "react.mjs").write_text("""
const state = []
export const useState = v => {
  const i = globalThis.__cursor++
  if (!(i in state)) state[i] = typeof v === 'function' ? v() : v
  return [state[i], n => { state[i] = typeof n === 'function' ? n(state[i]) : n }]
}
""")
    (tmp / "jsx.mjs").write_text("export const jsx = (type, props, key) => ({ type, props, key }); export const jsxs = jsx")
    source = (SRC.replace("'@hermes/plugin-sdk'", "'./sdk.mjs'").replace("from 'react'", "from './react.mjs'")
              .replace("'react/jsx-runtime'", "'./jsx.mjs'"))
    source += "\nexport const __t = { Inbox, PullRequests, PullRequest, Thread, Button, SegmentedControl }\n"
    (tmp / "plugin.mjs").write_text(
        "globalThis.document = { createElement: () => ({ remove() {} }), head: { append() {} } }\n" + source)
    (tmp / "run.mjs").write_text(VISIBILITY_HARNESS)
    done = subprocess.run(["node", "run.mjs"], cwd=tmp, text=True, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_hidden_prs_are_excluded_from_unread_rows_waiting_and_counts(visibility):
    assert visibility["unread"]["rows"] == ["1", "2"]
    assert set(visibility["unread"]["waiting"]) == {"acme/app#1", "acme/app#2"}
    assert visibility["unread"]["labels"] == ["All 2", "PRs waiting 2"]
    assert visibility["repoLabels"] == ["All 2", "PRs waiting 2"]


def test_hidden_count_is_specific_to_the_current_view(visibility):
    waiting, red, green = visibility["hiddenNotes"]
    assert "1 hidden" in waiting
    assert "1 hidden" not in red
    assert "1 hidden" in green


def test_all_view_allows_finding_hidden_prs(visibility):
    assert visibility["all"]["rows"] == ["1", "2", "3"]
    assert set(visibility["all"]["waiting"]) == {"acme/app#1", "acme/app#2", "acme/app#3"}


def test_waiting_and_red_green_threads_can_hide_and_hidden_rows_can_unhide(visibility):
    for number, requests in zip((1, 1, 2), visibility["single"]):
        assert requests == [["/pr-visibility", "POST", {"keys": [f"acme/app#{number}"], "hidden": True}]]
    assert visibility["unhide"] == [["/pr-visibility", "POST", {"keys": ["acme/app#3"], "hidden": False}]]


def test_bulk_undo_restores_only_keys_the_server_changed(visibility):
    hide, undo = visibility["bulk"]
    assert hide[0:2] == ["/pr-visibility", "POST"]
    assert hide[2]["hidden"] is True
    assert set(hide[2]["keys"]) == {"acme/app#1", "acme/app#2"}
    assert undo == ["/pr-visibility", "POST", {"keys": ["acme/app#1"], "hidden": False}]