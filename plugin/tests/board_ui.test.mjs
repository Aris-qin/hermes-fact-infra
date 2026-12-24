import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

const sources = {
  '@hermes/plugin-sdk': `export const ROUTES_AREA = 'routes', SIDEBAR_NAV_AREA = 'sidebar';
    export const host = { state: { focusedSessionOwner: { get: () => null },
      connectionId: { get: () => 'connection' }, profile: { get: () => 'test' } } };
    export const gatewayActivationEpoch = () => 0;
    export const useGatewayActivationEpoch = () => 0, useValue = x => x;`,
  'react': `export const useEffect = () => {}, useMemo = f => f(), useRef = x => ({ current:x }),
    useState = x => [typeof x === 'function' ? x() : x, () => {}],
    useSyncExternalStore = (_, get) => get();`,
  'react/jsx-runtime': `export const jsx = (type, props, key) => ({ type, props, key });
    export const jsxs = jsx;`,
}
registerHooks({
  resolve(specifier, context, next) {
    if (Object.hasOwn(sources, specifier)) {
      return { url: 'data:text/javascript,' + encodeURIComponent(sources[specifier]), shortCircuit: true }
    }
    return next(specifier, context)
  },
})
const { default: plugin, createBoard, Card, displayDate, operationFor } = await import('../desktop/plugin.js')

const emptyLane = { cards: [], count: 0, remaining: 0, cursor: null, reset: false }
const card = { id: 't1', title: 'Fixture task', version: 1, updated_at: '2026-01-01T03:00:00Z' }
const planned = { ...emptyLane, cards: [card], count: 13, remaining: 12, cursor: 'page-2' }

function fakeRest() {
  const calls = []
  const answers = []
  return {
    calls,
    answers,
    async rest(path, options) {
      calls.push({ path, body: options?.body })
      const answer = await answers.shift()
      if (answer instanceof Error) throw answer
      assert.ok(answer, 'unexpected REST call: ' + path)
      return { ok: true, data: answer }
    },
  }
}
function defer() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}
const summary = id => ({ work: { id, name: id },
  groups: [{ goal_id: 'g1', title: 'Goal 1', counts: { planned: 13, active: 0, done: 0, cancelled: 0 } }] })
const goal = { title: 'Goal 1', goal_id: 'g1', lanes: { planned, active: emptyLane,
  done: emptyLane, cancelled: emptyLane } }

async function open(controller, api) {
  api.answers.push({ context: 'ctx', projects: [{ id: 'p', name: 'Project' }] })
  await controller.start()
  api.answers.push({ context: 'ctx', works: [{ work_id: 'w' }, { work_id: 'alt' }] })
  await controller.selectProject('p')
  api.answers.push(summary('w'))
  await controller.selectWork('w')
}

test('one plugin registers a route and a sidebar entry; cards use only title and local date', () => {
  let entries
  plugin.register({ registerMany(value) { entries = value } })
  assert.equal(plugin.id, 'fact-infra')
  assert.deepEqual(entries.map(entry => entry.data.path), ['/fact-board', '/fact-board'])
  const tree = Card({ card, group: 'g1', lane: 'planned', controller: {
    openTask(item) { assert.equal(item.id, 't1') }, setDrag() {}
  } })
  tree.props.children[0].props.onClick()
  assert.equal(tree.props.children[0].props.children, 'Fixture task')
  assert.equal(tree.props.children[1].props.children, displayDate(card.updated_at))
  assert.equal(displayDate('invalid'), '日期未知')
})

test('project summary loads no cards; expansion and invalid cursor only replace one lane', async () => {
  const api = fakeRest()
  const board = createBoard(api.rest)
  await open(board, api)
  assert.deepEqual(api.calls.filter(call => call.body).map(call => call.body.action), ['work'])
  api.answers.push(goal)
  await board.toggleGoal('g1')
  api.answers.push({ ...goal, lanes: { planned: { ...planned, cards: [{ ...card, id: 't2' }], reset: true } } })
  await board.more('g1', 'planned')
  assert.deepEqual(api.calls.at(-1).body, { action: 'goal', work: 'w', context: 'ctx',
    goal_id: 'g1', lane: 'planned', cursor: 'page-2' })
  assert.deepEqual(board.snapshot().branches['"g1"'].lanes.planned.cards.map(row => row.id), ['t2'])
  assert.equal(board.snapshot().branches['"g1"'].lanes.active, emptyLane)
})

