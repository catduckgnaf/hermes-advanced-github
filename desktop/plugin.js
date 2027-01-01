// Advanced GitHub: your GitHub notification inbox and open pull requests as their own Desktop page.
// Data and actions go through this plugin's backend (dashboard/plugin_api.py at /api/plugins/advanced-github/),
// which polls GitHub and writes read, done and unsubscribe back to it. Links open in the default browser.
import {
  atom, Badge, Button, ConfirmDialog, EmptyState, ErrorState, GlyphSpinner, host, ListRow, PALETTE_AREA, pluginSettingsHref,
  queryClient, relativeTime, ROUTES_AREA, SegmentedControl, Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
  SIDEBAR_NAV_AREA, Textarea, useMutation, useQuery, useValue
} from '@hermes/plugin-sdk'
import { useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'advanced-github'
const PATH = '/advanced-github'
const EVENT = `plugin.${ID}.changed`
const KEY = [ID, 'items']
const POLL_MS = 30_000
const WATCH_MS = 60_000
const COMMENT_PREVIEW_CHARS = 280
const COMMENT_BODY_CHARS = 4_000
const COMMENT_COUNT = 5
const REPLY_MAX_CHARS = 65_536
// Shown before the first answer; the backend's list wins once it answers.
const CATEGORIES = [
  { id: 'all', label: 'All' }, { id: 'comments', label: 'Comments' }, { id: 'issues', label: 'Issues' },
  { id: 'red', label: 'PRs CI failing' }, { id: 'green', label: 'PRs CI green' }, { id: 'waiting', label: 'PRs waiting' }
]
const TYPE = { PullRequest: 'PR', Issue: 'Issue', CheckSuite: 'CI', Release: 'Release', Discussion: 'Discussion', WorkflowRun: 'Actions',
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
.agh-row[data-hidden=true]{opacity:.6}
.agh-main{cursor:pointer;display:flex;flex-direction:column;gap:5px;min-width:0}
.agh-main:hover .agh-row-title{text-decoration:underline}
.agh-row-title{font-size:13px;font-weight:600;line-height:18px;margin:0;overflow-wrap:anywhere}
.agh-meta{font-size:11px;color:var(--ui-text-tertiary);display:flex;gap:6px;flex-wrap:wrap;align-items:center}
 .agh-actions{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:2px}
.agh-select{width:16px;height:16px;accent-color:var(--ui-accent);margin:0 6px 0 0}
.agh-review-button{min-height:44px;padding-inline:14px;font-size:13px;font-weight:600}
.agh-note{font-size:12px;line-height:18px;color:var(--ui-text-secondary);padding:8px 12px;border-radius:8px;background:var(--ui-bg-secondary)}
 .agh-foot{font-size:11px;color:var(--ui-text-quaternary)}
.agh-comments{display:flex;align-items:flex-start;gap:6px;flex-wrap:wrap;margin-top:2px}
.agh-comment-preview,.agh-comment-body{font-size:12px;line-height:18px;color:var(--ui-text-secondary);white-space:pre-wrap;overflow-wrap:anywhere}
.agh-comment-list{display:flex;flex-direction:column;gap:8px;width:100%;padding:8px 12px;border-radius:8px;background:var(--ui-bg-secondary)}
.agh-comment{display:flex;flex-direction:column;align-items:flex-start;gap:3px}
.agh-reply{display:flex;flex-direction:column;gap:6px;width:100%;margin-top:4px}
.agh-settings{display:flex;flex-direction:column;gap:10px;max-width:560px;padding:4px 0}
.agh-settings h3{font-size:13px;font-weight:600;margin:0}
.agh-settings p{font-size:12px;line-height:18px;color:var(--ui-text-secondary);margin:0}
.agh-panel{border:1px solid var(--ui-stroke-secondary);border-radius:10px;padding:14px 16px;background:var(--ui-bg-secondary)}
.agh-panel .agh-settings{max-width:none}
.agh-num{width:110px}
.agh-save{display:flex;gap:8px;align-items:center}
.agh-ok{font-size:12px;color:var(--ui-text-tertiary)}
.agh-run{display:flex;flex-wrap:wrap;gap:6px;align-items:center;width:100%}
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
    Boolean(pr.draft) && jsx(Badge, { variant: 'muted', size: 'xs', children: 'Draft' }, 'draft'),
    pr.state === 'open' && ci && jsx(Badge, { variant: ci[0], size: 'xs', children: ci[1] }, 'ci'),
    pr.state === 'open' && review && jsx(Badge, { variant: review[0], size: 'xs', children: review[1] }, 'review')
  ]
}

// The open reply of each pull request or issue, kept in memory outside its row: a row is built anew whenever its
// item changes on GitHub, and that must not throw away what is being typed.
const $replies = atom({})
function setReply(key, patch) {
  const { [key]: now, ...rest } = $replies.get()
  $replies.set(patch ? { ...rest, [key]: { ...now, ...patch } } : rest)
}

const commentId = comment => comment.url || `${comment.author}:${comment.created_at}`

function ReplyBox({ draft, login, change, cancel, post }) {
  const text = draft.text.trim()
  return jsxs('div', { className: 'agh-reply', children: [
    jsx(Textarea, { value: draft.text, autoFocus: true, rows: 4, maxLength: REPLY_MAX_CHARS, disabled: draft.busy, spellCheck: true,
      'aria-label': 'Reply', placeholder: 'Write a reply (Markdown works)', onChange: e => change(e.target.value),
      onFocus: e => { const end = e.target.value.length; e.target.setSelectionRange(end, end) } }),
    jsx('div', { className: 'agh-meta', children: draft.inline ? 'Posts in this review thread.' : 'Posts as a new comment in the conversation.' }),
    draft.error && jsx('div', { role: 'alert', className: 'agh-note', children: draft.error }),
    jsxs('div', { className: 'agh-actions', children: [
      jsx(Button, { size: 'sm', disabled: draft.busy || !text || text === draft.start.trim(), onClick: post,
        children: draft.busy ? 'Posting…' : `Post as ${login}` }),
      jsx(Button, { size: 'sm', variant: 'ghost', disabled: draft.busy, onClick: cancel, children: 'Cancel' })
    ] })
  ] })
}

