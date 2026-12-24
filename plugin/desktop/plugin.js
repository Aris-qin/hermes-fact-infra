import {
  ROUTES_AREA, SIDEBAR_NAV_AREA, host, useValue, gatewayActivationEpoch, useGatewayActivationEpoch,
} from '@hermes/plugin-sdk'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const path = '/fact-board'
const lanes = { planned: '待执行', active: '进行中', done: '已完成', cancelled: '删除' }
const laneTitle = (name, count) => lanes[name] + ' ' + count
const fold = lane => lane === 'done' || lane === 'cancelled'
const key = goal => JSON.stringify(goal)
const projectPath = id => '/board/projects/' + encodeURIComponent(id)

export function operationFor(source, target, status = source) {
  if (status === 'blocked') return undefined
  if (status === 'awaiting_confirmation') return target === 'done' ? 'complete' : undefined
  return ({
    planned: { active: 'start', done: 'complete', cancelled: 'cancel' },
    active: { planned: 'return', done: 'complete', cancelled: 'cancel' },
  })[source]?.[target]
}

export function displayDate(value) {
  if (!value) return '日期未知'
  // SQLite's naive historical timestamps were stored as UTC.
  const stamp = value.replace(' ', 'T')
  const date = new Date(/[Zz]$|[+-]\d\d:\d\d$/.test(stamp) ? stamp : stamp + 'Z')
  return Number.isNaN(date.valueOf()) ? '日期未知' : date.toLocaleDateString()
}

const errorText = {
  VERSION_CONFLICT: '任务版本已变化，已重新读取当前范围。',
  GROUP_CONFLICT: '任务已改归属，已重新读取原分组。',
  STALE_PROPOSAL: '完成提案缺失、过期或无法核实，请在 Fact 重新核对。',
  DEPENDENCY_BLOCKED: '请先核对并补记前置任务。',
  BROKEN_BINDING: 'Fact 登记断链，请核对项目绑定。',
  WORK_NOT_FOUND: '此项目没有登记该 Fact 工作。',
  PROJECT_NOT_FOUND: '当前账户无法打开该项目。',
  DB_UNAVAILABLE: '无法打开或升级 Fact 数据库。',
  STALE_CONTEXT: 'Hermes 连接已变化，请刷新页面。',
  NOT_FOUND: '该任务或 Goal 已不可用。',
  AUTH: '当前账户无权访问 Fact 看板。',
}
function replyError(error) {
  const message = error?.message || ''
  const http = message.match(/(?:^|\s)([45]\d\d):\s*(\{.*\})$/s)
  if (http) {
    try {
      const body = JSON.parse(http[2])
      if (body.error?.code) return body.error
    } catch {
      // The host may have returned an HTTP status with a plain-text body.
    }
  }
  const status = Number(error?.statusCode || http?.[1] || message.match(/(?:^|\s)([45]\d\d):/)?.[1])
  if (status === 401 || status === 403) return { code: 'AUTH' }
  if (status === 404) return { message: '找不到 Fact 看板入口或当前项目。' }
  if (status >= 400 && status < 500) return { message: 'Fact 看板请求被拒绝。' }
  return null
}

function describe(error) {
  const prefix = errorText[error?.code] || error?.message || '连接失败，请重试读取。'
  const blockers = error?.details?.blockers
  return blockers?.length ? prefix + ' ' + blockers.map(row => row.title || row.id).join('、') : prefix
}