function* renderedElements(node) {
  if (Array.isArray(node)) {
    for (const child of node) yield* renderedElements(child)
  } else if (typeof node?.type === 'function') {
    yield* renderedElements(node.type(node.props))
  } else if (typeof node?.type === 'string' && node.type !== 'style' && !node.props.hidden) {
    yield node
    yield* renderedElements(node.props.children)
  } else if (typeof node === 'string' || typeof node === 'number') {
    yield String(node)
  }
}

test('the project route renders all four counts for every collapsed group before loading cards', async t => {
  const api = fakeRest()
  const groups = [
    { goal_id: 'g1', title: 'Goal 1', counts: { planned: 13, active: 0, done: 2, cancelled: 0 } },
    { goal_id: 'g2', title: 'Goal 2', counts: { planned: 0, active: 0, done: 0, cancelled: 0 } },
    { goal_id: null, title: '未归属', counts: { planned: 1, active: 3, done: 0, cancelled: 4 } },
  ]
  api.answers.push({ context: 'ctx', projects: [{ id: 'p', name: 'Project' }] },
    { works: [{ work_id: 'w', name: 'Work' }] }, { ...summary('w'), groups })
  let route
  plugin.register({ rest: api.rest, registerMany(entries) { route = entries.find(entry => entry.area === 'routes') } })
  globalThis.window = { location: { hash: '#/fact-board?project=p' } }
  t.after(() => { delete globalThis.window })
  const page = route.render()
  const view = page.type(page.props)
  await view.props.controller.start(view.props.link)

  const byClass = (nodes, name) => [...nodes].filter(node => node.props?.className === name)
  const all = () => [...renderedElements(view)]
  const groupSections = () => byClass(all(), 'fi-branch')
  const visibleText = node => [...renderedElements(node)].filter(value => typeof value === 'string')
  const counts = node => visibleText(node).filter(value => /^(?:[▸▾] )?(待执行|进行中|已完成|删除) \d+$/.test(value))
    .map(value => value.replace(/^[▸▾] /, ''))
  const directory = () => visibleText(byClass(all(), 'fi-index')[0])
  const expectedCounts = [
    ['待执行 13', '进行中 0', '已完成 2', '删除 0'],
    ['待执行 0', '进行中 0', '已完成 0', '删除 0'],
    ['待执行 1', '进行中 3', '已完成 0', '删除 4'],
  ]

  assert.deepEqual(api.calls, [
    { path: '/board/projects', body: undefined },
    { path: '/board/projects/p/works', body: undefined },
    { path: '/board/projects/p/read', body: { action: 'work', work: 'w', context: 'ctx' } },
  ])
  assert.deepEqual(directory(), ['Goal 1', 'Goal 2', '未归属'])
  assert.deepEqual(groupSections().map(counts), expectedCounts)
  assert.equal(byClass(all(), 'fi-card').length, 0)

  api.answers.push({ ...goal, lanes: { ...goal.lanes, done: { ...emptyLane, count: 2, remaining: 2 } } })
  const toggle = [...renderedElements(groupSections()[0])].find(node => node.props?.['aria-expanded'] === false)
  await toggle.props.onClick()
  assert.deepEqual(api.calls.at(-1).body, { action: 'goal', work: 'w', context: 'ctx', goal_id: 'g1' })
  assert.equal(api.calls.length, 4)
  assert.deepEqual(directory(), ['Goal 1', 'Goal 2', '未归属'])
  assert.deepEqual(groupSections().map(counts), expectedCounts)
  assert.equal(byClass(all(), 'fi-lane-title').length, 4)
  assert.equal(byClass(all(), 'fi-card').length, 1)
})