function CommentPanel({ ctx, repo, number, thread, preview }) {
  const key = `${repo}#${number}`
  const draft = useValue($replies)[key]
  const [expanded, setExpanded] = useState(!!draft)
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(draft ? draft.shown : null)
  const load = async e => {
    e?.stopPropagation?.()
    if (expanded) { setExpanded(false); return }
    setExpanded(true)
    if (result && !result.error) return // an error is retried on the next expand
    setLoading(true)
    try {
      const q = new URLSearchParams({ repo, number: String(number), ...(thread ? { thread } : {}) })
      const response = await ctx.rest(`/comments?${q}`)
      setResult(response?.ok ? { comments: response.comments || [], login: response.login || '' } : { error: response?.message || 'Comments unavailable.' })
    } catch (err) { setResult({ error: err?.message || 'Comments unavailable.' }) }
    finally { setLoading(false) }
  }
  const rows = (result?.comments || []).slice(0, COMMENT_COUNT)
  // A conversation has no threads on GitHub, so a reply there starts by naming who it answers.
  const startReply = comment => {
    const inline = comment.kind === 'inline' && !!comment.id
    const named = /^[A-Za-z0-9-]+$/.test(comment.author || '') && comment.author !== 'Unknown' && comment.author !== result.login
    const start = !inline && named ? `@${comment.author} ` : ''
    setReply(key, { target: commentId(comment), inline, comment: inline ? comment.id : null, start, text: start, busy: false, error: '', shown: result })
  }
  const post = async () => {
    const now = $replies.get()[key]
    if (!now || now.busy) return
    setReply(key, { busy: true, error: '' })
    try {
      const res = await ctx.rest('/reply', { method: 'POST', body: { repo, number, body: now.text, login: result.login,
        ...(now.comment ? { comment: now.comment } : {}), ...(thread ? { thread } : {}) } })
      if (!res?.ok) {
        const shown = res?.login ? { ...result, login: res.login } : result // the token's account changed
        setResult(shown)
        setReply(key, { busy: false, error: res?.message || 'The reply was not posted.', shown })
        return
      }
      setReply(key, null)
      setResult({ ...result, comments: [res.comment, ...result.comments] })
      host.notify({ kind: 'info', message: `Reply posted on ${key}.` })
    } catch (err) {
      setReply(key, { busy: false, error: `Hermes did not confirm the reply (${err?.message || 'no answer'}). Check GitHub before you post it again.` })
    }
  }
  const clip = (body, limit, mark) => body.length > limit ? `${body.slice(0, limit).trimEnd()}${mark}` : body
  return jsxs('div', { className: 'agh-comments', onClick: e => e.stopPropagation(), children: [
    preview && jsx('div', { className: 'agh-comment-preview', children:
      `${preview.author || 'Unknown'} · ${preview.created_at ? relativeTime(Date.parse(preview.created_at)) : 'recently'} · ${clip(preview.body, COMMENT_PREVIEW_CHARS, '…')}` }),
    jsx(Button, { size: 'sm', variant: 'ghost', onClick: load, 'aria-expanded': expanded, children: expanded ? 'Collapse comments' : 'Expand comments' }),
    expanded && (loading ? jsx('div', { role: 'status', className: 'agh-note', children: 'Loading comments…' })
      : result?.error ? jsx('div', { role: 'status', className: 'agh-note', children: result.error })
      : !rows.length ? jsx('div', { role: 'status', className: 'agh-note', children: 'No comments to show.' })
      : jsx('div', { className: 'agh-comment-list', children: rows.map((comment, i) => jsxs('div', { className: 'agh-comment', children: [
        jsx('div', { className: 'agh-meta', children: `${comment.author || 'Unknown'} · ${comment.kind}${comment.path ? ` · ${comment.path}` : ''}` }),
        jsx('div', { className: 'agh-comment-body', children: clip(comment.body, COMMENT_BODY_CHARS, ' [cut]') }),
        jsxs('div', { className: 'agh-actions', children: [
          !draft && result.login && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => startReply(comment), children: 'Reply' }),
          comment.url && jsx(Button, { size: 'sm', variant: 'ghost', onClick: e => { e.stopPropagation(); open(ctx, comment.url) }, children: 'Open on GitHub' })
        ] }),
        draft?.target === commentId(comment) && jsx(ReplyBox, { draft, login: result.login, post,
          change: text => setReply(key, { text }), cancel: () => setReply(key, null) })
      ] }, `${comment.url || i}`)) }))
  ] })
}

const visibilityKey = pr => pr?.key || (pr?.repo && pr?.number ? `${pr.repo}#${pr.number}` : null)
const visibilityTitle = 'Hidden in this local mirror only. Nothing is changed, closed, muted or marked on GitHub or Gitea.'
function VisibilityButton({ pr, change, busy }) {
  const key = visibilityKey(pr)
  return key && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, title: visibilityTitle,
    onClick: () => change([key], !pr.hidden), children: pr.hidden ? 'Unhide' : 'Hide' })
}

function selectable(t) {
  let kind = t.type === 'Issue' ? 'issue' : t.type === 'PullRequest' || t.type === 'Pull' ? 'pull_request' : null
  const giteaPath = String(t.api_url || '').match(/\/repos\/[^/]+\/[^/]+\/(pulls|issues)\/(\d+)$/)
  if (t.source === 'Gitea' && giteaPath) kind = giteaPath[1] === 'pulls' ? 'pull_request' : 'issue'
  if (!kind) return null
  const number = Number(giteaPath?.[2] || t.pr?.number || String(t.comment_key || '').split('#').at(-1))
  if (!Number.isSafeInteger(number) || number < 1) return null
  return { service: t.source || 'GitHub', repository: t.repo, number, kind, notification: t.id }
}
const selectedKey = item => `${item.service}:${item.repository.toLowerCase()}#${item.number}:${item.kind}`
function SelectItemBox({ item, selected, toggle }) {
  if (!item) return null
  return jsx('input', { type: 'checkbox', className: 'agh-select', checked: !!selected, 'aria-label': `Select ${item.service} ${item.repository}#${item.number}`,
    onClick: e => e.stopPropagation(), onChange: e => toggle(item, e.target.checked) })
}

function Thread({ ctx, t, act, busy, review, runs, multi, changeVisibility, visibilityBusy, selected = {}, toggle = () => {} }) {
  const send = action => act({ thread: t.id, action })
  const item = selectable(t)
  const go = () => {
    open(ctx, t.url)
    if (t.unread) send('read')
  }
  return jsxs('article', { className: 'agh-row', 'data-unread': t.unread, 'data-hidden': !!t.pr?.hidden, children: [
    t.unread && jsx('span', { className: 'agh-dot', 'aria-label': 'Unread' }),
    jsxs('div', { className: 'agh-main', role: 'link', tabIndex: 0, title: t.url, onClick: go,
      onKeyDown: e => { if (e.key === 'Enter') go() }, children: [
        jsx('h3', { className: 'agh-row-title', children: t.title || t.repo }),
        jsxs('div', { className: 'agh-meta', children: [
          jsx(Badge, { variant: 'muted', size: 'xs', children: TYPE[t.type] || t.type || 'Thread' }),
          t.source && (multi || t.source !== 'GitHub') && jsx(Badge, { variant: 'muted', size: 'xs', children: t.source }),
          jsx(PrBadges, { pr: t.pr }),
          t.pr?.hidden && jsx(Badge, { variant: 'muted', size: 'xs', children: 'Hidden' }),
          jsx('span', { children: [t.repo, REASON[t.reason] || t.reason.replace(/_/g, ' '), t.comment_url ? 'new comment' : '',
            ago(t.updated_at)].filter(Boolean).join(' · ') })
        ] })
      ] }),
    t.source === 'GitHub' && t.comment_key && (() => {
      const split = t.comment_key.lastIndexOf('#')
      return split > 0 ? jsx(CommentPanel, { ctx, repo: t.comment_key.slice(0, split), number: Number(t.comment_key.slice(split + 1)),
        thread: t.id, preview: t.comment_preview?.[0] }) : null
    })(),
    jsxs('div', { className: 'agh-actions', children: [
      jsx(SelectItemBox, { item, selected: Boolean(item && selected[selectedKey(item)]), toggle }),
      jsx(Button, { size: 'sm', variant: 'outline', onClick: go, children: 'Open' }),
      t.pr && VisibilityButton({ pr: t.pr, change: changeVisibility, busy: visibilityBusy }),
      t.unread && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, onClick: () => send('read'), children: 'Mark read' }),
      jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy,
        title: t.source === 'Gitea' ? 'Remove it from this inbox until there is something new (Gitea has no Done; a notification is marked read there)'
          : 'Remove it from your GitHub inbox',
        onClick: () => send('done'), children: 'Done' }),
      t.source === 'GitHub' && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, title: 'Stop notifications for this thread and mark it done',
        onClick: () => send('mute'), children: 'Unsubscribe' })
    ] }),
    t.pr && t.pr.state === 'open' && t.pr.repo && jsx(PrActions, { ctx, review, runs: runs?.[`${t.pr.repo}#${t.pr.number}`],
      pr: { repo: t.pr.repo, number: t.pr.number, author: t.pr.author, mine: !!t.pr.mine, in_my_repos: !!t.pr.in_my_repos,
        own_repo: !!t.pr.own_repo } })
  ] })
}

// Review locally: a visible chat in the review profile that you can read and talk to. The server builds the prompt;
// this opens the chat, submits it once and remembers the chat for that head. Nothing here writes to GitHub.
const COMPOSER_TRIES = 20
const opening = new Set()
let bulkOpening = false

async function openSelectedChat(ctx, items) {
  if (bulkOpening) return false
  bulkOpening = true
  try {
    return await createSelectedChat(ctx, items)
  } catch (err) {
    host.notify({ kind: 'error', message: `Could not open the selected items: ${err?.message || 'no answer'}` })
    return false
  } finally { bulkOpening = false }
}