export function createBoard(rest, serving = () => true) {
  const subscribers = new Set()
  const latest = new Map()
  const laneRevisions = new Map()
  let enabled = true
  let view = 0
  let state = {
    projects: [], works: [], projectId: '', workId: '', work: null, groups: [], branches: {},
    context: null, detail: null, drag: null, confirmation: null, pending: {}, notice: '', error: '',
    loading: true,
  }

  function publish(delta) {
    if (!enabled || !serving()) return
    state = { ...state, ...delta }
    for (const notify of subscribers) notify()
  }

  function scope() {
    const captured = view
    return () => enabled && serving() && captured === view
  }

  function resetView(delta) {
    view += 1
    latest.clear()
    laneRevisions.clear()
    publish({ groups: [], branches: {}, detail: null, drag: null, confirmation: null,
      pending: {}, work: null, notice: '', error: '', ...delta })
  }

  async function call(url, body) {
    const answer = await rest(url, body ? { method: 'POST', body, timeoutMs: 15000 } : undefined)
    if (answer?.ok === true) return { data: answer.data, revision: answer.revision }
    if (answer?.error?.code) throw Object.assign(new Error(answer.error.message), { fact: answer.error })
    throw new Error('Unexpected Fact response')
  }

  async function read(id, action, accept, reject = error => publish({ error: describe(error), loading: false })) {
    const current = scope()
    if (!current()) return
    const token = Symbol()
    latest.set(id, token)
    const valid = () => current() && latest.get(id) === token
    try {
      const result = await action()
      if (valid()) return accept(result)
    } catch (error) {
      if (valid()) reject(error.fact || replyError(error))
    }
  }

  function workRead(args) {
    return call(projectPath(state.projectId) + '/read', { ...args, work: state.workId, context: state.context })
  }

  function changeBranch(goal, value) {
    const branches = { ...state.branches }
    if (value) branches[key(goal)] = value
    else delete branches[key(goal)]
    publish({ branches })
  }

  function counts(goal, patch) {
    publish({ groups: state.groups.map(group => group.goal_id === goal
      ? { ...group, counts: { ...group.counts, ...patch } } : group) })
  }

  function refreshSummary() {
    return read('work', () => workRead({ action: 'work' }), ({ data }) => {
      const groups = data.groups.map(group => {
        const branch = state.branches[key(group.goal_id)]
        if (!branch?.lanes) return group
        return { ...group, counts: { ...group.counts,
          ...Object.fromEntries(Object.entries(branch.lanes).map(([name, lane]) => [name, lane.count])) } }
      })
      publish({ work: data.work, groups, loading: false, error: '' })
    })
  }

  async function selectWork(id, directGoal) {
    if (!scope()()) return
    resetView({ workId: id, loading: Boolean(id) })
    if (!id) return
    const jobs = [refreshSummary()]
    if (directGoal !== undefined) jobs.push(toggleGoal(directGoal))
    await Promise.all(jobs)
  }

  function selectProject(id, directWork, directGoal) {
    if (!scope()()) return
    resetView({ projectId: id, workId: '', works: [], loading: Boolean(id) })
    if (!id) return
    if (directWork) {
      const jobs = selectWork(directWork, directGoal)
      const list = read('works', () => call(projectPath(id) + '/works'), ({ data }) => {
        publish({ works: data.works })
      })
      return Promise.all([jobs, list])
    }
    return read('works', () => call(projectPath(id) + '/works'), ({ data }) => {
      publish({ works: data.works, loading: false })
      if (data.works.length === 1 && data.works[0].availability !== 'broken_binding') {
        return selectWork(data.works[0].work_id)
      }
    })
  }

  async function start(link) {
    enabled = true
    await read('projects', () => call('/board/projects'), ({ data }) => {
      publish({ projects: data.projects, context: data.context, loading: false })
    })
    if (link?.project && state.context) {
      await selectProject(link.project, link.work, link.goal)
    }
  }

  function toggleGoal(goal) {
    if (!scope()() || !state.workId) return
    if (state.branches[key(goal)]) {
      latest.delete('goal:' + key(goal))
      for (const lane of Object.keys(lanes)) latest.delete('lane:' + key(goal) + lane)
      changeBranch(goal, null)
      return
    }
    changeBranch(goal, { loading: true })
    return read('goal:' + key(goal), () => workRead({ action: 'goal', goal_id: goal }), ({ data, revision }) => {
      changeBranch(goal, { title: data.title, lanes: data.lanes, expanded: {} })
      counts(goal, Object.fromEntries(Object.entries(data.lanes).map(([name, lane]) => [name, lane.count])))
      for (const lane of Object.keys(lanes)) laneRevisions.set(key(goal) + lane, revision || 0)
    }, error => changeBranch(goal, { error: describe(error) }))
  }

  function updateLane(goal, lane, update) {
    const branch = state.branches[key(goal)]
    const current = branch?.lanes?.[lane]
    if (current) changeBranch(goal, { ...branch, lanes: { ...branch.lanes, [lane]: { ...current, ...update } } })
  }

  function loadLane(goal, lane, { append = false, preview, reveal = false } = {}) {
    const branch = state.branches[key(goal)]
    const old = branch?.lanes?.[lane]
    if (!old || (append && (old.loading || !old.cursor))) return
    updateLane(goal, lane, { loading: true, error: '' })
    const args = { action: 'goal', goal_id: goal, lane }
    if (append) args.cursor = old.cursor
    if (preview !== undefined) args.preview = preview
    return read('lane:' + key(goal) + lane, () => workRead(args), ({ data, revision }) => {
      const current = state.branches[key(goal)]
      if (!current?.lanes) return
      const page = data.lanes[lane]
      const cards = append && !page.reset ? [...old.cards, ...page.cards] : page.cards
      const expanded = reveal || append ? { ...current.expanded, [lane]: true } : current.expanded
      changeBranch(goal, { ...current, expanded, lanes: { ...current.lanes, [lane]: { ...page, cards } } })
      counts(goal, { [lane]: page.count })
      laneRevisions.set(key(goal) + lane, revision || 0)
      if (page.reset) publish({ notice: '列表已更新。' })
    }, error => updateLane(goal, lane, { loading: false, error: describe(error) }))
  }

  function openTask(card, goal, lane) {
    if (!scope()()) return
    for (const section of ['history', 'records', 'files']) latest.delete('detail:' + section)
    publish({ detail: { card, goal, lane, loading: true, sections: {} } })
    return read('detail', () => workRead({ action: 'task', task_id: card.id }), ({ data }) => {
      const currentLane = { blocked: 'planned', awaiting_confirmation: 'active' }[data.status] || data.status
      publish({ detail: { ...state.detail, task: data, goal: data.parent_id, lane: currentLane,
        card: { ...card, ...data }, loading: false } })
    }, error => publish({ detail: { ...state.detail, error: describe(error), loading: false } }))
  }

  function closeTask() {
    latest.delete('detail')
    for (const section of ['history', 'records', 'files']) latest.delete('detail:' + section)
    publish({ detail: null })
  }

  function evidence(section) {
    const detail = state.detail
    if (!detail?.task) return
    const current = detail.sections[section]
    if (current?.loading || (current && !current.cursor && !current.error)) return
    const put = value => {
      if (state.detail?.card.id === detail.card.id) publish({
        detail: { ...state.detail, sections: { ...state.detail.sections, [section]: value } },
      })
    }
    put({ ...current, loading: true })
    return read('detail:' + section, () => workRead({ action: 'evidence', section,
      task_id: detail.card.id, ...(current?.cursor ? { cursor: current.cursor } : {}) }),
    ({ data }) => put({ ...data, items: [...(current?.items || []), ...data.items] }),
    error => put({ error: describe(error) }))
  }

  function pending(taskId, value) {
    const next = { ...state.pending }
    if (value) next[taskId] = value
    else delete next[taskId]
    publish({ pending: next })
  }

  function refreshAffected(goal, affected, revision, source, cardId) {
    const branches = state.branches[key(goal)]
    const jobs = []
    for (const [lane, total] of Object.entries(affected)) {
      if ((laneRevisions.get(key(goal) + lane) || 0) > (revision || 0)) continue
      laneRevisions.set(key(goal) + lane, revision || 0)
      counts(goal, { [lane]: total })
      const old = branches?.lanes?.[lane]
      if (!old) continue
      const cards = source === lane ? old.cards.filter(item => item.id !== cardId) : old.cards
      updateLane(goal, lane, { count: total, cards, remaining: Math.max(0, total - cards.length) })
      if (!fold(lane) || branches.expanded[lane]) {
        jobs.push(loadLane(goal, lane, { preview: !branches.expanded[lane] }))
      }
    }
    return Promise.all(jobs)
  }

  async function submit(attempt) {
    const current = scope()
    if (!current()) return
    const { payload, card, goal, lane } = attempt
    pending(card.id, { ...attempt, retryable: false })
    publish({ error: '', notice: '' })
    let result
    try {
      result = await call(projectPath(state.projectId) + '/move', payload)
    } catch (error) {
      if (!current()) return
      const reason = error.fact || replyError(error)
      const retryable = !reason || reason.retryable
      pending(card.id, retryable ? { ...attempt, retryable: true } : null)
      publish({ error: retryable ? '结果待核对。可用同一请求重试。' : describe(reason) })
      if (reason?.code === 'VERSION_CONFLICT' || reason?.code === 'GROUP_CONFLICT') {
        if (state.detail?.card.id === card.id) await openTask(card, goal, lane)
        await loadLane(goal, lane, { preview: !state.branches[key(goal)]?.expanded?.[lane] })
      }
      return
    }
    if (!current()) return
    const { data, revision } = result
    pending(card.id, null)
    publish({ notice: '已移到' + lanes[data.status] + '。' })
    if (state.detail?.card.id === card.id) {
      publish({ detail: { ...state.detail, task: { ...state.detail.task, ...data },
        card: { ...card, ...data }, lane: data.status, sections: {} } })
    }
    await refreshAffected(goal, data.counts, revision, lane, card.id)
  }

  function requestMove(card, goal, lane, target) {
    const operation = operationFor(lane, target, card.status)
    if (!scope()() || !operation || state.pending[card.id]) return
    if (operation === 'cancel') {
      publish({ confirmation: { card, goal, lane } })
      return
    }
    return issue(card, goal, lane, operation)
  }

  function issue(card, goal, lane, operation, extras = {}) {
    if (!scope()() || state.pending[card.id]) return
    return submit({ card, goal, lane, payload: {
      work: state.workId, context: state.context, goal_id: goal, task_id: card.id,
      expected_version: card.version, request_id: globalThis.crypto.randomUUID(), operation, ...extras,
    } })
  }

  return {
    start, selectProject, selectWork, toggleGoal, openTask, closeTask, evidence, requestMove,
    snapshot: () => state,
    subscribe(notify) { subscribers.add(notify); return () => subscribers.delete(notify) },
    stop() { enabled = false; view += 1; latest.clear() },
    more: (goal, lane) => loadLane(goal, lane, { append: true }),
    reloadLane: (goal, lane) => loadLane(goal, lane, { preview: !state.branches[key(goal)]?.expanded?.[lane] }),
    toggleLane(goal, lane) {
      const branch = state.branches[key(goal)]
      if (!branch?.lanes) return
      if (branch.expanded[lane]) {
        latest.delete('lane:' + key(goal) + lane)
        changeBranch(goal, { ...branch, expanded: { ...branch.expanded, [lane]: false },
          lanes: { ...branch.lanes, [lane]: { ...branch.lanes[lane], loading: false } } })
      } else return loadLane(goal, lane, { reveal: true })
    },
    async refresh() {
      const goals = Object.keys(state.branches).map(JSON.parse)
      await Promise.all([refreshSummary(), ...goals.flatMap(goal => Object.keys(lanes)
        .map(lane => loadLane(goal, lane, { preview: !state.branches[key(goal)]?.expanded?.[lane] })))])
    },
    setDrag(card, goal, lane) {
      publish({ drag: card && !state.pending[card.id] ? { card, goal, lane } : null })
    },
    drop(goal, lane) {
      const drag = state.drag
      publish({ drag: null })
      if (drag?.goal === goal) return requestMove(drag.card, goal, drag.lane, lane)
    },
    dismissCancellation() { publish({ confirmation: null }) },
    confirmCancellation(reason) {
      const confirmation = state.confirmation
      publish({ confirmation: null })
      if (confirmation) return issue(confirmation.card, confirmation.goal, confirmation.lane, 'cancel',
        { confirmed: true, reason })
    },
    revive(detail) {
      if (detail.task?.status === 'done' || detail.task?.status === 'cancelled') {
        return issue(detail.card, detail.goal, detail.lane, detail.task.status === 'done' ? 'reopen' : 'restore')
      }
    },
    retry(taskId) {
      const attempt = state.pending[taskId]
      if (attempt?.retryable) return submit(attempt)
    },
  }
}

