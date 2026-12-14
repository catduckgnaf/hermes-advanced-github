// Advanced GitHub: your GitHub notification inbox and open pull requests as their own Desktop page.
// Data and actions go through this plugin's backend (dashboard/plugin_api.py at /api/plugins/advanced-github/),
// which polls GitHub and writes read, done and unsubscribe back to it. Links open in the default browser.
import {
  atom, Badge, Button, ConfirmDialog, EmptyState, ErrorState, GlyphSpinner, host, ListRow, PALETTE_AREA, pluginSettingsHref,
  queryClient, relativeTime, ROUTES_AREA, SegmentedControl, SIDEBAR_NAV_AREA, useMutation, useQuery, useValue
} from '@hermes/plugin-sdk'
import { useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'advanced-github'
const PATH = '/advanced-github'
const EVENT = `plugin.${ID}.changed`
const KEY = [ID, 'items']
const POLL_MS = 30_000
const WATCH_MS = 60_000
// Shown before the first answer; the backend's list wins once it answers.
const CATEGORIES = [
  { id: 'all', label: 'All' }, { id: 'comments', label: 'Comments' }, { id: 'issues', label: 'Issues' },
  { id: 'red', label: 'PRs CI failing' }, { id: 'green', label: 'PRs CI green' }, { id: 'waiting', label: 'PRs waiting' }
]
const TYPE = { PullRequest: 'PR', Issue: 'Issue', CheckSuite: 'CI', Release: 'Release', Discussion: 'Discussion',
  Commit: 'Commit', RepositoryVulnerabilityAlert: 'Security', RepositoryDependabotAlertsThread: 'Dependabot' }
const REASON = { review_requested: 'review requested', mention: 'mentioned', team_mention: 'team mentioned',
  assign: 'assigned', author: 'you opened it', comment: 'you commented', ci_activity: 'CI', state_change: 'state change',
  subscribed: 'watching', manual: 'subscribed', security_alert: 'security alert', approval_requested: 'approval requested',
  invitation: 'invitation', member_feature_requested: 'feature request' }
const IMPORTANT = new Set(['review_requested', 'mention', 'team_mention', 'assign', 'security_alert', 'approval_requested'])
const POPUPS = [{ id: 'off', label: 'Off' }, { id: 'important', label: 'Important' }, { id: 'everything', label: 'Everything' }]
// Advanced Inbox shows the same activity, so pop-ups would double up. Auto hides them while it is on; the other two
// are the override for when it cannot be detected or when both are wanted.
const INBOX_ID = 'advanced-inbox'
const INBOX_PREFS = [{ id: 'auto', label: 'Auto' }, { id: 'suppress', label: 'Always hide' }, { id: 'keep', label: 'Always show' }]

// Disk plugins are not scanned by Tailwind: layout lives here, colors come from theme variables only.
const CSS = `
.agh{height:100%;overflow-y:auto;padding:20px 24px 32px;color:var(--ui-text-primary)}
.agh-inner{max-width:820px;margin:0 auto;display:flex;flex-direction:column;gap:14px}
.agh-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.agh-title{font-size:15px;font-weight:600;margin:0}
.agh-sub{font-size:12px;color:var(--ui-text-tertiary);flex:1;min-width:140px}
.agh-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.agh-fill{flex:1}
.agh-list{display:flex;flex-direction:column}
.agh-group{font-size:11px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--ui-text-tertiary);margin:10px 0 2px}
.agh-row{position:relative;padding:11px 0 11px 16px;border-top:1px solid var(--ui-stroke-secondary);display:flex;flex-direction:column;gap:5px}
.agh-row:first-child,.agh-group+.agh-row{border-top:none;padding-top:4px}
.agh-dot{position:absolute;left:2px;top:18px;width:6px;height:6px;border-radius:50%;background:var(--ui-accent)}
.agh-row:first-child .agh-dot,.agh-group+.agh-row .agh-dot{top:11px}
.agh-row[data-unread=false] .agh-row-title{font-weight:500;color:var(--ui-text-secondary)}
.agh-main{cursor:pointer;display:flex;flex-direction:column;gap:5px;min-width:0}
.agh-main:hover .agh-row-title{text-decoration:underline}
.agh-row-title{font-size:13px;font-weight:600;line-height:18px;margin:0;overflow-wrap:anywhere}
.agh-meta{font-size:11px;color:var(--ui-text-tertiary);display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.agh-actions{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:2px}
.agh-review-button{min-height:44px;padding-inline:14px;font-size:13px;font-weight:600}
.agh-note{font-size:12px;line-height:18px;color:var(--ui-text-secondary);padding:8px 12px;border-radius:8px;background:var(--ui-bg-secondary)}
.agh-foot{font-size:11px;color:var(--ui-text-quaternary)}
.agh-settings{display:flex;flex-direction:column;gap:10px;max-width:560px;padding:4px 0}
.agh-settings h3{font-size:13px;font-weight:600;margin:0}
.agh-settings p{font-size:12px;line-height:18px;color:var(--ui-text-secondary);margin:0}
.agh-panel{border:1px solid var(--ui-stroke-secondary);border-radius:10px;padding:14px 16px;background:var(--ui-bg-secondary)}
.agh-panel .agh-settings{max-width:none}
.agh-num{width:110px}
.agh-save{display:flex;gap:8px;align-items:center}
.agh-ok{font-size:12px;color:var(--ui-text-tertiary)}
.agh-gates{list-style:none;margin:8px 0 0;padding:0;font-size:12px;color:var(--ui-text-secondary);display:flex;flex-direction:column;gap:2px}
`

const $popups = atom('important')
const $inboxPopups = atom('auto')
const $inboxState = atom('unknown')

function ago(seconds) {
  return seconds ? relativeTime(seconds * 1000) : ''
}

function open(ctx, url) {
  void ctx.os.openExternal(url).then(ok => { if (!ok) host.notify({ kind: 'info', message: url }) })
}

// CI, state, draft and review badges for a pull request.
function PrBadges({ pr }) {
  if (!pr) return null
  const ci = { success: ['success', 'CI passing'], failure: ['destructive', 'CI failing'], pending: ['warn', 'CI running'] }[pr.ci]
  const review = { approved: ['success', 'Approved'], changes_requested: ['destructive', 'Changes requested'],
    review_required: ['muted', 'Review required'] }[pr.review]
  return [
    pr.state === 'merged' && jsx(Badge, { variant: 'muted', size: 'xs', children: 'Merged' }, 'state'),
    pr.state === 'closed' && jsx(Badge, { variant: 'muted', size: 'xs', children: 'Closed' }, 'state'),
    pr.draft && jsx(Badge, { variant: 'muted', size: 'xs', children: 'Draft' }, 'draft'),
    pr.state === 'open' && ci && jsx(Badge, { variant: ci[0], size: 'xs', children: ci[1] }, 'ci'),
    pr.state === 'open' && review && jsx(Badge, { variant: review[0], size: 'xs', children: review[1] }, 'review')
  ]
}

function Thread({ ctx, t, act, busy, review }) {
  const send = action => act({ thread: t.id, action })
  const go = () => {
    open(ctx, t.url)
    if (t.unread) send('read')
  }
  return jsxs('article', { className: 'agh-row', 'data-unread': t.unread, children: [
    t.unread && jsx('span', { className: 'agh-dot', 'aria-label': 'Unread' }),
    jsxs('div', { className: 'agh-main', role: 'link', tabIndex: 0, title: t.url, onClick: go,
      onKeyDown: e => { if (e.key === 'Enter') go() }, children: [
        jsx('h3', { className: 'agh-row-title', children: t.title || t.repo }),
        jsxs('div', { className: 'agh-meta', children: [
          jsx(Badge, { variant: 'muted', size: 'xs', children: TYPE[t.type] || t.type || 'Thread' }),
          jsx(PrBadges, { pr: t.pr }),
          jsx('span', { children: [t.repo, REASON[t.reason] || t.reason.replace(/_/g, ' '), t.comment_url ? 'new comment' : '',
            ago(t.updated_at)].filter(Boolean).join(' · ') })
        ] })
      ] }),
    jsxs('div', { className: 'agh-actions', children: [
      jsx(Button, { size: 'sm', variant: 'outline', onClick: go, children: 'Open' }),
      t.unread && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, onClick: () => send('read'), children: 'Mark read' }),
      jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, title: 'Remove it from your GitHub inbox',
        onClick: () => send('done'), children: 'Done' }),
      jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, title: 'Stop notifications for this thread and mark it done',
        onClick: () => send('mute'), children: 'Unsubscribe' })
    ] }),
    t.pr && t.pr.state === 'open' && t.pr.repo && jsx(PrActions, { ctx, review,
      pr: { repo: t.pr.repo, number: t.pr.number, author: t.pr.author, mine: !!t.pr.mine, in_my_repos: !!t.pr.in_my_repos } })
  ] })
}

