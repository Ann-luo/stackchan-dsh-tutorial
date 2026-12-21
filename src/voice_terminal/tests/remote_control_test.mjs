import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { createRequire } from 'node:module'
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const require = createRequire(import.meta.url)
const Remote = require('../remote-control.js')
const { Orchestrator } = require('../core/turn.js')

const temp = mkdtempSync(join(tmpdir(), 'voice-remote-test-'))
const modeFile = join(temp, 'remote_control.json')
const leaseFile = join(temp, 'remote_lease.json')
process.env.STACKCHAN_REMOTE_CONTROL = modeFile
process.env.STACKCHAN_REMOTE_LEASE = leaseFile
let passed = 0

function check(condition, message) {
  assert.ok(condition, message)
  passed++
}

function writeMode(enabled, modeId, photoAllowed = false) {
  writeFileSync(
    modeFile,
    JSON.stringify({
      enabled,
      modeId: enabled ? modeId : null,
      photoAllowed: enabled ? photoAllowed === true : false,
      updatedAt: Date.now(),
    }),
  )
}

try {
  check(Remote.readMode().enabled === false, 'missing mode file should mean off')
  check(Remote.leaseIsActive() === false, 'missing lease should not be active')

  writeMode(true, 'mode-one')
  check(Remote.readMode().enabled === true, 'mode file should enable remote mode')
  check(Remote.readMode().photoAllowed === false, 'photo should default off')
  const lease = Remote.startLease({
    modeId: 'mode-one',
    sessionId: 'session-role',
    role: '测试角色',
    ttlMs: 60_000,
  })
  check(lease.enabled && lease.modeId === 'mode-one', 'lease should carry the active mode')
  check(lease.sessionId === 'session-role' && lease.role === '测试角色', 'lease scope mismatch')
  check(lease.expiresAt > lease.issuedAt, 'lease should have a positive lifetime')
  check(
    (statSync(leaseFile).mode & 0o777) === 0o600,
    'lease file should be private (0600)',
  )
  check(Remote.leaseIsActive({ sessionId: 'session-role' }) === true, 'matching lease should be active')
  check(
    Remote.leaseIsActive({ sessionId: 'other-session' }) === false,
    'lease must not apply to another session',
  )
  check(
    Remote.leaseIsActive({ sessionId: 'session-role', role: '另一个角色' }) === false,
    'lease must not apply to another role',
  )
  check(
    Remote.leaseIsActive({ sessionId: 'session-role', now: lease.expiresAt }) === false,
    'expired lease must not be active',
  )
  check(Remote.clearLease('test-clear') === true, 'clearLease should succeed')
  check(JSON.parse(readFileSync(leaseFile, 'utf8')).enabled === false, 'cleared lease should be disabled')

  Remote.startLease({ modeId: 'mode-one', sessionId: 'session-role', role: '测试角色' })
  writeMode(true, 'mode-two')
  check(Remote.leaseIsActive({ sessionId: 'session-role' }) === false, 'old lease must fail a new mode id')
  writeMode(true, 'mode-photo', true)
  const photoLease = Remote.startLease({
    modeId: 'mode-photo',
    sessionId: 'session-role',
    role: '测试角色',
  })
  check(photoLease.photoAllowed === true, 'lease should snapshot the photo permission')
  check(Remote.readLease().photoAllowed === true, 'stored lease should carry the photo permission')
  check(
    Remote.remoteHint().includes('拍照开关开'),
    'photo-enabled hint should tell the model that photo is available on explicit request',
  )
  check(
    Remote.remoteHint({ enabled: true, photoAllowed: false }).includes('不能拍照'),
    'photo-off hint should say photo is unavailable',
  )
  check(Remote.remoteHint({ enabled: false }) === '', 'off mode should not add a remote hint')
  writeMode(false, null)
  check(Remote.remoteHint() === '', 'off mode file should produce no remote hint')
  assert.throws(
    () => Remote.startLease({ modeId: 'mode-two', sessionId: 'session-role' }),
    /remote mode is off/,
  )
  passed++

  let hinted = null
  const hintedOrch = new Orchestrator({
    telos: new EventEmitter(),
    tts: {},
    opts: { remoteHint: () => '2.16 遥控测试提示' },
  })
  hinted = hintedOrch._boardMsg('你好', [])
  check(hinted.includes('2.16 遥控测试提示'), 'board message should include the remote hint')
  check(hinted.endsWith('\n你好'), 'the original user text must remain the second line')
  const plain = new Orchestrator({ telos: new EventEmitter(), tts: {}, opts: {} })._boardMsg('你好', [])
  check(!plain.includes('遥控测试提示'), 'plain board message should not gain a remote hint')

  const endings = []
  let endedRoute = null
  let sent = null
  const fakeTelos = new EventEmitter()
  fakeTelos.say = async (payload, sessionId) => {
    sent = payload
    return {
      sessionId,
      text: '收到。',
      cost: 0,
      timings: { start: 0, firstDelta: 1, total: 2 },
    }
  }
  const turnOrch = new Orchestrator({
    telos: fakeTelos,
    tts: {},
    opts: {
      voiceMode: 'mute',
      resolveRoute: async () => ({ role: '测试角色', sessionId: 'session-role', workspace: '/tmp/test' }),
      remoteHint: () => '2.16 遥控测试提示',
      onTurnEnd: (route) => {
        endings.push(1)
        endedRoute = route
      },
    },
  })
  await turnOrch._startTurn('测试一句话')
  check(sent && sent.includes('2.16 遥控测试提示'), 'remote hint should reach the model payload')
  check(endings.length === 1, 'onTurnEnd should fire exactly once for a normal turn')
  check(endedRoute && endedRoute.role === '测试角色', 'onTurnEnd should receive the resolved route')

  console.log(`voice remote control tests — ${passed} passed, 0 failed`)
} catch (error) {
  console.error(`voice remote control tests — FAIL: ${error?.stack || error}`)
  process.exitCode = 1
} finally {
  rmSync(temp, { recursive: true, force: true })
}