export function Card({ card, group, lane, controller, busy, dragging }) {
  const destinations = Object.keys(lanes).filter(target => operationFor(lane, target, card.status))
  const draggable = destinations.length > 0 && !busy
  return jsxs('li', {
    className: 'fi-card',
    'data-dragging': dragging || undefined,
    draggable,
    onDragStart: draggable ? event => {
      event.dataTransfer.setData('text/plain', card.id)
      event.dataTransfer.effectAllowed = 'move'
      controller.setDrag(card, group, lane)
    } : undefined,
    onDragEnd: () => controller.setDrag(null),
    children: [
      jsx('button', { className: 'fi-title', onClick: () => controller.openTask(card, group, lane), children: card.title }),
      jsx('time', { dateTime: card.updated_at, children: displayDate(card.updated_at) }),
      draggable && jsxs('details', { className: 'fi-move', children: [
        jsx('summary', { 'aria-label': '移动 ' + card.title, children: '⋯' }),
        jsx('div', { children: destinations.map(target => jsx('button', {
          onClick: event => {
            event.currentTarget.closest('details').open = false
            controller.requestMove(card, group, lane, target)
          },
          children: '移到' + lanes[target],
        }, target)) }),
      ] }),
    ],
  })
}

function Lane({ group, name, branch, state, controller }) {
  const lane = branch.lanes[name]
  const closed = fold(name) && !branch.expanded[name]
  const canDrop = state.drag?.goal === group && operationFor(state.drag.lane, name, state.drag.card.status)
  const [over, setOver] = useState(false)
  return jsxs('section', {
    className: 'fi-lane', 'aria-label': lanes[name], 'data-drop': canDrop ? (over ? 'over' : 'allowed') : undefined,
    onDragOver: event => {
      if (!canDrop) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
      setOver(true)
    },
    onDragLeave: event => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOver(false)
    },
    onDrop: canDrop ? event => {
      event.preventDefault()
      setOver(false)
      controller.drop(group, name)
    } : undefined,
    children: [
      fold(name)
        ? jsx('button', { className: 'fi-lane-title', 'aria-expanded': !closed,
          onClick: () => controller.toggleLane(group, name), children: (closed ? '▸ ' : '▾ ') + laneTitle(name, lane.count) })
        : jsx('h4', { className: 'fi-lane-title', children: laneTitle(name, lane.count) }),
      !closed && jsx('ul', { className: 'fi-cards', children: lane.cards.map(card => jsx(Card, {
        card, group, lane: name, controller, busy: Boolean(state.pending[card.id]),
        dragging: state.drag?.card.id === card.id,
      }, card.id)) }),
      lane.loading && jsx('small', { role: 'status', children: '读取中…' }),
      lane.error && jsxs('div', { role: 'alert', children: [
        lane.error, jsx('button', { onClick: () => closed ? controller.toggleLane(group, name) : controller.reloadLane(group, name),
          children: '重试读取' }),
      ] }),
      !closed && lane.cursor && lane.remaining > 0 && jsx('button', { disabled: lane.loading,
        onClick: () => controller.more(group, name), children: '还有 ' + lane.remaining + ' 项' }),
    ],
  })
}