// Review and agent work for an open pull request. The backend only plans (which account, which session or
// profile, what to say); this sends the prompt through the composer, as if typed, so nothing reaches GitHub
// except through the agent that receives it.
const wait = (ctx, ms) => new Promise(resolve => { ctx.setTimeout(resolve, ms) })

async function submitTo(ctx, address, prompt) {
  for (let i = 0; i < 6; i++) {
    if (host.composer.submit(address, prompt)) return true
    await wait(ctx, 350 * (i + 1))
  }
  return false
}

async function freshChat(ctx, profile, prompt) {
  host.newChat(profile)
  await wait(ctx, 300)
  if (await submitTo(ctx, 'new', prompt)) return true
  // Could not send: leave the text in the draft for the user to send.
  return (await host.composer.setDraft('new', prompt)) ? 'draft' : false
}

// Where a plan goes: the recorded session when there is one, else (or when it can no longer be opened) the
// fallback profile in a fresh chat.
async function dispatch(ctx, plan) {
  const { target, prompt } = plan
  if (target.type === 'session') {
    try {
      await host.openSession(target.session_id, { profile: target.profile })
      if (await submitTo(ctx, target.session_id, prompt)) return { ok: true, where: 'session' }
    } catch { /* the session is gone: use the fallback */ }
    const out = await freshChat(ctx, plan.fallback.profile, prompt)
    return { ok: !!out, where: 'fallback', draft: out === 'draft' }
  }
  const out = await freshChat(ctx, target.profile, prompt)
  return { ok: !!out, where: 'profile', draft: out === 'draft' }
}

