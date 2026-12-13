// Advanced GitHub: your GitHub notification inbox and open pull requests as their own Desktop page.
// Data and actions go through this plugin's backend (dashboard/plugin_api.py at /api/plugins/advanced-github/),
// which polls GitHub and writes read, done and unsubscribe back to it. Links open in the default browser.
import {
  atom, Badge, Button, EmptyState, ErrorState, GlyphSpinner, host, Input, ListRow, PALETTE_AREA, queryClient,
  relativeTime, ROUTES_AREA, SegmentedControl, SIDEBAR_NAV_AREA, ToggleRow, useMutation, useQuery, useValue
} from '@hermes/plugin-sdk'
import { useEffect, useState } from 'react'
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
`

const $popups = atom('important')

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

function Thread({ ctx, t, act, busy }) {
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
    ] })
  ] })
}

function PullRequest({ ctx, pr }) {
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
      ] })
  ] })
}

function Inbox({ ctx, data, category, setCategory, view }) {
  const done = res => {
    if (res && !res.ok && res.message) host.notify({ kind: 'info', message: res.message })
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
      jsx(Thread, { ctx, t, busy: act.isPending, act: b => act.mutate(b) }, `${t.id}:${t.updated_at}`)) })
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
    ...rows.map(pr => jsx(PullRequest, { ctx, pr }, `${title}-${pr.key}`))
  ]) })
}

function GitHubPage({ ctx }) {
  const [category, setCategory] = useState(() => {
    const saved = ctx.storage.get('category', 'all')
    return CATEGORIES.some(c => c.id === saved) ? saved : 'all'
  })
  const [view, setView] = useState(() => ctx.storage.get('view', 'unread'))
  const [showSettings, setShowSettings] = useState(false)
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
    jsx(Button, { size: 'sm', variant: showSettings ? 'secondary' : 'ghost', onClick: () => setShowSettings(v => !v),
      'aria-pressed': showSettings, children: 'Settings' }),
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
  const note = data?.error && jsx('div', { className: 'agh-note', children: `Last poll failed: ${data.error}` })
  const foot = data && jsx('div', { className: 'agh-foot', children:
    `GitHub has no webhook for notifications, so the gateway checks every ${data.interval}s or so. ` +
    'Read, Done and Unsubscribe change your inbox on github.com too.' })
  return jsx('div', { className: 'agh', children: jsxs('div', { className: 'agh-inner', children: [head,
    showSettings && jsx('div', { className: 'agh-panel', children: jsx(Settings, { ctx }) }), note, body, foot] }) })
}

const SETTINGS_KEY = [ID, 'settings']

// One settings view, shown in the page (gear) and under Settings ▸ Plugins. Plugin settings are Hermes' own
// fields for the active profile (GET/POST /settings); the token is a Hermes secret, set in Settings ▸ Plugins.
function Settings({ ctx }) {
  const mode = useValue($popups)
  const query = useQuery({ queryKey: SETTINGS_KEY, queryFn: () => ctx.rest('/settings') })
  const fields = query.data?.fields || []
  const [draft, setDraft] = useState({})
  const [saved, setSaved] = useState('')
  useEffect(() => { setDraft({}) }, [query.data])
  const save = useMutation({
    mutationFn: values => ctx.rest('/settings', { method: 'POST', body: { values } }),
    onSuccess: res => {
      if (res && !res.ok) { host.notify({ kind: 'warning', message: res.message || 'Could not save' }); return }
      setSaved('Saved'); setDraft({})
      queryClient.invalidateQueries({ queryKey: SETTINGS_KEY }); queryClient.invalidateQueries({ queryKey: KEY })
    },
    onError: err => host.notifyError(err, 'Could not save settings')
  })
  const value = f => (f.key in draft ? draft[f.key] : f.value)
  const edit = (k, v) => { setSaved(''); setDraft(d => ({ ...d, [k]: v })) }
  const rows = fields.map(f => {
    if (f.type === 'secret') {
      return jsx(ListRow, { key: f.key, title: f.label, description: f.description,
        action: jsx(Badge, { children: f.has_value ? 'Set' : 'Missing' }),
        hint: f.has_value ? null : `Set ${f.env} under Settings ▸ Plugins ▸ Advanced GitHub, or hermes config set ${f.env}.` })
    }
    if (f.type === 'boolean') {
      return jsx(ToggleRow, { key: f.key, label: f.label, description: f.description, checked: !!value(f),
        onChange: v => edit(f.key, v) })
    }
    if (f.type === 'number') {
      return jsx(ListRow, { key: f.key, title: f.label, description: f.description,
        action: jsx(Input, { className: 'agh-num', type: 'number', size: 'sm', value: String(value(f) ?? ''),
          onChange: e => edit(f.key, e.target.value === '' ? '' : Number(e.target.value)) }) })
    }
    return jsx(ListRow, { key: f.key, title: f.label, description: f.description,
      action: jsx(Input, { size: 'sm', value: String(value(f) ?? ''), onChange: e => edit(f.key, e.target.value) }) })
  })
  const dirty = Object.keys(draft).length > 0
  const clean = Object.fromEntries(Object.entries(draft).filter(([, v]) => v !== '' && !Number.isNaN(v)))
  return jsxs('div', { className: 'agh-settings', children: [
    jsx('h3', { children: 'Pop-up notifications' }),
    jsx('p', { children: 'A Windows or macOS notification when something new reaches your GitHub inbox while you are away ' +
      'from Hermes. Important: review requests, mentions, assignments, security alerts and your pull requests turning red. ' +
      "The app's own Settings ▸ Notifications ▸ Plugin notifications switch must be on too." }),
    jsx(SegmentedControl, { value: mode, options: POPUPS, onChange: id => { $popups.set(id); ctx.storage.set('popups', id) } }),
    jsx('h3', { children: 'Account and polling (this profile)' }),
    query.isError ? jsx('p', { children: 'Settings unavailable: the backend did not answer for this profile.' })
      : !query.data ? jsx(GlyphSpinner, { ariaLabel: 'Loading settings' }) : rows,
    fields.length > 0 && jsxs('div', { className: 'agh-save', children: [
      jsx(Button, { size: 'sm', disabled: !dirty || save.isPending, onClick: () => save.mutate(clean), children: 'Save' }),
      dirty && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => setDraft({}), children: 'Undo' }),
      saved && jsx('span', { className: 'agh-ok', children: saved })
    ] })
  ] })
}

function wantsPopup(t, mode) {
  if (mode === 'everything') return true
  return mode === 'important' && (IMPORTANT.has(t.reason) || (t.pr && t.pr.ci === 'failure' && t.reason === 'author'))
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
    $popups.set(ctx.storage.get('popups', 'important'))

    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(GitHubPage, { ctx }) },
      { id: 'open', area: PALETTE_AREA, data: { id: `${ID}.open`, label: 'Open GitHub notifications',
        keywords: ['github', 'notifications', 'pull requests', 'pr', 'issues', 'ci'], run: () => host.navigate(PATH) } }
    ])
    ctx.registerSettingsPage({ id: 'github', title: 'Advanced GitHub', icon: 'github', render: () => jsx(Settings, { ctx }) })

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
    const watch = async () => {
      let res
      try {
        res = await ctx.rest('/items?view=unread&category=all')
      } catch {
        return
      }
      nav(res?.unread || 0)
      const current = new Set((res?.threads || []).map(t => `${t.id}:${t.updated_at}`))
      if (seen) {
        const mode = $popups.get()
        for (const t of res?.threads || []) {
          if (!seen.has(`${t.id}:${t.updated_at}`) && wantsPopup(t, mode)) {
            ctx.os.notify({ title: t.title || t.repo, body: [t.repo, REASON[t.reason] || t.reason].filter(Boolean).join(' · '),
              activate: PATH })
          }
        }
      }
      seen = current
    }
    void watch()
    ctx.setInterval(watch, WATCH_MS)
    ctx.onEvent(EVENT, () => {
      queryClient.invalidateQueries({ queryKey: KEY })
      void watch()
    })
    ctx.onDispose(() => disposeNav())
  }
}