function Section({ section, label, detail, controller }) {
  const data = detail.sections[section]
  const render = {
    history: item => {
      let reason
      try { reason = JSON.parse(item.after_json)?.reason } catch { /* historical free-form detail */ }
      const operation = {
        board_start: '开始', board_return: '退回待执行', board_complete: '完成', board_cancel: '取消',
        board_reopen: '重开', board_restore: '恢复到待执行', finish_prepare: '提出完成',
        finish_confirm: '确认完成', finish_continue: '继续工作', record_block: '登记受阻',
        plan_apply: '应用计划', record_update: '更新记录', record_append: '追加记录',
      }[item.operation] || item.operation
      return [item.occurred_at, operation, reason].filter(Boolean).join(' · ')
    },
    records: item => item.title,
    files: item => item.locator + (item.purpose ? ' · ' + item.purpose : ''),
  }[section]
  return jsxs('section', { className: 'fi-evidence', children: [
    jsx('h4', { children: label }),
    data?.error && jsx('p', { role: 'alert', children: data.error }),
    data?.items?.length ? jsx('ul', { children: data.items.map(item =>
      jsx('li', { children: render(item) }, item.id ?? item.seq)) }) : null,
    data?.items && !data.items.length && jsx('p', { children: '暂无' + label }),
    (!data || data.error || data.cursor || data.loading) && jsx('button', {
      disabled: data?.loading,
      onClick: () => controller.evidence(section),
      children: data?.loading ? '读取中…' : data?.cursor ? '继续读取' : data?.error ? '重试' : '读取' + label,
    }),
  ] })
}