async function createSelectedChat(ctx, items) {
  if (typeof host.openSession !== 'function' || !host.composer?.setDraft) {
    host.notify({ kind: 'error', message: 'This version of Hermes cannot open a chat draft.' })
    return false
  }
  if (!items.length || items.length > 10) {
    host.notify({ kind: 'info', message: 'A chat can contain at most 10 selected items. No items were dropped.' })
    return false
  }
  const res = await ctx.rest('/open-items', { method: 'POST', body: { items: items.map(({ service, repository, number, kind }) => ({ service, repository, number, kind })) } })
  if (!res?.ok) { host.notify({ kind: 'error', message: res?.message || 'Could not prepare the selected items.' }); return false }
  const route = await hereRoute(res.profile)
  const release = await hold(route)
  try {
    const made = await ask(route, res.profile, 'session.create', { hidden: false, title: res.title })
    const id = made?.stored_session_id || made?.session_id
    if (!id) throw new Error('the gateway did not return a session')
    await host.openSession(id, { profile: res.profile, awaitHydration: true, expectHistory: false })
    let staged = false
    for (let n = 0; n < COMPOSER_TRIES && !staged; n++) {
      if (n) await wait(ctx, 150)
      staged = await host.composer.setDraft(id, res.prompt)
    }
    if (!staged) throw new Error('the chat opened, but its composer did not accept the draft')
    return true
  } finally { release() }
}

// The profile on the connection this page's backend is on; the same profile name can exist on another machine.
async function hereRoute(profile) {
  const id = host.state?.connectionId?.get?.()
  if (id && typeof host.profileRoutes === 'function') {
    const here = ((await host.profileRoutes()) || []).find(r => r.connectionId === id && (r.targetProfile || r.profile) === profile)
    if (here) return here
  }
  return routeFor(profile)
}

async function localChat(ctx, base) {
  const res = await ctx.rest('/local-review', { method: 'POST', body: base })
  if (!res?.ok) {
    host.notify({ kind: 'info', message: res?.message || 'Nothing was started.' })
    return false
  }
  const route = await hereRoute(res.profile)
  const release = await hold(route)
  try {
    const record = extra => ctx.rest('/local-review-record', { method: 'POST',
      body: { ...base, head: res.head, profile: res.profile, ...extra } }).catch(() => null)
    // Nothing is sent unless it is remembered first: an unremembered chat would be reviewed again on the next click.
    const remember = async extra => {
      const saved = await record(extra)
      if (!saved?.ok) throw new Error(saved?.message || 'The chat could not be remembered, so nothing was sent.')
    }
    let id = res.session_id
    if (id) {
      try {
        await ask(route, res.profile, 'session.resume', { session_id: id, omit_messages: true })
      } catch (err) {
        // Only a chat the gateway says is gone is replaced; any other failure keeps it, so it is never doubled.
        if (!/session not found|^not_found$/i.test(err?.message || '')) throw err
        await record({ session_id: id, forget: true })
        id = ''
      }
    }
    const sent = Boolean(id) && res.sent
    if (!id) {
      // No source: the gateway's own default keeps the chat in the session list on every supported version.
      const made = await ask(route, res.profile, 'session.create', { hidden: false, title: res.title })
      id = made?.stored_session_id || made?.session_id
      if (!id) throw new Error('the gateway did not return a session')
      await remember({ session_id: id })
    }
    // A click on Review locally is a navigation: resume even over a cached view. No history is required, so a chat
    // whose first turn never landed still opens instead of timing out.
    await host.openSession(id, { profile: res.profile, awaitHydration: true, expectHistory: false, forceResume: sent })
    if (sent) return true
    await wait(ctx, 300)
    await remember({ session_id: id, sent: true })   // claims the one send, also against another window
    for (let n = 0; n < COMPOSER_TRIES; n++) {
      if (n) await wait(ctx, 150)
      if (host.composer.submit(id, res.prompt)) return true
    }
    await record({ session_id: id, sent: false })    // not taken: the next click may send it
    host.notify({ kind: 'error', message: `A chat is open in ${res.profile}, but its message box did not answer. Click Review locally again.` })
    return false
  } finally {
    release()
  }
}

// One at a time per pull request, so a double click opens one chat. Never throws.
async function openLocalReview(ctx, base) {
  const key = `${base.repo}#${base.number}`
  if (opening.has(key)) return false
  opening.add(key)
  try {
    if (typeof host.openSession !== 'function' || !host.composer) {
      host.notify({ kind: 'error', message: 'This version of Hermes cannot open and submit a review chat.' })
      return false
    }
    return await localChat(ctx, base)
  } catch (err) {
    host.notify({ kind: 'error', message: `Could not open the local review: ${err?.message || 'no answer'}` })
    return false
  } finally {
    opening.delete(key)
  }
}

// Review and agent work for an open pull request. The backend plans (which account, which session or profile,
// what to say) and keeps one run per action, pull request and head. This starts the run detached through the
// gateway's session API (host.requestProfile): no chat opens, nothing navigates and the composer is never used.
// The page and the chat you are in stay selected; the result opens only when you choose Open result.
const POLL_RUN_MS = 4_000
const CAPABILITY = 'durable-admission-v1'
const driving = new Set()

class Unsupported extends Error {}

// The route to a profile's gateway, from the host's credential-free route list. Prefers this computer's own.
async function routeFor(profile) {
  if (typeof host.requestProfile !== 'function' || typeof host.profileRoutes !== 'function') {
    throw new Unsupported('This version of Hermes cannot run work in the background.')
  }
  const routes = (await host.profileRoutes()) || []
  const mine = routes.filter(r => r.targetProfile === profile || r.profile === profile)
  const route = mine.find(r => r.mode === 'local') || mine[0]
  if (!route) throw new Unsupported(`No connection to the ${profile} profile.`)
  return route
}

// Keep the route's socket open across the session-scoped calls and for the life of the run: the gateway reaps a
// session its pooled socket minted when that socket closes. A host without it just goes without.
async function hold(route) {
  try {
    if (typeof host.retainProfile === 'function') return (await host.retainProfile(route)) || (() => {})
  } catch { /* go without */ }
  return () => {}
}

// Every session and prompt call goes through here, so none can leave out the profile: on a connection that serves
// several profiles, the gateway scopes the call by this field, and without it the call would reach the wrong one.
function ask(route, profile, method, params) {
  if (!profile) throw new Error(`No profile for ${method}.`)
  return host.requestProfile(route, method, { ...params, profile })
}

// The capability list of the gateway that serves this route. runtime.describe takes no params, but Desktop adds
// `profile` to every call for a profile that shares the window's socket, and the gateway refuses that. Only then the
// window's own socket is asked, without a profile: it must be on the route's connection, and it must take a read that
// names the profile (a gateway refuses a profile it does not serve), so another gateway's answer never counts.
async function describe(route, profile) {
  try {
    return await host.requestProfile(route, 'runtime.describe', {})
  } catch (err) {
    const added = err?.data?.reason === 'invalid_params' && err.data.fields?.includes?.('profile')
    const here = host.state?.connectionId?.get?.() === route.connectionId
    const socket = added && here && typeof host.getGateway === 'function' ? host.getGateway() : null
    if (!socket) throw err
    const info = await socket.request('runtime.describe', {})
    await socket.request('session.list', { limit: 1, profile })
    return info
  }
}

// Feature detection from the gateway's own capability list, never by trying and seeing. A refused or failed check is
// never support.
async function detach(route, profile) {
  let info
  try {
    info = await describe(route, profile)
  } catch (err) {
    throw new Unsupported(`The gateway did not describe its capabilities, so nothing was started (${err?.message || 'no answer'}).`)
  }
  if (!Array.isArray(info?.capabilities) || !info.capabilities.includes(CAPABILITY)) {
    throw new Unsupported('This gateway cannot run work in the background (no durable admission), so nothing was started.')
  }
}

const report = (ctx, run, body) => ctx.rest('/run-report', { method: 'POST', body: { run, ...body } })
  .then(res => { queryClient.invalidateQueries({ queryKey: KEY }); return res }, () => null)

class Cancelled extends Error {}
class Unconfirmed extends Error {}
const SUBMIT_TRIES = 4

