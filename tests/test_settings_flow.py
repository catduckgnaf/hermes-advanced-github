"""Pop-up suppression when Advanced Inbox is on, and the Settings screen's Save and Cancel, run against the real
``desktop/plugin.js`` under node with a stubbed SDK (skipped when node is not installed)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "desktop" / "plugin.js").read_text()
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

HARNESS = r"""
import plugin, { __t } from './plugin.mjs'
import { host } from './sdk.mjs'
const out = {}
const store = new Map()
const mkctx = (extra = {}) => ({
  storage: { get: (k, d) => (store.has(k) ? store.get(k) : d), set: (k, v) => { store.set(k, v) } },
  register: () => () => {}, registerMany: () => () => {}, registerSettingsPage: () => () => {},
  onDispose: () => {}, onEvent: () => () => {}, os: { notify: () => {} }, rest: () => Promise.resolve({}),
  setInterval: () => 0, ...extra })

// ---- detection and the suppression matrix -----------------------------------------------------------------
const states = {}
for (const [name, value] of [['on', { 'advanced-inbox': true }], ['off', {}], ['declined', { 'advanced-inbox': false }]]) {
  host.pluginDecisions = { get: () => value, subscribe: () => () => {} }
  states[name] = __t.inboxState()
}
host.pluginDecisions = undefined; states.noMap = __t.inboxState()
host.pluginDecisions = { get: () => { throw new Error('x') } }; states.throws = __t.inboxState()
out.states = states
const t = { reason: 'review_requested' }, noise = { reason: 'subscribed' }
out.matrix = {}
for (const pref of ['auto', 'suppress', 'keep']) for (const st of ['on', 'off', 'unknown'])
  out.matrix[pref + ':' + st] = __t.popupFor(t, 'important', pref, st)
out.modes = { off: __t.popupFor(t, 'off', 'keep', 'off'), importantNoise: __t.popupFor(noise, 'important', 'keep', 'off'),
  everythingNoise: __t.popupFor(noise, 'everything', 'keep', 'off'), everythingSuppressed: __t.popupFor(noise, 'everything', 'auto', 'on') }

// ---- the watcher end to end: what reaches ctx.os.notify -----------------------------------------------------
let rows = [], decisions = { 'advanced-inbox': true }, tick, notified = []
host.pluginDecisions = { get: () => decisions, subscribe: () => () => {} }
store.clear()
const ctx = mkctx({ os: { notify: n => notified.push(n.title) }, setInterval: fn => { tick = fn; return 0 },
  rest: () => Promise.resolve({ unread: rows.length, threads: rows }) })
const th = (id, reason = 'review_requested') => ({ id, updated_at: '1', title: id, repo: 'o/r', reason })
const pass = async () => { await tick(); }
rows = [th('seed')]; plugin.register(ctx); await new Promise(r => setTimeout(r, 20))
rows = [th('seed'), th('a')]; await pass(); out.inboxOnAuto = notified.slice()           // suppressed
decisions = {}; rows = [th('seed'), th('a'), th('b')]; await pass(); out.inboxOffAuto = notified.slice()  // shown
ctx.storage.set('inboxPopups', 'x'); __t.saveSettings(ctx, { popups: 'important', inboxPopups: 'suppress' })
rows = [...rows, th('c')]; await pass(); out.alwaysHide = notified.slice()                   // hidden though off
__t.saveSettings(ctx, { popups: 'important', inboxPopups: 'keep' }); decisions = { 'advanced-inbox': true }
rows = [...rows, th('d')]; await pass(); out.alwaysShow = notified.slice()                  // shown though on
__t.saveSettings(ctx, { popups: 'off', inboxPopups: 'keep' })
rows = [...rows, th('e')]; await pass(); out.popupsOff = notified.slice()
out.bad = __t.saveSettings(ctx, { popups: 'loud', inboxPopups: 'sometimes' })               // sanitised
out.badStored = [store.get('popups'), store.get('inboxPopups')]