async function runPlan(ctx, path, body) {
  let plan
  try {
    plan = await ctx.rest(path, { method: 'POST', body })
  } catch (err) {
    host.notifyError(err, 'Could not prepare that')
    return false
  }
  if (!plan || !plan.ok) {
    host.notify({ kind: 'info', message: plan?.message || 'Nothing was sent.' })
    return false
  }
  const res = await dispatch(ctx, plan)
  host.notify({ kind: res.ok ? 'info' : 'error',
    message: !res.ok ? 'Could not open a chat to send that.'
      : res.draft ? 'The text is in the composer: press Enter to send it.'
      : res.where === 'fallback' ? `That session could not be opened; sent to ${plan.fallback.profile}.` : plan.message })
  return res.ok
}

// The accounts that may review this pull request: configured ones, minus whichever opened it.
function reviewChoices(review, author) {
  const who = String(author || '').toLowerCase()
  return (review?.accounts || []).filter(a => a.id.toLowerCase() !== who)
}

// The account Review uses without being asked: the configured default when it is eligible, the only eligible
// account, or (when the default opened the pull request) the first eligible alternate. null means "choose".
function defaultReviewer(review, eligible) {
  const def = String(review?.default || '').toLowerCase()
  const byDefault = eligible.find(a => a.id.toLowerCase() === def)
  if (byDefault) return byDefault
  if (eligible.length === 1) return eligible[0]
  return def && eligible.length ? eligible[0] : null
}

