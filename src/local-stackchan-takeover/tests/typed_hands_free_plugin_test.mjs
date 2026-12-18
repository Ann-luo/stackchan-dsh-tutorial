#!/usr/bin/env node
/**
 * Offline tests for the takeover plugin after moving hands-free control to
 * the role-owned `hands_free` tool.
 *
 * The plugin should only follow the current conversation, guard robot tools
 * (including hands_free and speak), and clear stale routing when a brand-new
 * chat has no session ID yet. It must no longer intercept typed control
 * phrases itself.
 */
import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const PLUGIN_INDEX =
  process.env.STACKCHAN_TAKEOVER_PLUGIN_INDEX ||
  resolve(here, '../lib/index.js')
const ROLE_CWD = '/tmp/stackchan-fake-role'
const OTHER_ROLE_CWD = '/tmp/stackchan-fake-other-role'
const NORMAL_CWD = '/root/workspace'
const ROLE_SESSION = 'session-test-role'
const OTHER_ROLE_SESSION = 'session-test-other'
const NORMAL_SESSION = 'session-test-normal'

const temp = mkdtempSync(join(tmpdir(), 'stackchan-takeover-'))
const policyFile = join(temp, 'policy.json')
writeFileSync(
  policyFile,
  JSON.stringify({
    workspaces: {
      [ROLE_CWD]: { role: '测试角色' },
      [OTHER_ROLE_CWD]: { role: '角色二' },
    },
    allowedTools: ['load_tools', 'speak', 'hands_free', 'get_status'],
  }),
)

let caseCounter = 0
let rpcCounter = 0
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function baseState(overrides = {}) {
  return {
    enabled: true,
    sessionId: ROLE_SESSION,
    workspace: ROLE_CWD,
    role: '测试角色',
    ...overrides,
  }
}

async function newHarness(state) {
  const id = ++caseCounter
  const stateFile = join(temp, `state-${id}.json`)
  const logFile = join(temp, `takeover-${id}.log`)
  writeFileSync(stateFile, JSON.stringify(state, null, 2))
  const env = {
    STACKCHAN_TAKEOVER_STATE: stateFile,
    STACKCHAN_TAKEOVER_POLICY: policyFile,
    STACKCHAN_TAKEOVER_LOG: logFile,
  }
  const previous = {}
  for (const [key, value] of Object.entries(env)) {
    previous[key] = process.env[key]
    process.env[key] = value
  }
  let mod
  try {
    mod = await import(pathToFileURL(PLUGIN_INDEX).href + `?test=${id}`)
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
  }
  const handlers = new Map()
  const uiHandlers = new Map()
  let stripFn = null
  const ctx = {
    on: (event, fn) => {
      handlers.set(event, fn)
      return () => {}
    },
    inject: (names, callback) => {
      if (names.includes('tools')) {
        callback({ tools: { guard: () => () => {} }, effect: () => {} })
      }
      if (names.includes('dshGo')) {
        callback({
          dshGo: {
            on: (uiId, fn) => {
              uiHandlers.set(uiId, fn)
            },
            strip: (_id, fn) => {
              stripFn = fn
              return () => {}
            },
          },
        })
      }
    },
    effect: () => {},
    get: (name) =>
      name === 'sessionController'
        ? { list: async () => ({ items: [] }) }
        : undefined,
  }
  mod.apply(ctx)
  assert.ok(handlers.has('session/event'), 'session/event handler registered')
  assert.ok(uiHandlers.has('takeover-status'), 'takeover-status handler registered')
  assert.ok(stripFn, 'stress strip callback registered')
  return {
    mod,
    handlers,
    uiHandlers,
    stripFn,
    stateFile,
    logFile,
    emitUser(sid, text, options = {}) {
      const cwd = options.cwd || ROLE_CWD
      const source = {
        kind: options.sourceKind || 'user',
        rpcId: options.rpcId || `test-rpc-${++rpcCounter}`,
        ...(options.principal ? { principal: options.principal } : {}),
      }
      handlers.get('session/event')(
        { id: sid, header: { cwd } },
        {
          type: 'user/message',
          data: {
            role: 'user',
            id: `test-msg-${rpcCounter}`,
            content: [{ type: 'text', text }],
            source,
          },
        },
      )
    },
    logText() {
      return readFileSync(logFile, 'utf8')
    },
  }
}