// ---- Settings screen: draft, Save, Cancel, Back --------------------------------------------------------------
store.clear(); host.notified = []
const closed = []
const form = mkctx()
const slots = []; let idx = 0
globalThis.__hooks = { useState: init => { const i = idx++; if (!(i in slots)) slots[i] = typeof init === 'function' ? init() : init
  return [slots[i], v => { slots[i] = typeof v === 'function' ? v(slots[i]) : v }] } }
const render = () => { idx = 0; return __t.SettingsForm({ ctx: form, onClose: () => closed.push(1) }) }
const walk = (n, fn) => { if (n && typeof n === 'object') { fn(n); [].concat(n.props?.children ?? []).forEach(c => walk(c, fn)) } }
const find = (tree, pred) => { const hits = []; walk(tree, n => { if (pred(n)) hits.push(n) }); return hits }
const button = (tree, label) => find(tree, n => n.type === __t.Button && n.props.children === label)[0]
const segs = tree => find(tree, n => n.type === __t.SegmentedControl)
const snap = tree => ({ saveDisabled: !!button(tree, 'Save').props.disabled, editDisabled: !!button(tree, 'Edit in Settings').props.disabled,
  confirm: find(tree, n => n.type === __t.ConfirmDialog).length })
let tree = render(); out.initial = snap(tree)
segs(tree)[0].props.onChange('everything'); segs(tree)[1].props.onChange('keep'); tree = render()
out.dirty = { ...snap(tree), storedPopups: store.get('popups') ?? null, storedInbox: store.get('inboxPopups') ?? null }
button(tree, 'Cancel').props.onClick(); tree = render()
out.cancelled = { ...snap(tree), closed: closed.length, storedPopups: store.get('popups') ?? null, storedInbox: store.get('inboxPopups') ?? null,
  shown: [segs(tree)[0].props.value, segs(tree)[1].props.value] }
segs(tree)[0].props.onChange('off'); tree = render()
button(tree, 'Back').props.onClick(); tree = render()
out.backDirty = { confirm: snap(tree).confirm, closed: closed.length, stored: store.get('popups') ?? null }
find(tree, n => n.type === __t.ConfirmDialog)[0].props.onConfirm(); tree = render()
out.discarded = { closed: closed.length, stored: store.get('popups') ?? null, shown: segs(tree)[0].props.value }
button(tree, 'Back').props.onClick(); out.backClean = { closed: closed.length }
segs(tree)[0].props.onChange('everything'); segs(tree)[1].props.onChange('suppress'); tree = render()
button(tree, 'Save').props.onClick(); tree = render()
out.saved = { closed: closed.length, storedPopups: store.get('popups'), storedInbox: store.get('inboxPopups'), toasts: host.notified.length,
  shown: [segs(tree)[0].props.value, segs(tree)[1].props.value], saveDisabled: !!button(tree, 'Save').props.disabled }
// Settings page rendered under Hermes Settings (no onClose) still offers Edit in Settings -> pluginSettingsHref.
host.navigated = []
idx = 0
const standalone = __t.SettingsForm({ ctx: form })
const editBtn = button(standalone, 'Edit in Settings')
if (editBtn) editBtn.props.onClick()
out.standaloneEdit = { present: !!editBtn, backPresent: !!button(standalone, 'Back'), navigated: host.navigated }
// Non-draft PR with numeric 0 must not leak a literal 0 child into PrBadges.
out.badgesNumericDraft = __t.PrBadges({ pr: { state: 'open', draft: 0, ci: 'success', review: '' } })
  .filter(x => x !== false && x !== null && x !== undefined)
  .map(x => (typeof x === 'object' ? x.props?.children : x))