function PrActions({ ctx, pr, review }) {
  // Review is one button. It uses this profile's default reviewer; with one eligible account that account; and
  // an account that opened the pull request is never offered. A small "As…" picker overrides it for this pull
  // request only. The server applies the same rule and stays the authority.
  const eligible = reviewChoices(review, pr.author)
  const [picking, setPicking] = useState(false)
  const [override, setOverride] = useState('')
  const [busy, setBusy] = useState(false)
  const [merge, setMerge] = useState(null)
  const auto = defaultReviewer(review, eligible)
  const asked = eligible.some(a => a.id === override) ? override : ''
  const target = asked || auto?.id || ''
  const base = { repo: pr.repo, number: pr.number }
  const run = async (path, body, after) => {
    setBusy(true)
    try {
      if (await runPlan(ctx, path, body)) after?.()
    } finally {
      setBusy(false)
    }
  }
  // Merge: read the live gates first; the dialog opens only when they all hold, and the merge call carries the
  // exact head that was checked plus the confirmation.
  const startMerge = async () => {
    setBusy(true)
    try {
      const check = await ctx.rest('/merge-check', { method: 'POST', body: base })
      if (!check?.ok || !check.can_merge) {
        host.notify({ kind: 'info', message: check?.message || 'Not ready to merge.' })
      } else {
        setMerge(check)
      }
    } catch (err) {
      host.notifyError(err, 'Could not check that pull request')
    } finally {
      setBusy(false)
    }
  }
  const confirmMerge = async () => {
    const res = await ctx.rest('/merge', { method: 'POST', body: { ...base, head: merge.head, confirmed: true } })
    if (!res?.ok) throw new Error(res?.message || 'GitHub did not merge it.')
    host.notify({ kind: 'info', message: `${pr.repo}#${pr.number} merged.` })
    queryClient.invalidateQueries({ queryKey: KEY })
  }
  return jsxs('div', { className: 'agh-actions', children: [
    jsx(Button, { size: 'sm', className: 'agh-review-button', variant: 'outline', disabled: busy || !eligible.length,
      title: !eligible.length ? 'No configured account can review this pull request (the one account that could has opened it)'
        : target ? `Ask for one review as ${target}. Nothing is posted until the agent does it.` : 'Choose which account reviews',
      onClick: () => (target ? run('/review-plan', { ...base, ...(asked ? { account: asked } : {}) }, () => setPicking(false))
        : setPicking(true)),
      children: target ? `Review as ${target}` : 'Review' }),
    eligible.length > 1 && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, 'aria-expanded': picking,
      title: 'Review this pull request as a different account', onClick: () => setPicking(v => !v), children: 'As…' }),
    pr.mine && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy,
      title: 'Have the agent that opened it (or the fallback profile) work on its comments and review findings',
      onClick: () => run('/agent-plan', base), children: 'Work on comments' }),
    (pr.mine || pr.in_my_repos) && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy,
      title: 'Merge it, only when CI is green on its current head, it is approved and nothing is unresolved',
      onClick: startMerge, children: 'Merge' }),
    picking && eligible.length > 1 && jsx(SegmentedControl, { value: target, onChange: id => { setOverride(id) },
      options: eligible.map(a => ({ id: a.id, label: a.id })) }),
    merge && jsx(ConfirmDialog, { open: true, destructive: true, onClose: () => setMerge(null), onConfirm: confirmMerge,
      title: `Merge ${pr.repo}#${pr.number}?`, confirmLabel: `Merge (${merge.method})`, busyLabel: 'Merging',
      description: `${merge.title} into ${merge.base || 'the base branch'}, at ${merge.head.slice(0, 8)}. ` +
        'This cannot be undone from here. GitHub refuses it if anything changed since this check.',
      children: jsx('ul', { className: 'agh-gates', children: merge.gates.map(g =>
        jsx('li', { key: g.id, children: `✓ ${g.label}` })) }) })
  ] })
}

function PullRequest({ ctx, pr, review }) {
  const go = () => open(ctx, pr.url)
  return jsxs('article', { className: 'agh-row', 'data-unread': true, children: [
    jsxs('div', { className: 'agh-main', role: 'link', tabIndex: 0, title: pr.url, onClick: go,
      onKeyDown: e => { if (e.key === 'Enter') go() }, children: [
        jsx('h3', { className: 'agh-row-title', children: pr.title }),
        jsxs('div', { className: 'agh-meta', children: [
          jsx(PrBadges, { pr }),
          jsx('span', { children: [`${pr.repo}#${pr.number}`, pr.author ? `by ${pr.author}` : '', ago(pr.updated_at)]
            .filter(Boolean).join(' · ') })
        ] })
      ] }),
    pr.state === 'open' && jsx(PrActions, { ctx, review, pr: { repo: pr.repo, number: pr.number, author: pr.author, mine: !!pr.mine, in_my_repos: !!pr.in_my_repos } })
  ] })
}