function Detail({ detail, controller, pending }) {
  const task = detail.task
  const open = task?.status === 'done' || task?.status === 'cancelled'
  return jsxs('aside', { className: 'fi-detail', 'aria-label': '任务详情', children: [
    jsxs('header', { children: [
      jsx('h3', { children: task?.title || detail.card.title }),
      jsx('button', { onClick: controller.closeTask, 'aria-label': '关闭任务详情', children: '关闭' }),
    ] }),
    detail.loading && jsx('p', { role: 'status', children: '读取中…' }),
    detail.error && jsx('p', { role: 'alert', children: detail.error }),
    task && jsxs('div', { children: [
      jsx('p', { className: 'fi-description', children: task.description || '暂无正文' }),
      task.block_reason && jsx('p', { children: '受阻原因 · ' + task.block_reason }),
      task.updated_at && jsx('p', { children: '更新于 ' + displayDate(task.updated_at) }),
      open && jsx('button', { disabled: pending, onClick: () => controller.revive(detail),
        children: task.status === 'done' ? '重新打开' : '恢复到待执行' }),
      ...Object.entries({ history: '历史', records: '记录引用', files: '附件引用' }).map(([section, label]) =>
        jsx(Section, { section, label, detail, controller }, section)),
    ] }),
  ] })
}

