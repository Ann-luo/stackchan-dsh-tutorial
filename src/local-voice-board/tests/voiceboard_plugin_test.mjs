import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const temp = mkdtempSync(join(tmpdir(), 'voiceboard-plugin-test-'))
const configFile = join(temp, 'config.json')
const controlFile = join(temp, 'board_control.json')
const stackFile = join(temp, 'stack.json')
const stackControlFile = join(temp, 'stack_control.json')
const remoteControlFile = join(temp, 'remote_control.json')
const remoteLeaseFile = join(temp, 'remote_lease.json')
let passed = 0

function check(condition, message) {
  assert.ok(condition, message)
  passed++
}

let online = true
let speaking = false
let orch = 'thinking'
let listening = true
let volume = 70
let brightness = 60
let stackHealthUp = true
let stackBusy = false
let stackHandsFreeStatus = 'off'
function deviceStatus() {
  return {
    battery: { level: 82, charging: false },
    network: { type: 'wifi', signal: 'strong' },
    audio_speaker: { volume },
    screen: { brightness },
    at: Date.now(),
  }
}
const server = createServer((req, res) => {
  if (req.url === '/health') {
    if (!stackHealthUp) {
      res.writeHead(503, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ ok: false }))
      return
    }
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(
      JSON.stringify({
        ok: true,
        busy: stackBusy,
        hands_free: {
          status: stackHandsFreeStatus,
          armed: stackHandsFreeStatus === 'armed',
          engaged: stackHandsFreeStatus === 'listening',
        },
      }),
    )
    return
  }
  if (req.url === '/admin/state' && req.headers['x-token'] === 'test-token') {
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(
      JSON.stringify({
        board: { enabled: true, online, speaking, orch, listening },
        voiceRole: '角色B',
        route: { role: '角色B', sessionId: 's-xie', source: 'current' },
        device: deviceStatus(),
      }),
    )
    return
  }
  if (
    req.url === '/admin/device' &&
    req.method === 'POST' &&
    req.headers['x-token'] === 'test-token'
  ) {
    let body = ''
    req.on('data', (chunk) => (body += chunk))
    req.on('end', () => {
      let patch = {}
      try {
        patch = JSON.parse(body || '{}')
      } catch {}
      if (Number.isFinite(patch.volume)) {
        volume = Math.max(0, Math.min(100, Math.round(patch.volume)))
      }
      if (Number.isFinite(patch.brightness)) {
        brightness = Math.max(0, Math.min(100, Math.round(patch.brightness)))
      }
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ ok: true, volume, brightness, device: deviceStatus() }))
    })
    return
  }
  res.writeHead(403)
  res.end('no')
})