test('direct Goal loads in parallel with Work; stale work or profile responses cannot publish', async () => {
  const api = fakeRest()
  const first = defer()
  let current = true
  const board = createBoard(api.rest, () => current)
  api.answers.push({ context: 'ctx', projects: [{ id: 'p', name: 'P' }] },
    first.promise, goal, { context: 'ctx', works: [{ work_id: 'w' }] })
  const loading = board.start({ project: 'p', work: 'w', goal: 'g1' })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(api.calls.findLast(call => call.body).body.action, 'goal')
  api.answers.push(summary('alt'))
  await board.selectWork('alt')
  first.resolve(summary('w'))
  await loading
  assert.equal(board.snapshot().work.id, 'alt')
  const late = defer()
  api.answers.push(late.promise)
  const request = board.toggleGoal('g1')
  current = false
  late.resolve(goal)
  await request
  assert.equal(board.snapshot().branches['"g1"'].lanes, undefined)
  const count = api.calls.length
  await board.requestMove(card, 'g1', 'planned', 'active')
  assert.equal(api.calls.length, count)
})

test('same-lane and cross-Goal drops send nothing; cancel confirms; uncertain completion retries same ID', async () => {
  const api = fakeRest()
  const board = createBoard(api.rest)
  await open(board, api)
  api.answers.push(goal)
  await board.toggleGoal('g1')
  const calls = api.calls.length
  assert.equal(operationFor('done', 'planned'), undefined)
  board.setDrag(card, 'g1', 'planned')
  await board.drop('g2', 'done')
  board.setDrag(card, 'g1', 'planned')
  await board.drop('g1', 'planned')
  assert.equal(api.calls.length, calls)
  await board.requestMove(card, 'g1', 'planned', 'cancelled')
  assert.equal(board.snapshot().confirmation.card.title, 'Fixture task')
  board.dismissCancellation()
  assert.equal(api.calls.length, calls)
  api.answers.push(new Error('timeout'))
  await board.requestMove(card, 'g1', 'planned', 'done')
  const attempted = api.calls.at(-1).body
  assert.equal(attempted.operation, 'complete')
  assert.equal(board.snapshot().branches['"g1"'].lanes.planned.cards[0].id, 't1')
  api.answers.push({ ...card, status: 'done', counts: { planned: 12, done: 1 } },
    { ...goal, lanes: { planned: { ...planned, cards: [], count: 12, remaining: 12 } } })
  await board.retry('t1')
  assert.deepEqual(api.calls.at(-2).body, attempted)
  assert.equal(api.calls.at(-1).body.lane, 'planned')
  assert.equal(board.snapshot().branches['"g1"'].lanes.done.count, 1)
})

test('cancel sends optional reason only after confirmation; runtime HTTP errors keep source cards', async () => {
  const api = fakeRest()
  const board = createBoard(api.rest)
  await open(board, api)
  api.answers.push(goal)
  await board.toggleGoal('g1')
  await board.requestMove(card, 'g1', 'planned', 'cancelled')
  api.answers.push(new Error('Error invoking remote method: Error: 409: ' +
    JSON.stringify({ error: { code: 'DEPENDENCY_BLOCKED', details: { blockers: [{ title: 'Prerequisite' }] } } })))
  await board.confirmCancellation('')
  const payload = api.calls.at(-1).body
  assert.equal(payload.confirmed, true)
  assert.equal(payload.reason, '')
  assert.match(board.snapshot().error, /Prerequisite/)
  assert.equal(board.snapshot().branches['"g1"'].lanes.planned.cards[0].id, 't1')
  assert.deepEqual(board.snapshot().pending, {})
})

test('card date uses the device time zone for the full timestamp', () => {
  const previous = process.env.TZ
  try {
    process.env.TZ = 'America/Los_Angeles'
    const west = displayDate('2026-01-01T01:30:00.123456Z')
    process.env.TZ = 'Asia/Shanghai'
    assert.notEqual(west, displayDate('2026-01-01T01:30:00.123456Z'))
  } finally {
    if (previous === undefined) delete process.env.TZ
    else process.env.TZ = previous
  }
})