// A cancel that lands before the page starts sending settles the record as cancelled; read it back right before
// anything is sent, so a run cancelled while it was starting is never submitted. The last check also claims the
// run for sending, in the same step on the backend: a cancel after that cannot end the record, it only asks, and
// the gateway's receipt then decides how the run ended.
async function stillWanted(ctx, run, claim = false) {
  const now = await report(ctx, run.id, { detail: 'Sending.', ...(claim ? { sending: true } : {}) })
  if (now?.run && now.run.state !== 'queued' && now.run.state !== 'running') throw new Cancelled('Cancelled before it was sent.')
}

// The session to submit to: the recorded one when the gateway can still use it, else a hidden session in the
// fallback profile. Both stay in the background; the fallback is reported on the row.
async function startOn(ctx, route, profile, run, prompt, session) {
  const req = (r, method, params) => ask(r, profile, method, params)
  await stillWanted(ctx, run)
  let sid = session
  if (sid) {
    try {
      await req(route, 'session.resume', { session_id: sid, omit_messages: true })
    } catch {
      return null
    }
  } else {
    const made = await req(route, 'session.create', { request_id: run.request_id, source: 'tool', hidden: true,
      title: `GitHub ${run.action === 'review' ? 'review' : 'work'} ${run.repo}#${run.number}` })
    sid = made?.session_id
    if (!sid) throw new Error('The gateway did not return a session.')
  }
  await stillWanted(ctx, run, true)
  // The gateway's durable admission keys a prompt by session and submission id, so asking again with the same ids
  // is answered with the admission it already made, never a second prompt. A lost answer is asked again here; if
  // none comes, the run ends unconfirmed and its Retry keeps these ids (runs.py), so it can still not send twice.
  let sent = null
  let lost = null
  for (let n = 0; n < SUBMIT_TRIES && !sent; n++) {
    if (n) await wait(ctx, POLL_RUN_MS * n)
    try {
      sent = await req(route, 'prompt.submit', { session_id: sid, text: prompt, submission_id: run.submission_id })
    } catch (err) {
      lost = err
    }
  }
  if (!sent) throw new Unconfirmed(lost?.message || 'no answer')
  if (!sent.admission_id) throw new Error('The gateway did not accept the request.')
  return { session_id: sid, admission_id: sent.admission_id }
}

// Receipt of one admission to the run states the page shows. Only a receipt the page recognizes can say how a run
// is going; anything else (an unknown status, a terminal receipt without an outcome) answers null and the run stays
// open, because only the gateway's own word may end an admitted run (runs.py refuses any other end for one).
function fromReceipt(rec, cancelRequested) {
  if (rec?.status === 'queued') return ['queued', 'Waiting its turn.']
  if (rec?.status === 'started') return ['running', 'Running.']
  if (rec?.status === 'terminal') {
    const o = String(rec.outcome || '')
    if (o === 'completed') return ['completed', 'Finished.']
    // Cancelled only when a cancel is established: the gateway says so, or this run asked for one. The gateway also
    // interrupts work for its own reasons (a restart, a stop elsewhere), and that is a failure, with Retry.
    if (o === 'cancelled' || (cancelRequested && o && o !== 'failed')) return ['cancelled', 'Cancelled.']
    if (o === 'interrupted') return ['failed', 'The gateway interrupted the run before it finished.']
    if (o) return ['failed', `The run ended: ${o}.`]
  }
  return null
}

// Losing contact with the gateway says nothing about how the run is going: the run stays open (no Failed, so no
// Retry that could send it twice) and the page keeps asking, backing off, and again after a reload. The note is
// written once per loss, so a long outage does not keep the record fresh and the six-hour silence rule can still
// close a run the gateway is never heard from again.
const LOST = 'Lost contact with the gateway; still checking how the run is going.'
const UNREAD = 'The gateway gave an answer the page does not recognize; still checking how the run is going.'

async function follow(ctx, run, release) {
  if (driving.has(run.id) || !run.admission_id || !run.session_id) {
    release?.()
    return
  }
  driving.add(run.id)
  let free = release
  let shown = run.detail === LOST || run.detail === UNREAD ? run.detail : null
  const lost = async (why = LOST) => {
    if (shown !== why) await report(ctx, run.id, { detail: why })
    shown = why
  }
  try {
    const route = await routeFor(run.profile)
    free = free || await hold(route)
    let misses = 0
    for (let n = 0; n < 3000; n++) {
      let rec
      try {
        rec = await ask(route, run.profile, 'prompt.receipt', { session_id: run.session_id, admission_id: run.admission_id })
      } catch {
        misses++
        await lost()
        await wait(ctx, POLL_RUN_MS * Math.min(misses, 15))
        continue
      }
      misses = 0
      const read = fromReceipt(rec, run.cancel_requested)
      if (!read) {
        await lost(UNREAD)
        await wait(ctx, POLL_RUN_MS)
        continue
      }
      shown = null
      const [state, detail] = read
      const over = state !== 'queued' && state !== 'running'
      // The admission rides along, so the record knows the run is the gateway's even if the report that first
      // carried it was lost. An end is only the page's word: the backend ends the run when Hermes' own store shows
      // it ended (ledger.py), so until the record says so the page keeps asking.
      const now = await report(ctx, run.id, { state, detail, profile: run.profile, session_id: run.session_id,
        admission_id: run.admission_id })
      const open = now?.run && (now.run.state === 'queued' || now.run.state === 'running')
      if (!open) return
      if (!over && now.run.state !== state) return
      await wait(ctx, POLL_RUN_MS)
    }
  } catch {
    await lost()   // no route to the profile right now: left open, picked up again on the next refresh
  } finally {
    driving.delete(run.id)
    free?.()
  }
}

const wait = (ctx, ms) => new Promise(resolve => { ctx.setTimeout(resolve, ms) })

// Start one planned run in the background. Resolves to what the row and the caller need; never throws.
async function launch(ctx, started) {
  const { run, plan } = started
  const target = plan.target
  let release = null
  try {
    const profile = target.profile
    const route = await routeFor(profile)
    let live = route
    await detach(route, profile)
    release = await hold(route)
    let where = null
    let note = ''
    if (target.type === 'session') {
      where = await startOn(ctx, route, profile, run, plan.prompt, target.session_id)
      if (!where) note = ` That session could not be used in the background; sent to ${plan.fallback.profile}.`
    }
    let used = profile
    if (!where) {
      used = target.type === 'session' ? plan.fallback.profile : profile
      if (used !== profile) {
        const fb = await routeFor(used)
        await detach(fb, used)
        release?.()
        release = await hold(fb)
        live = fb
        where = await startOn(ctx, fb, used, run, plan.prompt, null)
      } else {
        where = await startOn(ctx, route, used, run, plan.prompt, null)
      }
    }
    const logged = await report(ctx, run.id, { state: 'running', detail: `Sent to ${used}.${note}`, profile: used,
      session_id: where.session_id, admission_id: where.admission_id })
    const asked = logged?.run?.cancel_requested === true
    const over = logged?.run && logged.run.state !== 'queued' && logged.run.state !== 'running'
    if (asked || over) {
      // A cancel landed after the run was claimed for sending, before the gateway admitted it: stop what was admitted.
      // The record stays open and the gateway's receipt decides how it ended, so a refused cancel or a prompt that
      // finished anyway is never shown as Cancelled.
      try {
        await ask(live, used, 'prompt.cancel', { session_id: where.session_id, admission_id: where.admission_id })
      } catch { /* the receipt below says what really happened */ }
      if (over) {
        release?.()
        release = null
        return { ok: false, why: 'Cancelled before it was sent.', cancelled: true }
      }
    }
    const handoff = release
    release = null
    void follow(ctx, { ...run, profile: used, session_id: where.session_id, admission_id: where.admission_id, cancel_requested: asked }, handoff)
    return { ok: true, note: asked ? `${note} Cancelling.` : note }
  } catch (err) {
    release?.()
    if (err instanceof Cancelled) return { ok: false, why: err.message, cancelled: true }
    const why = err instanceof Unsupported ? err.message
      : err instanceof Unconfirmed ? `The gateway did not confirm the request (${err.message}). Retry asks again under the same request, so it is never sent twice.`
      : `Could not start: ${err?.message || 'the gateway refused'}`
    await report(ctx, run.id, { state: 'failed', detail: why })
    return { ok: false, why }
  }
}