// ---- comment panel: preview and expanded limits are independent, and a failed load is retried ---------------
const cs = []; let ci = 0
globalThis.__hooks = { useState: init => { const i = ci++; if (!(i in cs)) cs[i] = init; return [cs[i], v => { cs[i] = v }] } }
const long = 'x'.repeat(5000)
let answer = { ok: false, message: 'GitHub said no' }, loads = 0
const cctx = mkctx({ rest: () => { loads++; return Promise.resolve(answer) } })
const panel = () => { ci = 0; return __t.CommentPanel({ ctx: cctx, repo: 'sample/app', number: 7, preview: { author: 'reviewer-a', body: long } }) }
const count = (tree, cls) => find(tree, n => n.props?.className === cls).map(n => (String(n.props.children).match(/x+/) || [''])[0].length)
const toggle = async () => { await find(panel(), n => 'aria-expanded' in (n.props || {}))[0].props.onClick() }
out.panelClosed = count(panel(), 'agh-comment-preview')
await toggle(); out.panelError = find(panel(), n => n.props?.className === 'agh-note').map(n => n.props.children)
await toggle(); answer = { ok: true, comments: [{ kind: 'review', author: 'reviewer-a', body: long, url: '' }] }
await toggle(); out.panelOpen = { preview: count(panel(), 'agh-comment-preview'), body: count(panel(), 'agh-comment-body'),
  cut: String(find(panel(), n => n.props?.className === 'agh-comment-body')[0]?.props.children).endsWith(' [cut]'), loads }
await toggle(); await toggle(); out.panelLoadsAfterReopen = loads

// ---- replying: the draft outlives the row, errors keep it, and only Post sends -------------------------------
const posts = []
let reply = { ok: false, message: 'GitHub said 403' }
const rctx = mkctx({ rest: (path, opts) => {
  if (!opts) return Promise.resolve({ ok: true, login: 'catduck', comments: [
    { kind: 'inline', id: 55, author: 'reviewer-a', body: 'nit', url: 'u1' }, { kind: 'conversation', id: null, author: 'reviewer-b', body: 'hi', url: 'u2' }] })
  posts.push([path, opts.method, opts.body]); return reply instanceof Error ? Promise.reject(reply) : Promise.resolve(reply) } })