const tests = []
function test(name, fn) {
  tests.push({ name, fn })
}

test('typed control messages are not intercepted by the plugin', async () => {
  const h = await newHarness(baseState())
  h.emitUser(ROLE_SESSION, '开启主动听')
  h.emitUser(ROLE_SESSION, '关闭主动听')
  await sleep(80)
  const log = h.logText()
  assert.match(log, /"event":"user-message-observed"/)
  assert.doesNotMatch(log, /typed-command|hands-free-request|requestHandsFree/)
  assert.equal('requestHandsFree' in h.mod, false)
})

test('user message follows the current conversation and workspace', async () => {
  const h = await newHarness(baseState())
  h.emitUser(OTHER_ROLE_SESSION, '你好', { cwd: OTHER_ROLE_CWD })
  await sleep(80)
  const log = h.logText()
  assert.match(log, /"event":"session-changed"/)
  assert.match(log, new RegExp(OTHER_ROLE_SESSION))
  const stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.sessionId, OTHER_ROLE_SESSION)
  assert.equal(stored.workspace, OTHER_ROLE_CWD)
  assert.equal(stored.role, '角色二')
})

test('new blank chat clears the stale session and reports no session', async () => {
  const h = await newHarness(baseState())
  let emitted = null
  const cleanup = h.stripFn(
    { sessionId: null },
    (payload) => {
      emitted = payload
    },
    { locale: 'zh' },
  )
  cleanup?.()
  assert.match(emitted.text, /无会话/)
  const stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.enabled, true)
  assert.equal(stored.sessionId, null)
  assert.equal(stored.workspace, null)
  assert.equal(stored.role, null)
  const toast = h.uiHandlers.get('takeover-status')(
    { sessionId: null },
    { locale: 'zh' },
  )
  assert.match(toast.toast, /还没有会话/)
  const log = h.logText()
  assert.match(log, /"event":"session-cleared"/)
  assert.match(log, /"event":"strip-sync-unbound"/)
})

test('takeover-status with a real session keeps the session', async () => {
  const h = await newHarness(baseState())
  const toast = h.uiHandlers.get('takeover-status')(
    { sessionId: ROLE_SESSION },
    { locale: 'zh' },
  )
  assert.match(toast.toast, /已对齐当前对话/)
  const stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.enabled, true)
  assert.equal(stored.sessionId, ROLE_SESSION)
})

test('guard allows hands_free and speak only for the active takeover session', async () => {
  const h = await newHarness(baseState())
  for (const tool of ['hands_free', 'speak']) {
    const allowed = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: ROLE_CWD,
      sessionId: ROLE_SESSION,
    })
    assert.equal(allowed.allowed, true, `${tool} should be allowed`)
    const wrongSession = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: ROLE_CWD,
      sessionId: 'session-other',
    })
    assert.equal(wrongSession.allowed, false, `${tool} wrong session denied`)
    const normalChat = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: NORMAL_CWD,
      sessionId: ROLE_SESSION,
    })
    assert.equal(normalChat.applies, false)
  }
})

test('guard refuses raw say/listen and blocks when takeover is off', async () => {
  const h = await newHarness(baseState())
  for (const tool of ['say', 'listen']) {
    const denied = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: ROLE_CWD,
      sessionId: ROLE_SESSION,
    })
    assert.equal(denied.allowed, false)
  }
  const off = await newHarness(baseState({ enabled: false }))
  const denied = off.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__hands_free',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(denied.allowed, false)
})

test('non-owner principal messages do not follow', async () => {
  const h = await newHarness(baseState())
  h.emitUser(OTHER_ROLE_SESSION, 'hello', {
    cwd: OTHER_ROLE_CWD,
    principal: { kind: 'user' },
  })
  await sleep(80)
  const stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.sessionId, ROLE_SESSION)
})

let failed = 0
try {
  for (const item of tests) {
    try {
      await item.fn()
      console.log(`PASS ${item.name}`)
    } catch (error) {
      failed += 1
      console.log(`FAIL ${item.name}`)
      console.log(`  ${error?.stack ?? error}`)
    }
  }
} finally {
  rmSync(temp, { recursive: true, force: true })
}

if (failed > 0) {
  console.log(`\n${tests.length - failed} passed, ${failed} failed`)
  process.exit(1)
}
console.log(`\n${tests.length} passed, 0 failed`)