function Inbox({ ctx, data, category, setCategory, view }) {
  const done = res => {
    if (res && !res.ok && res.message) host.notify({ kind: 'error', message: res.message })
    queryClient.invalidateQueries({ queryKey: KEY })
  }
  const act = useMutation({ mutationFn: body => ctx.rest('/act', { method: 'POST', body }), onSuccess: done,
    onError: err => host.notifyError(err, 'GitHub did not take that') })
  const readAll = useMutation({ mutationFn: () => ctx.rest('/read-all', { method: 'POST', body: {} }), onSuccess: done,
    onError: err => host.notifyError(err, 'GitHub did not take that') })
  const per = data?.category_unread || {}
  const cats = (data?.categories || CATEGORIES).map(c => ({ id: c.id, label: per[c.id] ? `${c.label} ${per[c.id]}` : c.label }))
  const threads = data?.threads || []

  const bar = jsxs('div', { className: 'agh-bar', children: [
    jsx(SegmentedControl, { value: category, onChange: setCategory, options: cats }),
    jsx('span', { className: 'agh-fill' }),
    category !== 'waiting' && jsx(Button, { size: 'sm', variant: 'ghost', disabled: readAll.isPending || !data?.unread,
      title: 'Mark every notification read on GitHub', onClick: () => readAll.mutate(), children: 'Mark all read' })
  ] })
  let body
  if (category === 'waiting') {
    body = jsx(PullRequests, { ctx, data })
  } else if (threads.length === 0) {
    body = jsx(EmptyState, { title: view === 'unread' ? 'Nothing unread' : 'Nothing here',
      description: category === 'all' ? 'Your GitHub inbox is clear.' : 'Nothing in this category right now.' })
  } else {
    body = jsx('div', { className: 'agh-list', children: threads.map(t =>
      jsx(Thread, { ctx, t, review: data?.review, busy: act.isPending, act: b => act.mutate(b) }, `${t.id}:${t.updated_at}`)) })
  }
  return [jsx('div', { children: bar }, 'bar'), jsx('div', { children: body }, 'body')]
}

// PRs waiting: yours waiting on a maintainer's review, others' in your repositories, and reviews asked of you.
function PullRequests({ ctx, data }) {
  const prs = data?.pull_requests || {}
  const groups = [['Waiting on maintainer review', prs.maintainer], ['Your repos', prs.my_repos],
    ['Your review requested', prs.review]].filter(([, rows]) => rows && rows.length)
  if (!groups.length) {
    return jsx(EmptyState, { title: 'No pull requests waiting',
      description: 'Your pull requests waiting on a maintainer, and open ones in your repositories, show up here.' })
  }
  return jsx('div', { className: 'agh-list', children: groups.flatMap(([title, rows]) => [
    jsx('div', { className: 'agh-group', children: `${title} · ${rows.length}` }, `${title}-h`),
    ...rows.map(pr => jsx(PullRequest, { ctx, pr, review: data?.review }, `${title}-${pr.key}`))
  ]) })
}

// What the automation did, is waiting on, or skipped, per pull request and head. Read only; it is the page's
// answer to "why did nothing happen", so it never depends on a notification.
const STEP = { review: 'Review (scheduled)', 'own-review': 'Review', work: 'Work on comments', merge: 'Merge' }
function AutoStatus({ auto }) {
  const rows = (auto.rows || []).slice(0, 12)
  return jsxs('div', { className: 'agh-note', children: [
    jsx('div', { className: 'agh-group', children: 'Automation' }),
    ...(auto.repos || []).map(r => jsx('div', { key: r.repo, children:
      `${r.repo}: ${r.active.map(s => STEP[s]).join(', ') || 'paused'}${r.review_runner ? ` · review runner: ${r.review_runner}` : ''}` })),
    auto.error && jsx('div', { children: `Last pass: ${auto.error}` }),
    ...rows.map((x, i) => jsx('div', { key: i, className: 'agh-ok', children:
      `${x.repo}#${x.number} @${x.head} · ${STEP[x.step] || x.step}: ${x.state}${x.detail ? ` · ${x.detail}` : ''}` }))
  ] })
}