try {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port
  writeFileSync(
    configFile,
    JSON.stringify({
      boardPort: port,
      boardToken: 'test-token',
      stackHealthUrl: `http://127.0.0.1:${port}/health`,
      roleRouting: {
        enabled: true,
        defaultRole: '角色A',
        routes: {
          '/workspace/role-a': { role: '角色A' },
          '/workspace/role-b': { role: '角色B' },
          '/workspace/role-c': { role: '角色C' },
        },
      },
    }),
  )
  writeFileSync(controlFile, JSON.stringify({ enabled: true }))
  writeFileSync(
    remoteControlFile,
    JSON.stringify({ enabled: false, modeId: null, photoAllowed: false, updatedAt: 0 }),
  )
  writeFileSync(
    remoteLeaseFile,
    JSON.stringify({ enabled: false, clearedAt: Date.now(), reason: 'test' }),
  )
  writeFileSync(
    stackFile,
    JSON.stringify({
      enabled: true,
      role: '角色B',
      sessionId: 's-xie',
      workspace: '/workspace/role-b',
    }),
  )

  process.env.VOICE_BOARD_DIR = temp
  process.env.VOICE_BOARD_STACK_STATE = stackFile
  process.env.VOICE_BOARD_STACK_CONTROL = stackControlFile
  process.env.STACKCHAN_REMOTE_CONTROL = remoteControlFile
  process.env.STACKCHAN_REMOTE_LEASE = remoteLeaseFile
  process.env.VOICE_BOARD_STACK_HEALTH_URL = `http://127.0.0.1:${port}/health`
  const { apply, __test: t } = await import(
    new URL('../lib/index.js', import.meta.url).href
  )
  const handlers = {}
  const strips = {}
  const panels = {}
  const ctx = {
    inject(_deps, fn) {
      fn({
        dshGo: {
          on: (id, handler) => (handlers[id] = handler),
          strip: (id, handler) => (strips[id] = handler),
          panel: (id, definition) => (panels[id] = definition),
        },
      })
    },
  }
  apply(ctx)

  check(typeof handlers['toggle-voiceboard'] === 'function', 'capsule handler missing')
  check(typeof strips['voiceboard-status'] === 'function', 'strip handler missing')
  check(!!panels['voice-board'], 'panel handler missing')

  let state = await t.snapshot()
  check(state.gatewayUp, 'gateway should be reachable')
  check(state.online, 'board should be online in fixture')
  check(state.projected.role === '角色B', 'role should follow current chat')
  check(state.projected.source === '跟随当前对话', 'role source should follow chat')
  check(state.stateKey === 'thinking', 'state should be thinking')
  check(t.formatStrip(state, true) === '2.16：角色B · 在想', 'strip text mismatch')
  let data = t.panelData(state, true)
  check(data.boardStatus === '开 · 在线', 'panel board status mismatch')
  check(data.boardRole === '角色B（跟随当前对话）', 'panel role mismatch')
  check(data.stackStatus === '开 · 角色B', 'panel stack status mismatch')
  check(data.toggleLabel === '关闭 2.16', 'panel toggle label should be off')
  check(data.batteryText === '82%', 'panel battery mismatch')
  check(data.networkText === 'wifi · 强', 'panel network mismatch')
  check(data.volumeText === '70', 'panel volume mismatch')
  check(data.brightnessText === '60', 'panel brightness mismatch')
  check(data.remoteStatus === '关', 'remote mode should default to off')
  check(
    data.remoteToggleLabel === '开启 2.16 遥控 StackChan',
    'remote toggle label should offer on',
  )
  check(data.remotePhotoStatus === '关（随遥控关闭）', 'photo should follow remote mode off')
  check(
    data.remotePhotoToggleLabel === '开启 2.16 拍照',
    'photo toggle label should offer on',
  )
  const view = panels['voice-board'].view({}, { locale: 'zh-CN' })
  check(view.type === 'stack' && view.title === '设备', 'panel view mismatch')
  const actionIds = view.children.flatMap((child) =>
    child.type === 'actions' ? child.items.map((item) => item.action) : [],
  )
  check(
    actionIds.includes('toggle_stack') &&
      actionIds.includes('bind_stack') &&
      actionIds.includes('toggle_remote') &&
      actionIds.includes('toggle_remote_photo'),
    'unified panel should expose StackChan, remote, and photo actions',
  )

  let healthState = await t.snapshot({ stackHealth: true })
  let healthData = t.panelData(healthState, true)
  check(healthData.stackChatText === '角色对话（角色B）', 'StackChan chat label mismatch')
  check(healthData.stackVoiceText === '在线', 'StackChan voice service should be online')
  check(healthData.stackHandsFreeText === '关', 'StackChan hands-free should be off')
  check(healthData.stackToggleLabel === '关闭机器人接管', 'StackChan toggle label should offer off')

  const toggleStackAction = panels['voice-board'].actions.toggle_stack
  check(typeof toggleStackAction === 'function', 'StackChan toggle action missing')
  const togglePending = toggleStackAction({}, { locale: 'zh-CN' })
  check(
    !!togglePending.pending && typeof togglePending.result === 'function',
    'StackChan toggle should be deferred',
  )
  let stackControl = JSON.parse(readFileSync(stackControlFile, 'utf8'))
  check(
    stackControl.action === 'setEnabled' && stackControl.enabled === false,
    'StackChan toggle request should ask to turn takeover off',
  )
  writeFileSync(
    stackFile,
    JSON.stringify({
      enabled: false,
      role: '角色B',
      sessionId: 's-xie',
      workspace: '/workspace/role-b',
    }),
  )
  let toggleResult = await togglePending.result()
  check(toggleResult.toast.includes('已关闭'), 'StackChan toggle result should confirm off')
  state = await t.snapshot()
  check(t.panelData(state, true).stackToggleLabel === '打开机器人接管', 'StackChan on label mismatch')

  const bindResult = panels['voice-board'].actions.bind_stack(
    { sessionId: 's-new-chat' },
    { locale: 'zh-CN' },
  )
  check(bindResult.toast.includes('对齐'), 'StackChan bind toast mismatch')
  stackControl = JSON.parse(readFileSync(stackControlFile, 'utf8'))
  check(
    stackControl.action === 'bindSession' && stackControl.sessionId === 's-new-chat',
    'StackChan bind request should carry the current session',
  )
  writeFileSync(
    stackFile,
    JSON.stringify({
      enabled: true,
      role: '角色B',
      sessionId: 's-xie',
      workspace: '/workspace/role-b',
    }),
  )

  stackBusy = true
  stackHandsFreeStatus = 'listening'
  healthState = await t.snapshot({ stackHealth: true })
  healthData = t.panelData(healthState, true)
  check(healthData.stackVoiceText === '在说', 'StackChan busy voice state mismatch')
  check(healthData.stackHandsFreeText === '在听', 'StackChan hands-free listening state mismatch')
  stackHealthUp = false
  healthState = await t.snapshot({ stackHealth: true })
  healthData = t.panelData(healthState, true)
  check(healthData.stackVoiceText === '未运行', 'StackChan health failure should say down')
  check(healthData.stackHandsFreeText === '—', 'StackChan hands-free should be unknown when down')
  stackHealthUp = true
  stackBusy = false
  stackHandsFreeStatus = 'off'

  let emitted = null
  const stopStrip = strips['voiceboard-status'](
    {},
    (value) => (emitted = value),
    { locale: 'zh-CN' },
  )
  await new Promise((resolve) => setTimeout(resolve, 200))
  check(emitted && emitted.text === '2.16：角色B · 在想', 'strip emit mismatch')
  stopStrip()

  let panelEmitted = null
  const stopData = panels['voice-board'].data(
    {},
    (value) => (panelEmitted = value),
    { locale: 'zh-CN' },
  )
  await new Promise((resolve) => setTimeout(resolve, 200))
  check(panelEmitted && panelEmitted.boardRole === '角色B（跟随当前对话）', 'panel data stream mismatch')
  stopData()

  let result = handlers['toggle-voiceboard']({}, { locale: 'zh-CN' })
  check(t.readControl() === false, 'capsule toggle should write off')
  check(result.toast.includes('已关闭'), 'capsule toast should say off')
  state = await t.snapshot()
  check(t.formatStrip(state, true) === '2.16：关', 'off strip text mismatch')
  check(t.panelData(state, true).toggleLabel === '打开 2.16', 'off panel label mismatch')

  result = panels['voice-board'].actions.toggle({}, { locale: 'zh-CN' })
  check(t.readControl() === true, 'panel toggle should write on')
  check(result.refresh === true, 'panel toggle should refresh')

  result = panels['voice-board'].actions.volume_up({}, { locale: 'zh-CN' })
  check(!!result.pending && typeof result.result === 'function', 'volume action should be deferred')
  result = await result.result()
  check(result.toast.includes('80'), 'volume toast should report new value')
  state = await t.snapshot()
  check(state.device.audio_speaker.volume === 80, 'fake gateway should receive volume=80')
  check(t.panelData(state, true).volumeText === '80', 'panel volume should update')

  writeFileSync(
    stackFile,
    JSON.stringify({ enabled: true, role: null, sessionId: 's-ws', workspace: '/root/workspace' }),
  )
  state = await t.snapshot()
  check(state.projected.role === null, 'ordinary chat must not fall back to a role')
  check(state.projected.source === '未绑定', 'ordinary source should be unbound')
  check(t.formatStrip(state, true) === '2.16：未绑定 · 在想', 'unbound strip mismatch')
  check(
    t.panelData(state, true).boardRole === '普通话题（不接）',
    'ordinary panel role should say not routed',
  )

  writeFileSync(
    stackFile,
    JSON.stringify({ enabled: false, role: null, sessionId: null, workspace: null }),
  )
  state = await t.snapshot()
  check(t.panelData(state, true).stackStatus === '关', 'StackChan off should be reported read-only')

  writeFileSync(
    stackFile,
    JSON.stringify({
      enabled: true,
      role: '角色B',
      sessionId: 's-xie',
      workspace: '/workspace/role-b',
    }),
  )
  online = false
  state = await t.snapshot()
  check(state.stateKey === 'offline', 'offline state mismatch')
  check(t.formatStrip(state, true) === '2.16：角色B · 离线', 'offline strip mismatch')

  online = true
  speaking = true
  orch = 'speaking'
  listening = false
  state = await t.snapshot()
  check(state.stateKey === 'speaking', 'speaking state mismatch')
  check(t.formatStrip(state, true) === '2.16：角色B · 在说', 'speaking strip mismatch')

  speaking = false
  orch = 'idle'
  state = await t.snapshot()
  check(state.stateKey === 'online', 'idle online state mismatch')
  check(t.formatStrip(state, true) === '2.16：角色B · 在线', 'online strip mismatch')

  const toggleRemoteAction = panels['voice-board'].actions.toggle_remote
  const toggleRemotePhotoAction = panels['voice-board'].actions.toggle_remote_photo
  check(typeof toggleRemoteAction === 'function', 'remote toggle action missing')
  check(typeof toggleRemotePhotoAction === 'function', 'remote photo action missing')
  const photoWhileOff = toggleRemotePhotoAction({}, { locale: 'zh-CN' })
  check(
    photoWhileOff.toast.includes('先打开 2.16 遥控'),
    'photo toggle should require remote mode first',
  )
  let remoteAction = toggleRemoteAction({}, { locale: 'zh-CN' })
  check(
    remoteAction.refresh === true && remoteAction.toast.includes('已打开'),
    'remote toggle should open and refresh',
  )
  const remoteMode = JSON.parse(readFileSync(remoteControlFile, 'utf8'))
  check(
    remoteMode.enabled === true && /^remote-/.test(remoteMode.modeId || ''),
    'remote toggle should write an enabled mode id',
  )
  state = await t.snapshot({ stackHealth: true })
  data = t.panelData(state, true)
  check(data.remoteStatus === '开 · 待命（按 BOOT 说话）', 'remote standby label mismatch')
  check(data.remotePhotoStatus === '关', 'photo should default off after enabling remote mode')
  check(
    data.remoteToggleLabel === '关闭 2.16 遥控 StackChan',
    'remote toggle label should offer off',
  )
  check(data.remoteNote.includes('静音'), 'remote note should mention StackChan stays silent')
  let photoAction = toggleRemotePhotoAction({}, { locale: 'zh-CN' })
  check(
    photoAction.refresh === true && photoAction.toast.includes('已打开'),
    'photo toggle should open and refresh',
  )
  const remoteModeWithPhoto = JSON.parse(readFileSync(remoteControlFile, 'utf8'))
  check(remoteModeWithPhoto.photoAllowed === true, 'photo toggle should persist permission')
  check(
    remoteModeWithPhoto.modeId === remoteMode.modeId,
    'photo toggle must not change the remote mode id',
  )
  state = await t.snapshot({ stackHealth: true })
  data = t.panelData(state, true)
  check(data.remotePhotoStatus === '开 · 仅限明确要求', 'photo enabled label mismatch')
  check(
    data.remotePhotoToggleLabel === '关闭 2.16 拍照',
    'photo toggle label should offer off',
  )
  check(data.remoteNote.includes('拍照小开关已开'), 'remote note should explain photo opt-in')

  writeFileSync(
    remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId: remoteMode.modeId,
      sessionId: 's-xie',
      role: '角色B',
      expiresAt: Date.now() + 60_000,
    }),
  )
  state = await t.snapshot({ stackHealth: true })
  data = t.panelData(state, true)
  check(data.remoteStatus === '遥控中（角色B）', 'active remote lease should show controlling role')

  writeFileSync(
    remoteLeaseFile,
    JSON.stringify({
      enabled: true,
      modeId: 'remote-stale',
      sessionId: 's-xie',
      role: '角色B',
      expiresAt: Date.now() + 60_000,
    }),
  )
  state = await t.snapshot({ stackHealth: true })
  check(
    t.panelData(state, true).remoteStatus === '开 · 待命（按 BOOT 说话）',
    'stale mode id lease must not activate remote control',
  )

  online = false
  state = await t.snapshot()
  check(
    t.panelData(state, true).remoteStatus === '开 · 2.16 离线（StackChan 仍静音）',
    'offline 2.16 should report muted remote state',
  )
  online = true

  remoteAction = toggleRemoteAction({}, { locale: 'zh-CN' })
  check(remoteAction.toast.includes('已关闭'), 'remote toggle should close')
  check(
    JSON.parse(readFileSync(remoteControlFile, 'utf8')).enabled === false &&
      JSON.parse(readFileSync(remoteControlFile, 'utf8')).photoAllowed === false,
    'remote toggle off should persist disabled mode and reset photo permission',
  )
  check(
    JSON.parse(readFileSync(remoteLeaseFile, 'utf8')).enabled === false,
    'remote toggle off should clear any lease',
  )
  state = await t.snapshot()
  check(t.panelData(state, true).remoteStatus === '关', 'remote off status mismatch')
  check(
    t.panelData(state, true).remotePhotoStatus === '关（随遥控关闭）',
    'photo off status should follow remote mode off',
  )

  console.log(`voice board plugin tests — ${passed} passed, 0 failed`)
} catch (error) {
  console.error('voice board plugin tests — FAIL:', error?.message || error)
  process.exitCode = 1
} finally {
  await new Promise((resolve) => server.close(resolve))
  rmSync(temp, { recursive: true, force: true })
}