const rpanel = () => { ci = 0; return __t.CommentPanel({ ctx: rctx, repo: 'sample/app', number: 8, thread: '12' }) }
const box = () => find(rpanel(), n => n.type === __t.ReplyBox)[0]?.props
const replies = () => find(rpanel(), n => n.type === __t.Button && n.props.children === 'Reply')
const postButton = () => find(__t.ReplyBox(box()), n => n.type === __t.Button)[0].props
const remount = () => { cs.length = 0 }
remount()
await find(rpanel(), n => 'aria-expanded' in (n.props || {}))[0].props.onClick()
const r = out.reply = { buttons: replies().length }
replies()[1].props.onClick()
r.conversation = { text: box().draft.text, label: postButton().children, disabled: postButton().disabled, otherButtons: replies().length }
box().cancel(); r.cancelled = box() === undefined
replies()[0].props.onClick(); r.inlineStart = box().draft.text
box().change('Fixed.'); remount(); r.afterRemount = box().draft.text
await box().post(); r.refused = { text: box().draft.text, error: box().draft.error }
reply = { ok: false, login: 'other', message: 'Not posted' }; await box().post(); r.relabelled = postButton().children
reply = { ok: false, login: 'catduck', message: 'Not posted' }; await box().post(); posts.splice(1)
reply = new Error('offline'); await box().post(); r.lost = { text: box().draft.text, error: box().draft.error }
reply = { ok: true, comment: { kind: 'inline', id: 56, author: 'catduck', body: 'Fixed.', url: 'u3' } }
const twice = [box().post(), box().post()]; await Promise.all(twice)
r.done = { open: box() !== undefined, first: find(rpanel(), n => n.props?.className === 'agh-comment-body')[0].props.children }
r.posts = posts
console.log(JSON.stringify(out))
"""


def _run(tmp_path):
    names = [n.strip() for n in re.search(r"import\s*\{([^}]*)\}\s*from\s*'@hermes/plugin-sdk'", SRC).group(1).split(",") if n.strip()]
    areas = {"ROUTES_AREA": "routes", "PALETTE_AREA": "palette", "SIDEBAR_NAV_AREA": "nav"}
    lines = []
    for n in names:
        if n in areas:
            lines.append(f"export const {n} = {areas[n]!r}")
        elif n == "atom":
            lines.append("export const atom = v => { let x = v; return { get: () => x, set: n => { x = n } } }")
        elif n == "useValue":
            lines.append("export const useValue = a => a.get()")
        elif n == "useQuery":
            lines.append("export const useQuery = () => ({ data: { ok: true, token_set: true, fields: [{ key: 'poll_seconds', label: 'Poll', value: 60 }] } })")
        elif n == "host":
            lines.append("export const host = { navigated: [], navigate(p) { host.navigated.push(p) }, notified: [], notify(m) { host.notified.push(m) }, notifyError() {} }")
        elif n == "queryClient":
            lines.append("export const queryClient = { invalidateQueries() {} }")
        elif n == "pluginSettingsHref":
            lines.append("export const pluginSettingsHref = id => '/settings?plugin=' + id")
        else:
            lines.append(f"export const {n} = function {n}() {{ return null }}")
    (tmp_path / "sdk.mjs").write_text("\n".join(lines))
    (tmp_path / "react.mjs").write_text("export const useState = (...a) => globalThis.__hooks.useState(...a)")
    (tmp_path / "jsx.mjs").write_text("export const jsx = (type, props, key) => ({ type, props, key }); export const jsxs = jsx")
    source = (SRC.replace("'@hermes/plugin-sdk'", "'./sdk.mjs'").replace("from 'react'", "from './react.mjs'")
              .replace("'react/jsx-runtime'", "'./jsx.mjs'"))
    source += ("\nimport * as __sdk from './sdk.mjs'\nexport const __t = { readSettings, settingsDirty, saveSettings, inboxState, suppressedByInbox, "
               "popupFor, PrBadges, CommentPanel, ReplyBox, SettingsForm, Button: __sdk.Button, SegmentedControl: __sdk.SegmentedControl, ConfirmDialog: __sdk.ConfirmDialog }\n")
    (tmp_path / "plugin.mjs").write_text("globalThis.document = { createElement: () => ({ remove() {} }), head: { append() {} } }\n" + source)
    (tmp_path / "run.mjs").write_text(HARNESS)
    done = subprocess.run(["node", "run.mjs"], cwd=tmp_path, text=True, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("settings"))


@needs_node
def test_inbox_detection_uses_the_read_only_plugin_decisions_map(run):
    assert run["states"] == {"on": "on", "off": "off", "declined": "off", "noMap": "unknown", "throws": "unknown"}
    # supported API only: the map the SDK documents, never a DOM, storage or network probe of the other plugin
    assert "host.pluginDecisions" in SRC
    for brittle in ("querySelector", "localStorage", "hermes.desktop.pluginDecisions", "/api/plugins/advanced-inbox"):
        assert brittle not in SRC


@needs_node
def test_auto_hides_popups_only_while_advanced_inbox_is_on(run):
    m = run["matrix"]
    assert m["auto:on"] is False and m["auto:off"] is True
    assert m["auto:unknown"] is True            # cannot tell: do not silently drop notifications
    assert m["suppress:on"] is m["suppress:off"] is m["suppress:unknown"] is False
    assert m["keep:on"] is m["keep:off"] is m["keep:unknown"] is True
    assert run["modes"] == {"off": False, "importantNoise": False, "everythingNoise": True, "everythingSuppressed": False}


@needs_node
def test_the_watcher_follows_the_setting_and_the_live_inbox_state(run):
    assert run["inboxOnAuto"] == []                       # Advanced Inbox on, Auto: nothing popped up
    assert run["inboxOffAuto"] == ["b"]                   # turned off since: pop-ups return (a stays unseen-suppressed)
    assert run["alwaysHide"] == ["b"]                     # Always hide: c is not shown
    assert run["alwaysShow"] == ["b", "d"]                # Always show wins over Inbox being on
    assert run["popupsOff"] == ["b", "d"]                 # pop-ups Off wins over everything
    assert run["bad"] == {"popups": "important", "inboxPopups": "auto"}
    assert run["badStored"] == ["important", "auto"]


@needs_node
def test_nothing_is_saved_until_save(run):
    assert run["initial"] == {"saveDisabled": True, "editDisabled": False, "confirm": 0}  # clean: nothing to save
    d = run["dirty"]
    assert d["saveDisabled"] is False and d["editDisabled"] is True       # edits stay staged; the form is dirty
    assert d["storedPopups"] is None and d["storedInbox"] is None          # nothing written yet


@needs_node
def test_cancel_discards_staged_edits(run):
    c = run["cancelled"]
    assert c["closed"] == 1 and c["storedPopups"] is None and c["storedInbox"] is None
    assert c["saveDisabled"] is True and c["shown"] == ["important", "auto"]  # draft is back to what was saved


@needs_node
def test_back_asks_before_dropping_edits_and_closes_directly_when_clean(run):
    assert run["backDirty"] == {"confirm": 1, "closed": 1, "stored": None}    # confirm shown, nothing closed or saved yet
    assert run["discarded"] == {"closed": 2, "stored": None, "shown": "important"}
    assert run["backClean"] == {"closed": 3}


@needs_node
def test_save_writes_both_choices_closes_and_confirms(run):
    s = run["saved"]
    assert s["storedPopups"] == "everything" and s["storedInbox"] == "suppress"
    assert s["closed"] == 4 and s["toasts"] == 1
    assert s["shown"] == ["everything", "suppress"] and s["saveDisabled"] is True


def test_main_page_is_kept_and_the_settings_button_is_not_a_toggle():
    page = SRC.split("function GitHubPage")[1].split("const SETTINGS_KEY")[0]
    assert "aria-pressed" not in page and "showSettings" not in page
    assert "setScreen('settings')" in page and "onClose: () => setScreen('main')" in page
    # the page's own state (category, view, query) lives above the screen switch, so Back returns to it unchanged
    assert page.index("useState(() => {") < page.index("if (screen === 'settings')")
    assert page.index("useQuery(") < page.index("if (screen === 'settings')")


def test_token_and_profile_settings_are_not_edited_in_the_form():
    form = SRC.split("function SettingsForm")[1].split("export default")[0]
    assert "pluginSettingsHref(ID)" in form and "GITHUB_TOKEN" in form
    for field in ("<input", "type: 'password'", "Textarea", "Input,", "jsx(Input"):
        assert field not in form
    assert "ctx.rest('/settings')" in form  # read only: the form never POSTs the profile's settings or the token


@needs_node
def test_standalone_settings_page_links_to_hermes_plugin_form_and_pr_badges_ignore_numeric_zero(run):
    assert run["standaloneEdit"] == {"present": True, "backPresent": False, "navigated": ["/settings?plugin=advanced-github"]}
    assert run["badgesNumericDraft"] == ["CI passing"]


@needs_node
def test_comment_preview_stays_short_when_expanded_and_errors_are_retried(run):
    assert run["panelClosed"] == [280]
    assert run["panelError"] == ["GitHub said no"]
    assert run["panelOpen"] == {"preview": [280], "body": [4000], "cut": True, "loads": 2}
    assert run["panelLoadsAfterReopen"] == 2  # a good answer is kept


@needs_node
def test_reply_keeps_the_draft_until_it_is_posted_and_sends_only_on_post(run):
    r = run["reply"]
    assert r["buttons"] == 2 and r["cancelled"] is True
    assert r["conversation"] == {"text": "@reviewer-b ", "label": "Post as catduck", "disabled": True, "otherButtons": 0}
    assert r["inlineStart"] == "" and r["afterRemount"] == "Fixed."
    assert r["refused"] == {"text": "Fixed.", "error": "GitHub said 403"}
    assert r["relabelled"] == "Post as other"  # the account changed: the button says so before the next try
    assert r["lost"]["text"] == "Fixed." and "Check GitHub" in r["lost"]["error"]
    assert r["done"] == {"open": False, "first": "Fixed."}
    sent = ["/reply", "POST", {"repo": "sample/app", "number": 8, "body": "Fixed.", "login": "catduck", "comment": 55, "thread": "12"}]
    assert r["posts"] == [sent] * 3  # refused, lost, then one post for a double click