// Ask the backend to plan and open the run, then start it. A run already active or done for this head starts
// nothing and says so. Retry opens a new run for the same head, only once the earlier one is over.
async function startRun(ctx, action, base, extra = {}) {
  let res
  try {
    res = await ctx.rest('/run-start', { method: 'POST', body: { action, ...base, ...extra } })
  } catch (err) {
    host.notifyError(err, 'Could not prepare that')
    return { ok: false }
  }
  if (!res?.ok) {
    host.notify({ kind: 'info', message: res?.message || 'Nothing was sent.' })
    return { ok: false }
  }
  if (!res.started) {
    host.notify({ kind: 'info', message: res.message })
    queryClient.invalidateQueries({ queryKey: KEY })
    return { ok: true, started: false }
  }
  queryClient.invalidateQueries({ queryKey: KEY })
  const out = await launch(ctx, res)
  host.notify({ kind: out.ok ? 'info' : 'error', message: out.ok ? `${res.message}${out.note || ''}` : out.why })
  return { ok: out.ok, started: true }
}

// Stop a run. Before it reached the gateway the backend settles it; after, the gateway's own cancel does, and
// the row says cancelled only when the gateway reports the run ended.
async function cancelRun(ctx, run) {
  let res
  try {
    res = await ctx.rest('/run-cancel', { method: 'POST', body: { run: run.id } })
  } catch (err) {
    host.notifyError(err, 'Could not cancel that')
    return
  }
  queryClient.invalidateQueries({ queryKey: KEY })
  const now = res?.run
  if (!now || now.state === 'cancelled' || !now.admission_id) return
  try {
    const route = await routeFor(now.profile)
    await ask(route, now.profile, 'prompt.cancel', { session_id: now.session_id, admission_id: now.admission_id })
    void follow(ctx, now)
  } catch (err) {
    host.notify({ kind: 'error', message: `The run could not be stopped: ${err?.message || 'the gateway refused'}` })
    await report(ctx, now.id, { detail: 'Cancel was requested but the gateway did not confirm it.' })
  }
}

// Open the finished run's chat, only when the user asks.
function openResult(run) {
  void host.openSession(run.session_id, { profile: run.profile })
}

const RUN_LABEL = { queued: 'Queued', running: 'Running', completed: 'Completed', failed: 'Failed', cancelled: 'Cancelled' }
const ACTION_LABEL = { review: 'Review', work: 'Work on comments' }

// One nonintrusive status line for a run, with Cancel while it is going and Open result / Retry when it is over.
function RunStatus({ ctx, run, retry }) {
  if (!run) return null
  const over = !run.active
  return jsxs('div', { className: 'agh-run', 'data-state': run.state, children: [
    jsx(Badge, { variant: { completed: 'success', failed: 'destructive', cancelled: 'muted' }[run.state] || 'warn', size: 'xs',
      children: `${ACTION_LABEL[run.action]}: ${RUN_LABEL[run.state]}` }),
    jsx('span', { className: 'agh-ok', children: run.detail }),
    run.active && !run.cancel_requested && jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => void cancelRun(ctx, run),
      children: 'Cancel' }),
    run.active && run.cancel_requested && jsx('span', { className: 'agh-ok', children: 'Cancelling' }),
    over && run.session_id && jsx(Button, { size: 'sm', variant: 'outline', onClick: () => openResult(run), children: 'Open result' }),
    over && run.state !== 'completed' && retry && jsx(Button, { size: 'sm', variant: 'ghost', onClick: retry, children: 'Retry' })
  ] })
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

function PrActions({ ctx, pr, review, runs }) {
  // Review is one button. It uses this profile's default reviewer; with one eligible account that account; and
  // an account that opened the pull request is never offered. A "Review as…" picker overrides it for this pull
  // request only. The server applies the same rule and stays the authority.
  const eligible = reviewChoices(review, pr.author)
  const [picking, setPicking] = useState(false)
  const [override, setOverride] = useState('')
  const [busy, setBusy] = useState(false)
  const [merge, setMerge] = useState(null)
  const [posting, setPosting] = useState(null)   // a posted review waiting for its confirmation
  const auto = defaultReviewer(review, eligible)
  const asked = eligible.some(a => a.id === override) ? override : ''
  const target = asked || auto?.id || ''
  const base = { repo: pr.repo, number: pr.number }
  const run = async (action, extra, after) => {
    setBusy(true)
    try {
      if ((await startRun(ctx, action, base, extra)).ok) after?.()
    } finally {
      setBusy(false)
    }
  }
  const mine = runs || {}
  // Which buttons: the setting for your own repositories or for everyone else's (the server says which this is).
  const outside = !pr.own_repo
  const mode = review?.modes?.[outside ? 'outside' : 'own'] || 'post'
  // A review posted where you are only a guest says so and is confirmed first, whatever the setting.
  const post = (extra, after) => (outside ? setPosting({ extra, after }) : void run('review', extra, after))
  const reviewLocally = async () => {
    setBusy(true)
    try {
      await openLocalReview(ctx, base)
    } finally {
      setBusy(false)
    }
  }
  const postLabel = outside ? (target ? `Post review as ${target}` : 'Post review') : target ? `Review as ${target}` : 'Review'
  const localButton = mode !== 'post' && jsx(Button, { size: 'sm', className: 'agh-review-button', variant: 'outline', disabled: busy,
    title: 'Open a chat in the review profile and review this pull request there. Nothing is posted to GitHub.',
    onClick: reviewLocally, children: 'Review locally' }, 'local')
  const postButtons = mode !== 'local' && [
    jsx(Button, { size: 'sm', className: 'agh-review-button', variant: 'outline', disabled: busy || !eligible.length || !!mine.review?.active,
      title: !eligible.length ? 'No configured account can review this pull request (the one account that could has opened it)'
        : target ? `Ask for one review as ${target}, posted to GitHub. Nothing is posted until the agent does it.` : 'Choose which account reviews',
      onClick: () => (target ? post(asked ? { account: asked } : {}, () => setPicking(false)) : setPicking(true)),
      children: postLabel }, 'post'),
    eligible.length > 1 && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, 'aria-expanded': picking,
      title: 'Review this pull request as a different account', onClick: () => setPicking(v => !v), children: 'Review as…' }, 'as')
  ]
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
    outside && mode === 'both' ? [localButton, postButtons] : [postButtons, localButton],
    pr.mine && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy || !!mine.work?.active,
      title: 'Have the agent that opened it (or the fallback profile) work on its comments and review findings, in the background',
      onClick: () => run('work', {}), children: 'Work on comments' }),
    (pr.mine || pr.in_my_repos) && jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy,
      title: 'Merge it, only when CI is green on its current head, it is approved and nothing is unresolved',
      onClick: startMerge, children: 'Merge' }),
    mine.review && jsx(RunStatus, { ctx, run: mine.review,       retry: mode === 'local' ? null : () => post({ ...(asked ? { account: asked } : {}), retry: true }) }),
    mine.work && jsx(RunStatus, { ctx, run: mine.work, retry: () => run('work', { retry: true }) }),
    mode !== 'local' && picking && eligible.length > 1 && jsx(SegmentedControl, { value: target, onChange: id => { setOverride(id) },
      options: eligible.map(a => ({ id: a.id, label: a.id })) }),
    posting && jsx(ConfirmDialog, { open: true, onClose: () => setPosting(null),
      onConfirm: () => { void run('review', { ...posting.extra, confirmed: true }, posting.after) },
      title: `Post a review on ${pr.repo}#${pr.number}?`, confirmLabel: target ? `Post as ${target}` : 'Post review',
      description: `${pr.repo} is not your repository. The review is posted to GitHub${target ? ` as ${target}` : ''}, where others can see it.` }),
    merge && jsx(ConfirmDialog, { open: true, destructive: true, onClose: () => setMerge(null), onConfirm: confirmMerge,
      title: `Merge ${pr.repo}#${pr.number}?`, confirmLabel: `Merge (${merge.method})`, busyLabel: 'Merging',
      description: `${merge.title} into ${merge.base || 'the base branch'}, at ${merge.head.slice(0, 8)}. ` +
        'This cannot be undone from here. GitHub refuses it if anything changed since this check.',
      children: jsx('ul', { className: 'agh-gates', children: merge.gates.map(g =>
        jsx('li', { key: g.id, children: `✓ ${g.label}` })) }) })
  ] })
}