function Cancellation({ confirmation, controller }) {
  const dialog = useRef(null)
  const [reason, setReason] = useState('')
  useEffect(() => { dialog.current?.showModal() }, [])
  return jsx('dialog', { ref: dialog, className: 'fi-dialog', 'aria-labelledby': 'fi-cancel-title',
    onCancel: controller.dismissCancellation, onClose: controller.dismissCancellation,
    children: jsxs('form', { onSubmit: event => {
      event.preventDefault()
      controller.confirmCancellation(reason)
    }, children: [
      jsx('h3', { id: 'fi-cancel-title', children: '取消任务' }),
      jsx('p', { children: confirmation.card.title }),
      jsxs('label', { children: ['取消原因（选填）', jsx('textarea', {
        value: reason, maxLength: 2000, onChange: event => setReason(event.target.value),
      })] }),
      jsxs('div', { className: 'fi-actions', children: [
        jsx('button', { type: 'button', onClick: controller.dismissCancellation, children: '返回' }),
        jsx('button', { type: 'submit', children: '确认取消' }),
      ] }),
    ] }),
  })
}

const style = `
.fi-board {height:100%; min-height:0; min-width:0; display:flex; flex-direction:column; gap:12px; padding:16px;
  color:var(--ui-text,inherit); background:var(--ui-bg,var(--background)); font-size:13px}
.fi-board * {box-sizing:border-box}
.fi-board h2,.fi-board h3,.fi-board h4,.fi-board p {margin:0; overflow-wrap:anywhere}
.fi-board button,.fi-board select,.fi-board textarea,.fi-dialog button,.fi-dialog textarea {font:inherit; color:inherit}
.fi-board button,.fi-board select,.fi-dialog button {border:1px solid var(--ui-stroke-secondary);
  border-radius:5px; padding:4px 8px; background:var(--ui-surface-secondary,transparent); cursor:pointer}
.fi-board button:hover,.fi-board a:hover,.fi-dialog button:hover {background:var(--ui-surface-hover,var(--ui-surface-secondary))}
.fi-board :focus-visible,.fi-dialog :focus-visible {outline:2px solid var(--ui-accent); outline-offset:1px}
.fi-board button:disabled {opacity:.6; cursor:default}
.fi-toolbar,.fi-actions {display:flex; flex-wrap:wrap; gap:8px; align-items:center}
.fi-toolbar h2 {margin-right:8px}
.fi-content {flex:1; min-height:0; display:grid; grid-template-columns:minmax(125px,17%) minmax(0,1fr)}
.fi-index {overflow:auto; padding-right:12px; border-right:1px solid var(--ui-stroke-secondary)}
.fi-index a {display:block; padding:5px; border-radius:4px; text-decoration:none; color:inherit; overflow-wrap:anywhere}
.fi-tree {min-width:0; overflow:auto; padding:0 8px 12px 16px}
.fi-branch {margin:0 0 14px; padding-left:12px; border-left:2px solid var(--ui-stroke-secondary)}
.fi-branch h3 {margin-bottom:6px}
.fi-lane-counts {display:flex; flex-wrap:wrap; gap:4px 12px; margin:0; padding:0; list-style:none}
.fi-lanes {display:grid; grid-template-columns:repeat(4,minmax(145px,1fr)); gap:8px; overflow-x:auto; padding-bottom:8px}
.fi-lane {min-height:62px; min-width:0; padding:7px; border-radius:6px; border:1px solid var(--ui-stroke-secondary)}
.fi-lane[data-drop] {border-color:var(--ui-accent)}
.fi-lane[data-drop=over] {background:color-mix(in srgb,var(--ui-accent) 16%,transparent)}
.fi-board .fi-lane-title {width:100%; text-align:left; font-weight:600; margin-bottom:6px; padding:4px; border:0}
.fi-cards {margin:0 0 4px; padding:0; list-style:none}
.fi-cards:empty {display:none}
.fi-card {position:relative; margin-bottom:5px; padding:6px 24px 6px 6px; border:1px solid var(--ui-stroke-secondary);
  border-radius:5px; background:var(--ui-surface-secondary,transparent)}
.fi-card[draggable=true] {cursor:grab}
.fi-card[data-dragging] {opacity:.5}
.fi-board .fi-title {display:block; padding:0; border:0; text-align:left; overflow-wrap:anywhere; background:transparent}
.fi-card time {display:block; margin-top:4px; color:var(--ui-text-tertiary); font-size:11px}
.fi-move {position:absolute; right:5px; top:3px; z-index:1}
.fi-move[open] {z-index:2}
.fi-move summary {width:17px; text-align:center; list-style:none; cursor:pointer}
.fi-move div {display:flex; flex-direction:column; align-items:stretch; position:absolute; right:0; min-width:max-content;
  border:1px solid var(--ui-stroke-secondary); border-radius:5px; background:var(--ui-bg,var(--background))}
.fi-detail {position:absolute; right:0; top:0; bottom:0; width:min(350px,96%); overflow:auto; z-index:3; padding:14px;
  background:var(--ui-bg,var(--background)); box-shadow:0 0 18px #0003; border-left:1px solid var(--ui-stroke-secondary)}
.fi-detail header {display:flex; align-items:start; justify-content:space-between; gap:10px; margin-bottom:12px}
.fi-detail p,.fi-evidence {margin:10px 0}
.fi-description {white-space:pre-wrap}
.fi-dialog {color:var(--ui-text,var(--foreground)); background:var(--ui-bg,var(--background)); border-radius:8px;
  border:1px solid var(--ui-stroke-secondary); padding:18px; width:min(370px,calc(100% - 24px))}
.fi-dialog::backdrop {background:#0007}
.fi-dialog form,.fi-dialog label {display:grid; gap:8px}
.fi-dialog h3,.fi-dialog p {margin:0}
.fi-dialog textarea {min-height:70px; resize:vertical; background:transparent; border:1px solid var(--ui-stroke-secondary)}
.fi-dialog .fi-actions {justify-content:flex-end; margin-top:8px}
@media(max-width:600px) {
  .fi-content {grid-template-columns:minmax(0,1fr); grid-template-rows:auto minmax(0,1fr)}
  .fi-index {display:flex; flex-wrap:wrap; max-height:82px; border-right:0; padding:0 0 8px}
  .fi-tree {padding-left:0}
}
`