function GitHubPage({ ctx }) {
  const [category, setCategory] = useState(() => {
    const saved = ctx.storage.get('category', 'all')
    return CATEGORIES.some(c => c.id === saved) ? saved : 'all'
  })
  const [view, setView] = useState(() => ctx.storage.get('view', 'unread'))
  const [screen, setScreen] = useState('main')
  const keep = (set, k) => v => { set(v); ctx.storage.set(k, v) }
  const query = useQuery({
    queryKey: [...KEY, view, category],
    queryFn: () => ctx.rest(`/items?view=${view}&category=${category}`),
    refetchInterval: POLL_MS
  })
  const refresh = useMutation({ mutationFn: () => ctx.rest('/refresh', { method: 'POST', body: {} }),
    onSuccess: res => {
      if (res && !res.ok && res.message) host.notify({ kind: 'info', message: res.message })
      queryClient.invalidateQueries({ queryKey: KEY })
    },
    onError: err => host.notifyError(err, 'Could not reach GitHub') })
  const data = query.data
  const waiting = data?.category_unread?.waiting || 0

  // Unread / All at the top right, as in the Advanced Inbox.
  const head = jsxs('header', { className: 'agh-head', children: [
    jsx('h2', { className: 'agh-title', children: 'GitHub' }),
    jsx('span', { className: 'agh-sub', children: data
      ? [data.login ? `@${data.login}` : '', `${data.unread} unread`, waiting ? `${waiting} PRs waiting` : '',
          data.last_ok ? `checked ${ago(data.last_ok)}` : 'not checked yet'].filter(Boolean).join(' · ')
      : '' }),
    (query.isFetching || refresh.isPending) && jsx(GlyphSpinner, { ariaLabel: 'Refreshing' }),
    jsx(Button, { size: 'sm', variant: 'ghost', disabled: refresh.isPending, onClick: () => refresh.mutate(), children: 'Refresh' }),
    jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => setScreen('settings'), children: 'Settings' }),
    jsx(SegmentedControl, { value: view, onChange: keep(setView, 'view'),
      options: [{ id: 'unread', label: 'Unread' }, { id: 'all', label: 'All' }] })
  ] })

  let body
  if (query.isError && !data) {
    body = jsx(ErrorState, { title: 'Advanced GitHub unavailable',
      description: 'The backend did not answer for this agent. Enable advanced-github in this profile ' +
        '(hermes -p <profile> plugins enable advanced-github) and restart the gateway once.' })
  } else if (!data) {
    body = jsx(GlyphSpinner, { ariaLabel: 'Loading' })
  } else {
    body = jsx(Inbox, { ctx, data, category, setCategory: keep(setCategory, 'category'), view })
  }
  const automation = data?.auto?.enabled && jsx(AutoStatus, { auto: data.auto })
  const note = data?.error && jsx('div', { className: 'agh-note', children: `Last poll failed: ${data.error}` })
  const foot = data && jsx('div', { className: 'agh-foot', children:
    `GitHub has no webhook for notifications, so the gateway checks every ${data.interval}s or so. ` +
    'Read, Done and Unsubscribe change your inbox on github.com too.' })
  // Settings is its own screen with Save and Cancel; the main page above keeps its state while it is open.
  if (screen === 'settings') {
    return jsx('div', { className: 'agh', children: jsx('div', { className: 'agh-inner', children:
      jsx(SettingsForm, { ctx, onClose: () => setScreen('main') }) }) })
  }
  return jsx('div', { className: 'agh', children: jsxs('div', { className: 'agh-inner', children: [head, note, automation, body, foot] }) })
}

const SETTINGS_KEY = [ID, 'settings']

// Pop-up choices live on this computer (ctx.storage). They are edited as a draft and written only by Save;
// Cancel, and Back after a confirmation, throw the draft away.
const validMode = v => (POPUPS.some(p => p.id === v) ? v : 'important')
const validInboxPref = v => (INBOX_PREFS.some(p => p.id === v) ? v : 'auto')
const readSettings = ctx => ({ popups: validMode(ctx.storage.get('popups', 'important')),
  inboxPopups: validInboxPref(ctx.storage.get('inboxPopups', 'auto')) })
const settingsDirty = (a, b) => a.popups !== b.popups || a.inboxPopups !== b.inboxPopups
function saveSettings(ctx, draft) {
  const next = { popups: validMode(draft.popups), inboxPopups: validInboxPref(draft.inboxPopups) }
  ctx.storage.set('popups', next.popups)
  ctx.storage.set('inboxPopups', next.inboxPopups)
  $popups.set(next.popups)
  $inboxPopups.set(next.inboxPopups)
  return next
}

// Whether Advanced Inbox is on, from the host's read-only plugin on/off map. An id the user never decided on
// follows the plugin's own default, and Advanced Inbox ships switched off. 'unknown' when the host has no such map.
function inboxState() {
  try {
    const decisions = host.pluginDecisions
    if (!decisions || typeof decisions.get !== 'function') return 'unknown'
    return (decisions.get() || {})[INBOX_ID] === true ? 'on' : 'off'
  } catch {
    return 'unknown'
  }
}
const suppressedByInbox = (pref, state) => pref === 'suppress' || (pref === 'auto' && state === 'on')

function wantsPopup(t, mode) {
  if (mode === 'everything') return true
  return mode === 'important' && Boolean(IMPORTANT.has(t.reason) || (t.pr && t.pr.ci === 'failure' && t.reason === 'author'))
}
const popupFor = (t, mode, pref, state) => !suppressedByInbox(pref, state) && wantsPopup(t, mode)