function PullRequest({ ctx, pr, review, runs, changeVisibility, visibilityBusy, selected = {}, toggle = () => {} }) {
  const go = () => open(ctx, pr.url)
  const item = { service: 'GitHub', repository: pr.repo, number: pr.number, kind: 'pull_request' }
  return jsxs('article', { className: 'agh-row', 'data-unread': true, 'data-hidden': !!pr.hidden, children: [
    jsxs('div', { className: 'agh-main', role: 'link', tabIndex: 0, title: pr.url, onClick: go,
      onKeyDown: e => { if (e.key === 'Enter') go() }, children: [
        jsx('h3', { className: 'agh-row-title', children: pr.title }),
        jsxs('div', { className: 'agh-meta', children: [
          jsx(PrBadges, { pr }),
          pr.hidden && jsx(Badge, { variant: 'muted', size: 'xs', children: 'Hidden' }),
          jsx('span', { children: [`${pr.repo}#${pr.number}`, pr.author ? `by ${pr.author}` : '', ago(pr.updated_at)]
            .filter(Boolean).join(' · ') })
        ] })
      ] }),
    jsx('div', { className: 'agh-actions', children: [
      jsx(SelectItemBox, { item, selected: Boolean(selected[selectedKey(item)]), toggle }),
      VisibilityButton({ pr, change: changeVisibility, busy: visibilityBusy })
    ] }),
    jsx(CommentPanel, { ctx, repo: pr.repo, number: pr.number, preview: (() => {
      try { return JSON.parse(pr.comments || '[]')[0] || null } catch { return null }
    })() }),
    pr.state === 'open' && jsx(PrActions, { ctx, review, runs: runs?.[`${pr.repo}#${pr.number}`], pr: { repo: pr.repo, number: pr.number, author: pr.author, mine: !!pr.mine, in_my_repos: !!pr.in_my_repos,
      own_repo: !!pr.own_repo } })
  ] })
}

// The repository filter works on what the page already has: every thread and waiting pull request of the current view.
// A repository is its service and name, since GitHub and Gitea can hold the same one.
const ALL_REPOS = 'all'
const repoKey = (source, repo) => `${source || 'GitHub'}:${repo}`
const threadRepo = t => repoKey(t.source, t.repo)
const prRepo = pr => repoKey('GitHub', pr.repo)
const repoName = key => key.slice(key.indexOf(':') + 1)

function repoOptions(data, repo) {
  const keys = new Set([...(data?.threads || []).map(threadRepo),
    ...Object.values(data?.pull_requests || {}).flatMap(rows => (rows || []).map(prRepo))])
  if (repo !== ALL_REPOS) keys.add(repo) // a chosen repository stays listed when it has nothing left
  const names = [...keys].map(repoName)
  return [...keys].sort((a, b) => repoName(a).localeCompare(repoName(b)) || a.localeCompare(b)).map(key => ({ key,
    label: names.filter(n => n === repoName(key)).length > 1 ? `${repoName(key)} (${key.slice(0, key.indexOf(':'))})` : repoName(key) }))
}

// The page's data for one repository: its threads, waiting pull requests and unread counts.
function onlyRepo(data, repo) {
  if (!data) return data
  const threads = (data.threads || []).filter(t => repo === ALL_REPOS || threadRepo(t) === repo)
  const pulls = Object.fromEntries(Object.entries(data.pull_requests || {})
    .map(([group, rows]) => [group, (rows || []).filter(pr => repo === ALL_REPOS || prRepo(pr) === repo)]))
  if (repo === ALL_REPOS && !threads.some(t => t.pr?.hidden) && !Object.values(pulls).flat().some(pr => pr.hidden)) return data
  const unread = threads.filter(t => t.unread && !t.pr?.hidden)
  const per = { all: unread.length }
  for (const t of unread) for (const c of t.categories || []) if (c !== 'all') per[c] = (per[c] || 0) + 1
  per.waiting = Object.values(pulls).reduce((n, rows) => n + rows.filter(pr => !pr.hidden).length, 0)
  return { ...data, threads, pull_requests: pulls, unread: unread.length, category_unread: per }
}

// Mark one repository read. GitHub does it in one request; Gitea has no such request, so its items go one by one.
async function readRepo(ctx, repo, threads) {
  if (repo.startsWith('GitHub:')) return ctx.rest('/read-all', { method: 'POST', body: { repo: repoName(repo) } })
  const unread = threads.filter(t => t.unread)
  const failed = []
  for (const t of unread) {
    try {
      const res = await ctx.rest('/act', { method: 'POST', body: { thread: t.id, action: 'read' } })
      if (!res?.ok) failed.push(res?.message || 'no answer')
    } catch (err) { failed.push(err?.message || 'no answer') }
  }
  return failed.length ? { ok: false, message: `${failed.length} of ${unread.length} were not marked read: ${failed[0]}` } : { ok: true }
}