function deepLink(hash) {
  const query = new URLSearchParams(hash.split('?')[1] || '')
  return { project: query.get('project'), work: query.get('work'),
    goal: query.has('goal') ? (query.get('goal') || null) : undefined }
}

function groupHref(state, group) {
  return '#' + path + '?' + new URLSearchParams({ project: state.projectId, work: state.workId, goal: group ?? '' })
}

function BoardView({ controller, link }) {
  const state = useSyncExternalStore(controller.subscribe, controller.snapshot)
  const branches = useRef(new Map())
  useEffect(() => {
    controller.start(link)
    return () => controller.stop()
  }, [controller, link])
  const groups = state.groups.length ? state.groups : Object.entries(state.branches).map(([group, detail]) =>
    ({ goal_id: JSON.parse(group), title: detail.title || 'Goal', counts: {} }))
  const hasTasks = groups.some(group => Object.values(group.counts).some(Boolean))
  return jsxs('main', { className: 'fi-board', style: { position: 'relative' }, children: [
    jsx('style', { children: style }),
    jsxs('header', { className: 'fi-toolbar', children: [
      jsx('h2', { children: 'Fact 项目看板' }),
      jsxs('select', { 'aria-label': '项目', value: state.projectId,
        onChange: event => controller.selectProject(event.target.value), children: [
          jsx('option', { value: '', children: '选择项目' }),
          ...state.projects.map(project => jsx('option', { value: project.id, children: project.name }, project.id)),
        ] }),
      state.works.length > 0 && jsxs('select', { 'aria-label': 'Fact 工作', value: state.workId,
        onChange: event => controller.selectWork(event.target.value), children: [
          jsx('option', { value: '', children: '选择 Fact 工作' }),
          ...state.works.map(work => jsx('option', { value: work.work_id,
            children: work.name + (work.availability === 'broken_binding' ? ' · 登记断链' : ''),
          }, work.work_id)),
        ] }),
      state.work && jsx('button', { onClick: controller.refresh, children: '刷新' }),
    ] }),
    state.loading && jsx('p', { role: 'status', children: '读取中…' }),
    state.error && jsx('p', { role: 'alert', children: state.error }),
    state.notice && jsx('p', { role: 'status', children: state.notice }),
    ...Object.values(state.pending).filter(item => item.retryable).map(item => jsx('button', {
      onClick: () => controller.retry(item.card.id), children: '核对并重试 · ' + item.card.title,
    }, item.card.id)),
    !state.loading && !state.error && !state.projects.length && jsx('p', { children: '当前账户没有可见项目。' }),
    !state.loading && !state.error && state.projectId && !state.works.length && !state.work &&
      jsx('p', { children: '此项目没有登记 Fact 工作。' }),
    state.work && !hasTasks && jsx('p', { children: '这个 Fact 工作目前没有可显示的任务。' }),
    Boolean(groups.length) && jsxs('div', { className: 'fi-content', children: [
      jsx('nav', { className: 'fi-index', 'aria-label': 'Goal 目录', children: groups.map(group =>
        jsx('a', { href: groupHref(state, group.goal_id), onClick: event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
          event.preventDefault()
          if (!state.branches[key(group.goal_id)]) controller.toggleGoal(group.goal_id)
          branches.current.get(group.goal_id)?.scrollIntoView({ block: 'nearest' })
        }, children: group.title }, key(group.goal_id))) }),
      jsx('div', { className: 'fi-tree', children: groups.map(group => {
        const branch = state.branches[key(group.goal_id)]
        const total = Object.values(group.counts).reduce((sum, count) => sum + count, 0)
        return jsxs('section', { className: 'fi-branch', ref: node => {
          if (node) branches.current.set(group.goal_id, node)
          else branches.current.delete(group.goal_id)
        }, children: [
          jsx('h3', { children: jsx('button', { 'aria-expanded': Boolean(branch),
            onClick: () => controller.toggleGoal(group.goal_id), children: group.title + ' · ' + total + ' 项' }) }),
          !branch?.lanes && Object.keys(group.counts).length > 0 && jsx('ul', { className: 'fi-lane-counts',
            children: Object.keys(lanes).map(name => jsx('li', { children: laneTitle(name, group.counts[name]) }, name)) }),
          branch?.loading && jsx('p', { role: 'status', children: '读取中…' }),
          branch?.error && jsx('p', { role: 'alert', children: branch.error }),
          branch?.lanes && jsx('div', { className: 'fi-lanes', children: Object.keys(lanes).map(name =>
            jsx(Lane, { group: group.goal_id, name, branch, state, controller }, name)) }),
        ] }, key(group.goal_id))
      }) }),
    ] }),
    state.detail && jsx(Detail, { detail: state.detail, controller,
      pending: Boolean(state.pending[state.detail.card.id]) }),
    state.confirmation && jsx(Cancellation, { confirmation: state.confirmation, controller }),
  ] })
}