const INBOX_NOTE = {
  on: 'Advanced Inbox is on in this app.',
  off: 'Advanced Inbox is not on in this app.',
  unknown: 'This version of Hermes does not say whether Advanced Inbox is on, so Auto cannot tell. Choose Always hide or Always show.'
}

// One settings form, as its own screen in the page (Back, Save, Cancel) and under Settings ▸ Plugins (Save,
// Cancel). Nothing is written until Save. The token and the profile's polling settings are not edited here: the
// token goes through Hermes' own secure Set flow, so this only shows whether it is set.
function SettingsForm({ ctx, onClose }) {
  const saved = { popups: useValue($popups), inboxPopups: useValue($inboxPopups) }
  const inbox = useValue($inboxState)
  const query = useQuery({ queryKey: SETTINGS_KEY, queryFn: () => ctx.rest('/settings') })
  const [draft, setDraft] = useState(saved)
  const [confirmBack, setConfirmBack] = useState(false)
  const data = query.data
  const dirty = settingsDirty(draft, saved)
  const close = () => { if (onClose) onClose() }
  const cancel = () => { setDraft(saved); setConfirmBack(false); close() }
  const save = () => {
    saveSettings(ctx, draft)
    host.notify({ kind: 'info', message: 'Advanced GitHub settings saved.' })
    close()
  }
  const show = v => (v === true ? 'On' : v === false ? 'Off' : String(v ?? ''))
  return jsxs('div', { className: 'agh-settings', children: [
    jsxs('div', { className: 'agh-bar', children: [
      onClose && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => (dirty ? setConfirmBack(true) : close()), children: 'Back' }),
      jsx('h3', { children: 'Advanced GitHub settings' })
    ] }),
    jsx('h3', { children: 'Pop-up notifications' }),
    jsx('p', { children: 'A Windows or macOS notification when something new reaches your GitHub inbox while you are away ' +
      'from Hermes. Important: review requests, mentions, assignments, security alerts and your pull requests turning red. ' +
      "The app's own Settings ▸ Notifications ▸ Plugin notifications switch must be on too." }),
    jsx(SegmentedControl, { value: draft.popups, options: POPUPS, onChange: id => setDraft(d => ({ ...d, popups: id })) }),
    jsx('h3', { children: 'When Advanced Inbox is on' }),
    jsx('p', { children: 'Advanced Inbox shows the same activity, so pop-ups from both would double up. Auto hides GitHub ' +
      'pop-ups while Advanced Inbox is on and shows them otherwise. Always hide and Always show override Auto.' }),
    jsx(SegmentedControl, { value: draft.inboxPopups, options: INBOX_PREFS, onChange: id => setDraft(d => ({ ...d, inboxPopups: id })) }),
    jsx('p', { className: 'agh-ok', children: `${INBOX_NOTE[inbox] || INBOX_NOTE.unknown} With these choices GitHub pop-ups are ` +
      `${draft.popups === 'off' || suppressedByInbox(draft.inboxPopups, inbox) ? 'not shown' : 'shown'}.` }),
    jsx('h3', { children: 'Account and polling (this profile)' }),
    query.isError || (data && !data.ok)
      ? jsx('p', { children: data?.message || 'Settings unavailable: the backend did not answer for this profile.' })
      : !data ? jsx(GlyphSpinner, { ariaLabel: 'Loading settings' })
      : jsxs('div', { children: [
        jsx(ListRow, { title: 'GitHub token', description: 'GITHUB_TOKEN for this profile: a classic token with notifications and repo. ' +
          "It is set in Hermes' own form, as a secret.", action: jsx(Badge, { children: data.token_set ? 'Set' : 'Missing' }) }),
        ...data.fields.map(f => jsx(ListRow, { key: f.key, title: f.label, action: jsx('span', { className: 'agh-ok', children: show(f.value) }) }))
      ] }),
    onClose && jsx(Button, { size: 'sm', variant: 'outline', disabled: dirty,
      title: dirty ? 'Save or cancel your changes first' : "Set the token and the profile's settings in Hermes' own form",
      onClick: () => host.navigate(pluginSettingsHref(ID)), children: 'Edit in Settings' }),
    jsxs('div', { className: 'agh-save', children: [
      jsx(Button, { size: 'sm', disabled: !dirty, onClick: save, children: 'Save' }),
      jsx(Button, { size: 'sm', variant: 'ghost', onClick: cancel, children: 'Cancel' }),
      dirty && jsx('span', { className: 'agh-ok', children: 'Unsaved changes' })
    ] }),
    confirmBack && jsx(ConfirmDialog, { open: true, destructive: true, title: 'Discard changes?',
      description: 'Your unsaved settings changes will be lost.', confirmLabel: 'Discard',
      onClose: () => setConfirmBack(false), onConfirm: cancel })
  ] })
}