function Inbox({ ctx, data: everything, category, setCategory, repo, setRepo, view, selected = {}, toggle = () => {}, clearSelection = () => {} }) {
  const one = repo !== ALL_REPOS
  const [undoKeys, setUndoKeys] = useState([])
  const data = onlyRepo(everything, repo)
  const visibility = useMutation({ mutationFn: body => ctx.rest('/pr-visibility', { method: 'POST', body: { keys: body.keys, hidden: body.hidden } }),
    onSuccess: (res, body) => {
      if (!res?.ok) { host.notify({ kind: 'error', message: res?.message || 'Could not change visibility.' }); return }
      if (body.bulk) setUndoKeys(Array.isArray(res.changed) ? res.changed : (Array.isArray(res.keys) ? res.keys : []))
      if (body.undo) setUndoKeys([])
      queryClient.invalidateQueries({ queryKey: KEY })
    }, onError: err => host.notifyError(err, 'Could not change pull request visibility') })
  const changeVisibility = (keys, hidden, extra = {}) => visibility.mutate({ keys, hidden, ...extra })
  const done = res => {
    if (res && !res.ok && res.message) host.notify({ kind: 'error', message: res.message })
    queryClient.invalidateQueries({ queryKey: KEY })
  }
  const act = useMutation({ mutationFn: body => ctx.rest('/act', { method: 'POST', body }), onSuccess: done,
    onError: err => host.notifyError(err, 'Could not update that inbox item.') })
  const readAll = useMutation({ mutationFn: () => (one ? readRepo(ctx, repo, data?.threads || []) : ctx.rest('/read-all', { method: 'POST', body: {} })), onSuccess: done,
    onError: err => host.notifyError(err, 'Mark all read did not go through') })
  const multi = (data?.sources || []).length > 1
  const per = data?.category_unread || {}
  const cats = (data?.categories || CATEGORIES).map(c => ({ id: c.id, label: per[c.id] ? `${c.label} ${per[c.id]}` : c.label }))
  const threads = (data?.threads || []).filter(t => (view === 'all' || !t.pr?.hidden) && (category === 'all' || (t.categories || []).includes(category)))
  const shownPrs = category === 'waiting' ? Object.values(data?.pull_requests || {}).flat().filter(pr => view === 'all' || !pr.hidden)
    : threads.map(t => t.pr).filter(Boolean)
  const shownKeys = [...new Set(shownPrs.filter(pr => !pr.hidden).map(visibilityKey).filter(Boolean))]
  const hiddenPrs = category === 'waiting' ? Object.values(data?.pull_requests || {}).flat()
    : (data?.threads || []).filter(t => category === 'all' || (t.categories || []).includes(category)).map(t => t.pr).filter(Boolean)
  const hiddenCount = new Set(hiddenPrs.filter(pr => pr.hidden).map(visibilityKey).filter(Boolean)).size
  const candidates = category === 'waiting'
    ? Object.values(data?.pull_requests || {}).flat().filter(pr => view === 'all' || !pr.hidden)
      .map(pr => ({ service: 'GitHub', repository: pr.repo, number: pr.number, kind: 'pull_request' }))
    : threads.map(selectable).filter(Boolean)
  const seenSelections = new Set()
  const selectedItems = candidates.filter(item => {
    const key = selectedKey(item)
    if (!selected[key] || seenSelections.has(key)) return false
    seenSelections.add(key)
    return true
  })
  const selectedThreads = (data?.threads || []).filter(t => {
    const item = selectable(t)
    return item && selected[selectedKey(item)]
  })
  const runBulk = async action => {
    const rows = action === 'read' ? selectedThreads.filter(t => t.unread) : selectedThreads
    for (const t of rows) {
      try {
        const res = await ctx.rest('/act', { method: 'POST', body: { thread: t.id, action } })
        if (!res?.ok) host.notify({ kind: 'error', message: res?.message || `Could not mark ${t.repo}#${selectable(t).number} ${action}.` })
      } catch (err) {
        host.notifyError(err, `Could not mark ${t.repo}#${selectable(t).number} ${action}.`)
      }
    }
    queryClient.invalidateQueries({ queryKey: KEY })
  }

  const bar = jsxs('div', { className: 'agh-bar', children: [
    jsx(SegmentedControl, { value: category, onChange: value => { clearSelection(); setCategory(value) }, options: cats }),
    jsxs(Select, { value: repo, onValueChange: value => { clearSelection(); setRepo(value) }, children: [
      jsx(SelectTrigger, { 'aria-label': 'Repository', children: jsx(SelectValue, {}) }),
      jsx(SelectContent, { children: [{ key: ALL_REPOS, label: 'All repositories' }, ...repoOptions(everything, repo)]
        .map(r => jsx(SelectItem, { value: r.key, children: r.label }, r.key)) })
    ] }),
    selectedItems.length > 0 && jsx('span', { className: 'agh-note', children: `${selectedItems.length} selected. A chat supports up to 10 items; select fewer before opening.` }),
    selectedItems.length > 0 && jsx(Button, { size: 'sm', variant: 'outline', onClick: () => openSelectedChat(ctx, selectedItems),
      children: `Open ${selectedItems.length} in one chat (${data?.fallback_profile || 'coding'})` }),
    selectedItems.length > 0 && jsx(Button, { size: 'sm', variant: 'ghost', disabled: !selectedThreads.some(t => t.unread), onClick: () => runBulk('read'), children: 'Mark read' }),
    selectedItems.length > 0 && jsx(Button, { size: 'sm', variant: 'ghost', disabled: !selectedThreads.length, onClick: () => runBulk('done'), children: 'Mark done' }),
    selectedItems.length > 0 && jsx(Button, { size: 'sm', variant: 'ghost', onClick: clearSelection, children: 'Unselect' }),
    shownKeys.length > 0 && jsx(Button, { size: 'sm', variant: 'ghost', disabled: visibility.isPending, title: visibilityTitle,
      onClick: () => changeVisibility(shownKeys, true, { bulk: true }), children: 'Hide all shown' }),
    undoKeys.length > 0 && jsx(Button, { size: 'sm', variant: 'ghost', disabled: visibility.isPending,
      onClick: () => changeVisibility(undoKeys, false, { undo: true }), children: 'Undo' }),
    jsx('span', { className: 'agh-fill' }),
    category !== 'waiting' && jsx(Button, { size: 'sm', variant: 'ghost', disabled: readAll.isPending || !data?.unread,
      title: one ? `Mark every notification from ${repoName(repo)} read` : multi ? 'Mark every notification read on GitHub and Gitea' : 'Mark every notification read on GitHub',
      onClick: () => readAll.mutate(), children: one ? 'Mark repository read' : 'Mark all read' })
  ] })
  let body
  if (category === 'waiting') {
    body = jsx(PullRequests, { ctx, data, repo, view, selected, toggle, changeVisibility, visibilityBusy: visibility.isPending })
  } else if (threads.length === 0) {
    body = jsx(EmptyState, { title: view === 'unread' ? 'Nothing unread' : 'Nothing here',
      description: one ? `Nothing from ${repoName(repo)} in this view.` : category === 'all' ? 'Your GitHub inbox is clear.' : 'Nothing in this category right now.' })
  } else {
    body = jsx('div', { className: 'agh-list', children: threads.map(t =>
      jsx(Thread, { ctx, t, multi, review: data?.review, runs: data?.runs, busy: act.isPending, act: b => act.mutate(b),
        selected, toggle, changeVisibility, visibilityBusy: visibility.isPending }, `${t.id}:${t.updated_at}`)) })
  }
  return [jsx('div', { children: bar }, 'bar'), hiddenCount > 0 && jsx('div', { className: 'agh-foot', children:
    view === 'all' ? `${hiddenCount} hidden, shown dimmed. Hiding only changes this local mirror.`
      : `${hiddenCount} hidden. Switch to All to see and unhide them; hiding only changes this local mirror.` }, 'hidden-note'),
    jsx('div', { children: body }, 'body')]
}

