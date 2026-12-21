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
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const PLUGIN_INDEX =
  process.env.STACKCHAN_TAKEOVER_PLUGIN_INDEX ||
  fileURLToPath(new URL('../lib/index.js', import.meta.url))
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
    allowedTools: ['load_tools', 'speak', 'hands_free', 'get_status', 'move_head'],
    remoteAllowedTools: [
      'load_tools',
      'move_head',
      'get_head_angles',
      'set_avatar',
      'take_photo',
      'set_blink',
      'set_led',
      'set_leds',
      'set_all_leds',
      'clear_leds',
      'get_status',
      'get_device_info',
      'get_touch_state',
    ],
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

async function newHarness(state, options = {}) {
  const id = ++caseCounter
  const stateFile = join(temp, `state-${id}.json`)
  const logFile = join(temp, `takeover-${id}.log`)
  const controlFile = join(temp, `control-${id}.json`)
  const remoteControlFile = join(temp, `remote-control-${id}.json`)
  const remoteLeaseFile = join(temp, `remote-lease-${id}.json`)
  writeFileSync(stateFile, JSON.stringify(state, null, 2))
  writeFileSync(
    remoteControlFile,
    JSON.stringify({ enabled: false, modeId: null, photoAllowed: false, updatedAt: 0 }),
  )
  writeFileSync(
    remoteLeaseFile,
    JSON.stringify({ enabled: false, clearedAt: Date.now(), reason: 'test' }),
  )
  if (options.controlBefore) {
    writeFileSync(controlFile, JSON.stringify(options.controlBefore, null, 2))
  }
  const env = {
    STACKCHAN_TAKEOVER_STATE: stateFile,
    STACKCHAN_TAKEOVER_POLICY: policyFile,
    STACKCHAN_TAKEOVER_LOG: logFile,
    STACKCHAN_TAKEOVER_CONTROL: controlFile,
    STACKCHAN_REMOTE_CONTROL: remoteControlFile,
    STACKCHAN_REMOTE_LEASE: remoteLeaseFile,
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
    controlFile,
    remoteControlFile,
    remoteLeaseFile,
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

test('control request toggles takeover and binds the current chat', async () => {
  const h = await newHarness(baseState())
  writeFileSync(
    h.controlFile,
    JSON.stringify({
      requestId: 'req-off',
      action: 'setEnabled',
      enabled: false,
      at: Date.now(),
    }),
  )
  await sleep(600)
  let stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.enabled, false)
  assert.match(h.logText(), /"event":"control-set-enabled"/)
  writeFileSync(
    h.controlFile,
    JSON.stringify({
      requestId: 'req-bind',
      action: 'bindSession',
      sessionId: OTHER_ROLE_SESSION,
      at: Date.now(),
    }),
  )
  await sleep(600)
  stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.sessionId, OTHER_ROLE_SESSION)
  assert.match(h.logText(), /"event":"control-bind-session"/)
})

test('a stale control request from before startup is ignored', async () => {
  const h = await newHarness(baseState({ enabled: true }), {
    controlBefore: {
      requestId: 'req-stale',
      action: 'setEnabled',
      enabled: false,
      at: Date.now(),
    },
  })
  await sleep(600)
  const stored = JSON.parse(readFileSync(h.stateFile, 'utf8'))
  assert.equal(stored.enabled, true)
  assert.match(h.logText(), /"event":"control-stale-ignored"/)
})

test('remote lease allows body tools for its role session even with takeover off', async () => {
  const h = await newHarness(baseState({ enabled: false }))
  const modeId = 'remote-test-mode'
  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: true, modeId, updatedAt: Date.now() }),
  )
  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      expiresAt: Date.now() + 60_000,
    }),
  )
  for (const tool of [
    'load_tools',
    'move_head',
    'get_head_angles',
    'set_avatar',
    'set_blink',
    'set_led',
    'set_leds',
    'set_all_leds',
    'clear_leds',
    'get_status',
    'get_device_info',
    'get_touch_state',
  ]) {
    const decision = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: ROLE_CWD,
      sessionId: ROLE_SESSION,
    })
    assert.equal(decision.allowed, true, `${tool} should be allowed by remote lease`)
    assert.equal(decision.mode, 'remote', `${tool} should use remote mode`)
  }
  for (const tool of ['speak', 'hands_free', 'take_photo', 'set_volume', 'set_brightness']) {
    const decision = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: ROLE_CWD,
      sessionId: ROLE_SESSION,
    })
    assert.equal(decision.allowed, false, `${tool} should be blocked in remote lease`)
    assert.match(decision.reason, /2\.16 遥控/)
  }
  const offAvatar = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__set_avatar',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
    args: { face: 'off' },
  })
  assert.equal(offAvatar.allowed, false, 'remote mode must not hide the avatar with off')
  const wrongSession = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__move_head',
    cwd: ROLE_CWD,
    sessionId: 'session-other',
  })
  assert.equal(wrongSession.allowed, false, 'remote lease must not leak to another session')
  const normalChat = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__move_head',
    cwd: NORMAL_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(normalChat.applies, false, 'ordinary chats must never gain remote access')
  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      expiresAt: Date.now() - 1,
    }),
  )
  const expired = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__move_head',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(expired.allowed, false, 'expired remote lease must be denied')
})