function ownerKey() {
  const owner = host.state.focusedSessionOwner.get()
  return JSON.stringify([owner?.connectionId ?? host.state.connectionId.get(),
    owner?.profile ?? host.state.profile.get()])
}

function Page({ ctx }) {
  useValue(host.state.focusedSessionOwner)
  useValue(host.state.connectionId)
  useValue(host.state.profile)
  const owner = ownerKey()
  const epoch = useGatewayActivationEpoch()
  const [hash, setHash] = useState(() => window.location.hash)
  useEffect(() => {
    const change = () => setHash(window.location.hash)
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  const link = useMemo(() => deepLink(hash), [hash])
  const controller = useMemo(() => createBoard((url, options) => ctx.rest(url, options),
    () => gatewayActivationEpoch() === epoch && ownerKey() === owner), [ctx, epoch, owner, hash])
  return jsx(BoardView, { controller, link }, JSON.stringify([epoch, owner, hash]))
}

export default {
  id: 'fact-infra',
  name: 'Fact 项目看板',
  register(ctx) {
    ctx.registerMany([
      { id: 'fact-board', area: ROUTES_AREA, data: { path }, render: () => jsx(Page, { ctx }) },
      { id: 'fact-board-nav', area: SIDEBAR_NAV_AREA, data: { path, label: 'Fact 项目看板', codicon: 'project' } },
    ])
  },
}