// PRs waiting: yours waiting on a maintainer's review, others' in your repositories, and reviews asked of you.
function PullRequests({ ctx, data, repo, view, selected, toggle, changeVisibility, visibilityBusy }) {
  const prs = data?.pull_requests || {}
  const groups = [['Waiting on maintainer review', prs.maintainer], ['Your repos', prs.my_repos],
    ['Your review requested', prs.review]].map(([title, rows]) => [title, (rows || []).filter(pr => view === 'all' || !pr.hidden)])
    .filter(([, rows]) => rows.length)
  if (!groups.length) {
    return jsx(EmptyState, { title: 'No pull requests waiting',
      description: repo !== ALL_REPOS ? `Nothing from ${repoName(repo)} is waiting.` : 'Your pull requests waiting on a maintainer, and open ones in your repositories, show up here.' })
  }
  return jsx('div', { className: 'agh-list', children: groups.flatMap(([title, rows]) => [
    jsx('div', { className: 'agh-group', children: `${title} · ${rows.filter(pr => !pr.hidden).length}` }, `${title}-h`),
    ...rows.map(pr => jsx(PullRequest, { ctx, pr, review: data?.review, runs: data?.runs, selected, toggle, changeVisibility, visibilityBusy }, `${title}-${pr.key}:${pr.updated_at}`))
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
  const [repo, setRepo] = useState(() => {
    const saved = ctx.storage.get('repo', ALL_REPOS)
    return typeof saved === 'string' && /^(GitHub|Gitea):./.test(saved) ? saved : ALL_REPOS
  })
  const [screen, setScreen] = useState('main')
  const [selected, setSelected] = useState({})
  const clearSelection = () => setSelected({})
  const toggle = (item, checked) => setSelected(current => {
    const next = { ...current }, key = selectedKey(item)
    if (checked) next[key] = item
    else delete next[key]
    return next
  })
  const keep = (set, k) => v => { set(v); ctx.storage.set(k, v) }
  const query = useQuery({
    // Every category at once: the page picks the category and repository, and counts each category per repository.
    queryKey: [...KEY, view],
    queryFn: () => ctx.rest(`/items?view=${view}&category=all`),
    refetchInterval: POLL_MS
  })
  const refresh = useMutation({ mutationFn: () => ctx.rest('/refresh', { method: 'POST', body: {} }),
    onSuccess: res => {
      if (res && !res.ok && res.message) host.notify({ kind: 'info', message: res.message })
      queryClient.invalidateQueries({ queryKey: KEY })
    },
    onError: err => host.notifyError(err, 'Could not refresh') })
  const data = query.data
  // Which service and which account the page is showing, so it is never a guess whose inbox this is.
  const accounts = (data?.sources || []).map(s =>
    `${s.service} ${s.account ? `@${s.account}` : '(account unknown)'}${s.service === 'GitHub' ? '' : ` on ${s.host}`}`)
  const pageCounts = onlyRepo(data, repo)
  const waiting = pageCounts?.category_unread?.waiting || 0

  // Unread / All at the top right, as in the Advanced Inbox.
  const head = jsxs('header', { className: 'agh-head', children: [
    jsx('h2', { className: 'agh-title', children: 'Advanced Git' }),
    jsx('span', { className: 'agh-sub', children: data
      ? [accounts.length ? accounts.join(', ') : (data.login ? `GitHub @${data.login}` : ''), `${pageCounts.unread} unread`, waiting ? `${waiting} PRs waiting` : '',
          data.last_ok ? `checked ${ago(data.last_ok)}` : 'not checked yet'].filter(Boolean).join(' · ')
      : '' }),
    (query.isFetching || refresh.isPending) && jsx(GlyphSpinner, { ariaLabel: 'Refreshing' }),
    jsx(Button, { size: 'sm', variant: 'ghost', disabled: refresh.isPending, onClick: () => refresh.mutate(), children: 'Refresh' }),
    jsx(Button, { size: 'sm', variant: 'ghost', onClick: () => setScreen('settings'), children: 'Settings' }),
    jsx(SegmentedControl, { value: view, onChange: value => { clearSelection(); keep(setView, 'view')(value) },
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
    body = jsx(Inbox, { ctx, data, category, setCategory: keep(setCategory, 'category'),
      repo, setRepo: keep(setRepo, 'repo'), view, selected, toggle, clearSelection })
  }
  const automation = data?.auto?.enabled && jsx(AutoStatus, { auto: data.auto })
  const note = data?.error && jsx('div', { className: 'agh-note', children: `Last poll failed: ${data.error}` })
  const foot = data && jsx('div', { className: 'agh-foot', children:
    `GitHub has no webhook for notifications, so the gateway checks every ${data.interval}s or so. ` +
    'Read, Done and Unsubscribe change your inbox on github.com too.' +
    (accounts.length > 1 ? ' On Gitea, Mark read marks the notification read there; Done also hides it here until there is something new, and Actions runs are read and done in this inbox only.' : '') })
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

const REVIEW_MODES = [{ id: 'post', label: 'Post in background' }, { id: 'local', label: 'Review locally' },
  { id: 'both', label: 'Both buttons' }]
const REVIEW_KEYS = { own: 'own_repo_review', outside: 'outside_repo_review' }

// The two review choices are profile settings. They are written through Hermes' own plugin settings call (the one its
// plugin form uses), for the profile the backend answered for.
async function saveReviewModes(profile, changed) {
  const route = await hereRoute(profile)
  const values = Object.fromEntries(Object.entries(changed).map(([k, v]) => [REVIEW_KEYS[k], v]))
  const res = await ask(route, profile, 'plugins.manage', { action: 'settings', key: ID, values })
  if (!res?.ok) throw new Error('Hermes did not save them.')
}

const INBOX_NOTE = {
  on: 'Advanced Inbox is on in this app.',
  off: 'Advanced Inbox is not on in this app.',
  unknown: 'This version of Hermes does not say whether Advanced Inbox is on, so Auto cannot tell. Choose Always hide or Always show.'
}

// One settings form, as its own screen in the page (Back, Save, Cancel) and under Settings ▸ Plugins (Save,
// Cancel). Nothing is written until Save. The two review choices are the only profile settings edited here; the
// token and the polling settings are not: the
// token goes through Hermes' own secure Set flow, so this only shows whether it is set.
function SettingsForm({ ctx, onClose }) {
  const saved = { popups: useValue($popups), inboxPopups: useValue($inboxPopups) }
  const inbox = useValue($inboxState)
  const query = useQuery({ queryKey: SETTINGS_KEY, queryFn: () => ctx.rest('/settings') })
  const [draft, setDraft] = useState(saved)
  const [confirmBack, setConfirmBack] = useState(false)
  const [modes, setModes] = useState({})   // unsaved review choices only
  const [saving, setSaving] = useState(false)
  const data = query.data
  const stored = data?.review_modes
  const changed = Object.fromEntries(Object.entries(modes).filter(([k, v]) => stored && stored[k] !== v))
  const profileDirty = Object.keys(changed).length > 0
  const dirty = settingsDirty(draft, saved) || profileDirty
  const close = () => { if (onClose) onClose() }
  const cancel = () => { setDraft(saved); setModes({}); setConfirmBack(false); close() }
  const done = () => {
    saveSettings(ctx, draft)
    host.notify({ kind: 'info', message: 'Advanced GitHub settings saved.' })
    close()
  }
  const save = async () => {
    if (!profileDirty) return done()
    setSaving(true)
    try {
      await saveReviewModes(data.profile, changed)
      await Promise.all([queryClient.invalidateQueries({ queryKey: SETTINGS_KEY }), queryClient.invalidateQueries({ queryKey: KEY })])
      setModes({})
      done()
    } catch (err) {
      host.notify({ kind: 'error', message: `The review settings were not saved: ${err?.message || 'no answer'} Use Edit in Settings.` })
    } finally {
      setSaving(false)
    }
  }
  const pick = (key, label) => jsxs('div', { children: [
    jsx('p', { children: label }),
    jsx(SegmentedControl, { value: modes[key] ?? stored[key], options: REVIEW_MODES, onChange: id => setModes(m => ({ ...m, [key]: id })) })
  ] })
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
    stored && jsx('h3', { children: 'Reviews (this profile)' }),
    stored && jsx('p', { children: 'Post in background: a hidden review that posts to GitHub. Review locally: a chat you can read and ' +
      'talk to, told to write nothing to GitHub. A review posted on a repository you do not own always asks first.' }),
    stored && pick('own', 'Your own repositories'),
    stored && pick('outside', 'Repositories you do not own'),
    jsx('h3', { children: 'Account and polling (this profile)' }),
    jsx('p', { children: "The GitHub token and the settings below belong to this Hermes profile and are shown read-only here. Use Edit in Settings to update them in Hermes' plugin form." }),
    query.isError || (data && !data.ok)
      ? jsx('p', { children: data?.message || 'Settings unavailable: the backend did not answer for this profile.' })
      : !data ? jsx(GlyphSpinner, { ariaLabel: 'Loading settings' })
      : jsxs('div', { children: [
        jsx(ListRow, { title: 'GitHub token', description: 'GITHUB_TOKEN for this profile: a classic token with notifications and repo. ' +
          "It is set in Hermes' own form, as a secret.", action: jsx(Badge, { children: data.token_set ? 'Set' : 'Missing' }) }),
        ...data.fields.map(f => jsx(ListRow, { key: f.key, title: f.label, action: jsx('span', { className: 'agh-ok', children: show(f.value) }) }))
      ] }),
    jsx(Button, { size: 'sm', variant: 'outline', disabled: dirty,
      title: dirty ? 'Save or cancel your changes first' : "Set the token and the profile's settings in Hermes' own form",
      onClick: () => host.navigate(pluginSettingsHref(ID)), children: 'Edit in Settings' }),
    jsxs('div', { className: 'agh-save', children: [
      jsx(Button, { size: 'sm', disabled: !dirty || saving, onClick: save, children: 'Save' }),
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
      { id: 'open', area: PALETTE_AREA, data: { id: `${ID}.open`, label: 'Open Advanced Git',
        keywords: ['git', 'github', 'gitea', 'notifications', 'pull requests', 'pr', 'issues', 'ci'], run: () => host.navigate(PATH) } }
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
        data: { path: PATH, label: unread ? `Advanced Git ${unread}` : 'Advanced Git', codicon: 'github' } })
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
      for (const byPr of Object.values(res?.runs || {})) {
        for (const r of Object.values(byPr)) if (r.active && r.admission_id) void follow(ctx, r)
      }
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
          // Same background path as the buttons: one run per action, pull request and head.
          const opened = await ctx.rest('/auto-run', { method: 'POST', body: { key: item.key } })
          if (!opened?.ok && !opened?.retry) continue
          // A failed or cancelled earlier run (retry) started nothing: settle the send as failed, never as sent.
          const res = opened.retry ? { ok: false, why: 'The earlier run did not finish; nothing was started.' }
            : opened.started ? await launch(ctx, { run: opened.run, plan: item.plan }) : { ok: true, note: '' }
          await ctx.rest('/auto-ack', { method: 'POST', body: { key: item.key, ok: !!res.ok,
            detail: res.ok ? (opened.started ? 'Started in the background.' : 'Already running for this commit.') : (res.why || 'Could not start.') } })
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