export default {
  id: ID,
  name: 'Advanced GitHub',
  description: 'Your GitHub notifications and pull requests in their own page: sort, open, mark read or done.',
  defaultEnabled: false,
  register(ctx) {
    const style = document.createElement('style')
    style.textContent = CSS
    document.head.append(style)
    ctx.onDispose(() => style.remove())
    const saved = readSettings(ctx)
    $popups.set(saved.popups)
    $inboxPopups.set(saved.inboxPopups)
    const syncInbox = () => $inboxState.set(inboxState())
    syncInbox()
    try { // follows the user turning Advanced Inbox on or off, where the host offers the map
      const stop = host.pluginDecisions?.subscribe?.(syncInbox)
      if (typeof stop === 'function') ctx.onDispose(stop)
    } catch { /* detection stays as read at start-up */ }

    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(GitHubPage, { ctx }) },
      { id: 'open', area: PALETTE_AREA, data: { id: `${ID}.open`, label: 'Open GitHub notifications',
        keywords: ['github', 'notifications', 'pull requests', 'pr', 'issues', 'ci'], run: () => host.navigate(PATH) } }
    ])
    ctx.registerSettingsPage({ id: 'github', title: 'Advanced GitHub', icon: 'github', render: () => jsx(SettingsForm, { ctx }) })

    // Sidebar row after Advanced Inbox (51), with the unread count; re-registered when it changes.
    let disposeNav = () => {}
    let navUnread = -1
    const nav = unread => {
      if (unread === navUnread) return
      navUnread = unread
      disposeNav()
      disposeNav = ctx.register({ id: 'nav', area: SIDEBAR_NAV_AREA, order: 52,
        data: { path: PATH, label: unread ? `GitHub ${unread}` : 'GitHub', codicon: 'github' } })
    }
    nav(0)

    // The watcher: unread count and pop-ups for threads it has not seen before. The first pass only records
    // what is there, so opening the app never replays old notifications.
    let seen = null
    let autoOn = false
    const watch = async () => {
      let res
      try {
        res = await ctx.rest('/items?view=unread&category=all')
      } catch {
        return
      }
      nav(res?.unread || 0)
      autoOn = !!res?.auto?.enabled
      const current = new Set((res?.threads || []).map(t => `${t.id}:${t.updated_at}`))
      if (seen) {
        const mode = $popups.get()
        const pref = $inboxPopups.get()
        const state = inboxState() // read now: the user may have turned Advanced Inbox on or off since start-up
        for (const t of res?.threads || []) {
          if (!seen.has(`${t.id}:${t.updated_at}`) && popupFor(t, mode, pref, state)) {
            ctx.os.notify({ title: t.title || t.repo, body: [t.repo, REASON[t.reason] || t.reason].filter(Boolean).join(' · '),
              activate: PATH })
          }
        }
      }
      seen = current
    }
    void watch()
    // Automation sends (opt-in): claimed one at a time on the backend, so two windows never send the same one.
    let sending = false
    const autoSends = async () => {
      if (sending) return
      sending = true
      try {
        const next = await ctx.rest('/auto-next', { method: 'POST', body: {} })
        for (const item of next?.plans || []) {
          // Confirm the head is still current right before sending; a moved head drops the send.
          const live = await ctx.rest('/auto-verify', { method: 'POST', body: { key: item.key } })
          if (!live?.ok || !live.current) continue
          const res = await dispatch(ctx, item.plan)
          await ctx.rest('/auto-ack', { method: 'POST', body: { key: item.key, ok: !!res.ok && !res.draft,
            detail: res.ok ? (res.draft ? 'Left in the composer for you to send.' : `Sent (${res.where}).`) : 'Could not open a chat.' } })
        }
      } catch { /* the next pass tries again */ } finally { sending = false }
    }
    ctx.setInterval(() => { if (autoOn) void autoSends() }, WATCH_MS)
    ctx.setInterval(watch, WATCH_MS)
    ctx.onEvent(EVENT, () => {
      queryClient.invalidateQueries({ queryKey: KEY })
      void watch()
    })
    ctx.onDispose(() => disposeNav())
  }
}