test('remote mode keeps StackChan silent even without a lease', async () => {
  const h = await newHarness(baseState({ enabled: true }))
  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: true, modeId: 'remote-only-mode', updatedAt: Date.now() }),
  )
  const move = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__move_head',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(move.allowed, true, 'normal takeover body access still works without a lease')
  assert.equal(move.mode, 'takeover')
  for (const tool of ['speak', 'hands_free']) {
    const decision = h.mod.evaluateStackchanToolCall({
      name: `mcp__stackchan__${tool}`,
      cwd: ROLE_CWD,
      sessionId: ROLE_SESSION,
    })
    assert.equal(decision.allowed, false, `${tool} must stay blocked while remote mode is on`)
    assert.match(decision.reason, /暂时静音/)
  }
})

test('remote lease requires enabled mode and matching mode id', async () => {
  const h = await newHarness(baseState({ enabled: false }))
  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: false, modeId: null, updatedAt: Date.now() }),
  )
  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId: 'remote-stale-mode',
      sessionId: ROLE_SESSION,
      role: '测试角色',
      expiresAt: Date.now() + 60_000,
    }),
  )
  const off = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__move_head',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(off.allowed, false, 'lease must be ignored when the mode is off')
  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: true, modeId: 'remote-new-mode', updatedAt: Date.now() }),
  )
  const mismatch = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__move_head',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(mismatch.allowed, false, 'lease from another mode id must be denied')
})

test('remote photo requires the photo switch and the per-turn snapshot', async () => {
  const h = await newHarness(baseState({ enabled: false }))
  const modeId = 'remote-photo-mode'
  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: true, modeId, photoAllowed: true, updatedAt: Date.now() }),
  )
  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      photoAllowed: false,
      expiresAt: Date.now() + 60_000,
    }),
  )
  let decision = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__take_photo',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(decision.allowed, false, 'photo must be denied when the turn did not opt in')
  assert.match(decision.reason, /没有开启拍照/)

  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      photoAllowed: true,
      expiresAt: Date.now() + 60_000,
    }),
  )
  decision = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__take_photo',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(decision.allowed, true, 'photo should be allowed when both switches match')
  assert.equal(decision.mode, 'remote')

  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: true, modeId, photoAllowed: false, updatedAt: Date.now() }),
  )
  decision = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__take_photo',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(decision.allowed, false, 'turning the photo switch off must revoke photo immediately')

  writeFileSync(
    h.remoteControlFile,
    JSON.stringify({ enabled: true, modeId, photoAllowed: true, updatedAt: Date.now() }),
  )
  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      photoAllowed: true,
      expiresAt: Date.now() - 1,
    }),
  )
  decision = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__take_photo',
    cwd: ROLE_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(decision.allowed, false, 'expired photo lease must be denied')
  const normalChat = h.mod.evaluateStackchanToolCall({
    name: 'mcp__stackchan__take_photo',
    cwd: NORMAL_CWD,
    sessionId: ROLE_SESSION,
  })
  assert.equal(normalChat.applies, false, 'ordinary chat must not get remote photo access')
})

test('toggleRemoteFromUi owns the switch, issues a new mode id, and clears leases', async () => {
  const h = await newHarness(baseState({ enabled: true }))
  assert.equal(h.mod.readRemoteUiState().enabled, false)
  const on = h.mod.toggleRemoteFromUi({}, 'test')
  assert.equal(on.enabled, true)
  assert.match(on.modeId, /^remote-/)
  const stored = JSON.parse(readFileSync(h.remoteControlFile, 'utf8'))
  assert.equal(stored.enabled, true)
  assert.equal(stored.modeId, on.modeId)
  assert.equal(JSON.parse(readFileSync(h.remoteLeaseFile, 'utf8')).enabled, false)
  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId: on.modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      expiresAt: Date.now() + 60_000,
    }),
  )
  assert.equal(h.mod.readRemoteUiState().leaseActive, true)
  const off = h.mod.toggleRemoteFromUi({}, 'test')
  assert.equal(off.enabled, false)
  assert.equal(JSON.parse(readFileSync(h.remoteLeaseFile, 'utf8')).enabled, false)
  assert.equal(h.mod.readRemoteUiState().enabled, false)
})

test('toggleRemotePhotoFromUi is a separate opt-in and resets with remote mode', async () => {
  const h = await newHarness(baseState({ enabled: true }))
  assert.throws(
    () => h.mod.toggleRemotePhotoFromUi({}, 'test'),
    /remote mode is off/,
  )
  const on = h.mod.toggleRemoteFromUi({}, 'test')
  let stored = JSON.parse(readFileSync(h.remoteControlFile, 'utf8'))
  assert.equal(stored.photoAllowed, false, 'enabling remote mode must start with photo off')

  writeFileSync(
    h.remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId: on.modeId,
      sessionId: ROLE_SESSION,
      role: '测试角色',
      expiresAt: Date.now() + 60_000,
    }),
  )
  let result = h.mod.toggleRemotePhotoFromUi({}, 'test')
  assert.equal(result.photoAllowed, true)
  stored = JSON.parse(readFileSync(h.remoteControlFile, 'utf8'))
  assert.equal(stored.photoAllowed, true)
  assert.equal(stored.modeId, on.modeId)
  assert.equal(h.mod.readRemoteUiState().photoAllowed, true)
  assert.equal(
    JSON.parse(readFileSync(h.remoteLeaseFile, 'utf8')).enabled,
    true,
    'toggling photo must not disturb the current turn lease',
  )

  result = h.mod.toggleRemotePhotoFromUi({}, 'test')
  assert.equal(result.photoAllowed, false)
  h.mod.toggleRemotePhotoFromUi({}, 'test')
  h.mod.toggleRemoteFromUi({}, 'test')
  stored = JSON.parse(readFileSync(h.remoteControlFile, 'utf8'))
  assert.equal(stored.photoAllowed, false, 'turning remote mode off must reset photo permission')
  assert.equal(h.mod.readRemoteUiState().photoAllowed, false)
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
