// 2.16 portable voice board and the desk StackChan share one device panel.
// The gateway reads board_control.json; this plugin writes it. The StackChan
// takeover toggle stays owned by local-stackchan-takeover and is called through
// its exported UI API, so the robot guard and session routing are unchanged.
import {
  appendFileSync,
  chmodSync,
  mkdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  readRemoteUiState,
  syncTakeoverFromUi,
  toggleTakeoverFromUi,
  toggleRemotePhotoFromUi,
  toggleRemoteFromUi,
} from '../../local-stackchan-takeover/lib/index.js'

export const name = 'local-voice-board'
let PLUGIN_VERSION = 'unknown'
try {
  const pkg = JSON.parse(
    readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'package.json'), 'utf8'),
  )
  if (typeof pkg?.version === 'string' && pkg.version.trim()) {
    PLUGIN_VERSION = pkg.version.trim()
  }
} catch {}

const VOICE_DIR = process.env.VOICE_BOARD_DIR || '/root/workspace/tools/voice-terminal'
const STACK_STATE_FILE =
  process.env.VOICE_BOARD_STACK_STATE || '/root/workspace/tools/stackchan-mcp/voice_state.json'
const STACK_CONTROL_FILE =
  process.env.VOICE_BOARD_STACK_CONTROL ||
  '/root/workspace/tools/stackchan-mcp/takeover_control.json'

function configFile() {
  return join(VOICE_DIR, 'config.json')
}
function controlFile() {
  return join(VOICE_DIR, 'board_control.json')
}
function logFile() {
  return join(VOICE_DIR, 'logs', 'voiceboard-plugin.log')
}

function log(entry) {
  try {
    const file = logFile()
    mkdirSync(dirname(file), { recursive: true })
    appendFileSync(file, JSON.stringify({ at: new Date().toISOString(), ...entry }) + '\n')
    try {
      chmodSync(file, 0o600)
    } catch {}
  } catch {}
}

function readJson(file) {
  try {
    return JSON.parse(readFileSync(file, 'utf8'))
  } catch {
    return null
  }
}

function readControl() {
  const value = readJson(controlFile())
  return value ? value.enabled !== false : true
}

function writeControl(enabled) {
  const file = controlFile()
  mkdirSync(dirname(file), { recursive: true })
  const temp = file + '.tmp-' + process.pid + '-' + Date.now()
  writeFileSync(
    temp,
    JSON.stringify(
      { enabled: enabled === true, updatedAt: Date.now(), updatedBy: 'local-voice-board' },
      null,
      2,
    ) + '\n',
    { mode: 0o600 },
  )
  try {
    chmodSync(temp, 0o600)
  } catch {}
  renameSync(temp, file)
}

function newRequestId() {
  return `voiceboard-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

function writeStackControl(entry) {
  const file = STACK_CONTROL_FILE
  mkdirSync(dirname(file), { recursive: true })
  const temp = file + '.tmp-' + process.pid + '-' + Date.now()
  const payload = { requestId: newRequestId(), at: Date.now(), ...entry }
  writeFileSync(temp, JSON.stringify(payload, null, 2) + '\n', { mode: 0o600 })
  try {
    chmodSync(temp, 0o600)
  } catch {}
  renameSync(temp, file)
  return payload
}

function readStackChan() {
  const value = readJson(STACK_STATE_FILE)
  return {
    found: !!value && typeof value === 'object',
    enabled: value?.enabled === true,
    role: typeof value?.role === 'string' && value.role ? value.role : null,
    sessionId:
      typeof value?.sessionId === 'string' && value.sessionId ? value.sessionId : null,
    workspace: typeof value?.workspace === 'string' ? value.workspace : null,
  }
}

function readRemoteState() {
  try {
    return readRemoteUiState()
  } catch {
    return {
      enabled: false,
      modeId: null,
      photoAllowed: false,
      updatedAt: 0,
      leaseActive: false,
      leaseSessionId: null,
      leaseRole: null,
      leaseExpiresAt: null,
    }
  }
}

function remoteStatusText(state, zh) {
  const remote = state.remote
  if (!remote?.enabled) return zh ? '关' : 'Off'
  if (!state.fileEnabled) {
    return zh
      ? '开 · 2.16 已关（StackChan 仍静音）'
      : 'On · 2.16 off (StackChan muted)'
  }
  if (!state.gatewayUp) {
    return zh
      ? '开 · 2.16 网关未开（StackChan 仍静音）'
      : 'On · 2.16 gateway off (StackChan muted)'
  }
  if (!state.online) {
    return zh
      ? '开 · 2.16 离线（StackChan 仍静音）'
      : 'On · 2.16 offline (StackChan muted)'
  }
  if (remote.leaseActive) {
    return zh
      ? `遥控中${remote.leaseRole ? `（${remote.leaseRole}）` : ''}`
      : `Controlling${remote.leaseRole ? ` (${remote.leaseRole})` : ''}`
  }
  if (state.stackHealthError || state.stackHealth?.ok === false) {
    return zh ? '开 · StackChan 语音服务未运行' : 'On · StackChan voice service down'
  }
  return zh ? '开 · 待命（按 BOOT 说话）' : 'On · standby (press BOOT)'
}

function remotePhotoStatusText(state, zh) {
  if (!state.remote?.enabled) {
    return zh ? '关（随遥控关闭）' : 'Off (follows remote mode)'
  }
  return state.remote.photoAllowed
    ? zh
      ? '开 · 仅限明确要求'
      : 'On · explicit requests only'
    : zh
      ? '关'
      : 'Off'
}

function projectRole(config, stack) {
  const routing = config?.roleRouting
  const fallback =
    routing && typeof routing.defaultRole === 'string' && routing.defaultRole
      ? routing.defaultRole
      : null
  if (!routing || routing.enabled === false || !routing.routes || typeof routing.routes !== 'object') {
    return { role: fallback, source: '固定' }
  }
  let best = null
  const workspace = stack.workspace
  if (typeof workspace === 'string' && workspace.startsWith('/')) {
    for (const [key, route] of Object.entries(routing.routes)) {
      if (!route || typeof route !== 'object') continue
      if (workspace !== key && !workspace.startsWith(key + '/')) continue
      if (!best || key.length > best.key.length) best = { key, route }
    }
  }
  if (best && typeof best.route.role === 'string' && best.route.role) {
    return { role: best.route.role, source: '跟随当前对话' }
  }
  // 普通话题/未识别工作区：不绑定角色，绝不回退到默认角色。
  return { role: null, source: '未绑定' }
}

async function fetchGateway(config) {
  const port = Number(config?.boardPort) || 8791
  const token = typeof config?.boardToken === 'string' ? config.boardToken : ''
  if (!token) throw new Error('网关配置缺少令牌')
  const response = await fetch(`http://127.0.0.1:${port}/admin/state`, {
    headers: { 'x-token': token },
    signal: AbortSignal.timeout(1500),
  })
  if (!response.ok) throw new Error('HTTP ' + response.status)
  return await response.json()
}

function stackHealthUrl(config) {
  const override = process.env.VOICE_BOARD_STACK_HEALTH_URL
  if (override) return override === 'off' ? null : override
  if (typeof config?.stackHealthUrl === 'string' && config.stackHealthUrl) {
    return config.stackHealthUrl
  }
  if (typeof config?.publicHttpUrl === 'string' && config.publicHttpUrl) {
    try {
      const parsed = new URL(config.publicHttpUrl)
      const port = Number(config.stackHealthPort) || 8768
      return `${parsed.protocol}//${parsed.hostname}:${port}/health`
    } catch {}
  }
  return null
}

async function fetchStackHealth(config) {
  const url = stackHealthUrl(config)
  if (!url) return null
  const response = await fetch(url, { signal: AbortSignal.timeout(1200) })
  if (!response.ok) throw new Error('HTTP ' + response.status)
  return await response.json()
}

async function postDevice(patch) {
  const config = readJson(configFile()) || {}
  const port = Number(config?.boardPort) || 8791
  const token = typeof config?.boardToken === 'string' ? config.boardToken : ''
  if (!token) throw new Error('网关配置缺少令牌')
  const response = await fetch(`http://127.0.0.1:${port}/admin/device`, {
    method: 'POST',
    headers: { 'x-token': token, 'content-type': 'application/json' },
    body: JSON.stringify(patch),
    signal: AbortSignal.timeout(7000),
  })
  const text = await response.text()
  let data = null
  try {
    data = JSON.parse(text)
  } catch {}
  if (!response.ok || !data || data.ok === false || data.error) {
    throw new Error(data?.error || 'HTTP ' + response.status)
  }
  return data
}

async function snapshot(options = {}) {
  const config = readJson(configFile()) || {}
  const fileEnabled = readControl()
  const stack = readStackChan()
  const remote = readRemoteState()
  const projected = projectRole(config, stack)
  let gateway = null
  let stackHealth = null
  let stackHealthError = null
  if (fileEnabled) {
    try {
      gateway = await fetchGateway(config)
    } catch {}
  }
  if (options.stackHealth) {
    try {
      stackHealth = await fetchStackHealth(config)
    } catch (error) {
      stackHealthError = String(error?.message || error)
    }
  }
  const gatewayUp = !!gateway
  const gatewayEnabled = gateway ? gateway.board?.enabled !== false : true
  const enabled = fileEnabled && gatewayEnabled
  const online = !!(gateway?.board?.online)
  const orch = gateway?.board?.orch || 'idle'
  let stateKey = 'off'
  if (fileEnabled && !gatewayUp) stateKey = 'gateway-off'
  else if (enabled && !online) stateKey = 'offline'
  else if (enabled && gateway?.board?.speaking) stateKey = 'speaking'
  else if (enabled && orch === 'thinking') stateKey = 'thinking'
  else if (enabled && (gateway?.board?.listening || orch === 'listening')) stateKey = 'listening'
  else if (enabled) stateKey = 'online'
  return {
    fileEnabled,
    enabled,
    gatewayUp,
    online,
    stateKey,
    projected,
    stack,
    remote,
    device: gateway?.device || null,
    deviceError: gateway?.deviceError || null,
    stackHealth,
    stackHealthError,
  }
}

function formatStrip(state, zh) {
  const role = state.projected.role || (zh ? '未绑定' : 'unbound')
  if (!state.fileEnabled) return zh ? '2.16：关' : '2.16: off'
  if (!state.gatewayUp) {
    return zh ? `2.16：${role} · 网关未开` : `2.16: ${role} · gateway off`
  }
  if (!state.enabled) return zh ? '2.16：关' : '2.16: off'
  const zhState = {
    speaking: '在说',
    thinking: '在想',
    listening: '在听',
    offline: '离线',
    online: '在线',
    idle: '在线',
    off: '关',
    'gateway-off': '网关未开',
  }[state.stateKey] || '在线'
  const enState = {
    speaking: 'speaking',
    thinking: 'thinking',
    listening: 'listening',
    offline: 'offline',
    online: 'online',
    idle: 'online',
    off: 'off',
    'gateway-off': 'gateway off',
  }[state.stateKey] || 'online'
  return zh ? `2.16：${role} · ${zhState}` : `2.16: ${role} · ${enState}`
}

function panelData(state, zh) {
  const role = state.projected.role
  const source = state.projected.source
  const roleLabel = role || (zh ? '未绑定' : 'unbound')
  let boardStatus
  let boardState
  if (!state.fileEnabled) {
    boardStatus = zh ? '关' : 'Off'
    boardState = zh ? '已关闭，网关会断开板子' : 'Off; the gateway disconnects the board'
  } else if (!state.gatewayUp) {
    boardStatus = zh ? '开 · 网关未开' : 'On · gateway off'
    boardState = zh ? 'voice-terminal 没在运行' : 'voice-terminal is not running'
  } else if (!state.online) {
    boardStatus = zh ? '开 · 板子离线' : 'On · board offline'
    boardState = zh ? '等它重连，或按一下 BOOT' : 'Waiting for reconnect, or press BOOT'
  } else {
    const text = {
      speaking: '在说',
      thinking: '在想',
      listening: '在听',
      online: '空闲在线',
      idle: '空闲在线',
      offline: '离线',
    }[state.stateKey] || '在线'
    boardStatus = zh ? '开 · 在线' : 'On · online'
    boardState = zh ? text : state.stateKey || 'online'
  }
  const stack = state.stack
  let stackStatus
  if (!stack.found) stackStatus = zh ? '未上报' : 'Unavailable'
  else if (!stack.enabled) stackStatus = zh ? '关' : 'Off'
  else if (stack.role) stackStatus = zh ? `开 · ${stack.role}` : `On · ${stack.role}`
  else if (stack.sessionId) stackStatus = zh ? '开 · 其他对话' : 'On · other chat'
  else stackStatus = zh ? '开（无会话）' : 'On (no session)'
  let stackChatText
  if (!stack.found) stackChatText = zh ? '未上报' : 'Unavailable'
  else if (!stack.enabled) stackChatText = '—'
  else if (!stack.sessionId) stackChatText = zh ? '无会话' : 'No chat'
  else if (stack.role) {
    stackChatText = zh ? `角色对话（${stack.role}）` : `Role chat (${stack.role})`
  } else stackChatText = zh ? '普通对话' : 'Normal chat'
  let stackVoiceText = '—'
  let stackHandsFreeText = '—'
  if (state.stackHealth?.ok) {
    stackVoiceText = state.stackHealth.busy
      ? zh
        ? '在说'
        : 'speaking'
      : zh
        ? '在线'
        : 'online'
    const handsFree = state.stackHealth.hands_free
    const status = typeof handsFree?.status === 'string' ? handsFree.status : ''
    const map = {
      off: zh ? '关' : 'Off',
      stopped: zh ? '关' : 'Off',
      armed: zh ? '待命' : 'Armed',
      'waiting-role': zh ? '等角色' : 'Waiting',
      listening: zh ? '在听' : 'Listening',
      recognizing: zh ? '识别中' : 'Recognizing',
      thinking: zh ? '在想' : 'Thinking',
    }
    stackHandsFreeText =
      map[status] || (status ? status : zh ? '关' : 'Off')
  } else if (state.stackHealthError) {
    stackVoiceText = zh ? '未运行' : 'Down'
  }

  const device = state.device
  const battery = device?.battery
  let batteryText = '—'
  if (battery && typeof battery.level === 'number') {
    batteryText = `${battery.level}%${battery.charging ? (zh ? ' · 充电中' : ' · charging') : ''}`
    if (!state.online) batteryText += zh ? '（上次）' : ' (last)'
  } else if (state.online) {
    batteryText = zh ? '读取中…' : 'reading…'
  }
  const network = device?.network
  let networkText = '—'
  if (network) {
    const signalMap = { strong: zh ? '强' : 'strong', medium: zh ? '中' : 'medium', weak: zh ? '弱' : 'weak' }
    const signal = signalMap[network.signal] || network.signal || ''
    networkText = `${network.type || 'wifi'}${signal ? ' · ' + signal : ''}`
    if (!state.online) networkText += zh ? '（上次）' : ' (last)'
  } else if (state.online) {
    networkText = zh ? '读取中…' : 'reading…'
  }
  const volumeText = typeof device?.audio_speaker?.volume === 'number'
    ? String(device.audio_speaker.volume)
    : state.online ? (zh ? '读取中…' : 'reading…') : '—'
  const brightnessText = typeof device?.screen?.brightness === 'number'
    ? String(device.screen.brightness)
    : state.online ? (zh ? '读取中…' : 'reading…') : '—'

  let note
  let tone
  if (!state.fileEnabled) {
    note = zh
      ? '2.16 已关闭：网关会拒绝板子连接。重新打开后按一下 BOOT，或等它自动重连。'
      : '2.16 is off; the gateway rejects the board. Turn it on, then press BOOT or wait for reconnect.'
    tone = 'warn'
  } else if (!state.gatewayUp) {
    note = zh
      ? '2.16 网关没在运行；开关不会自动启动它。'
      : 'The 2.16 gateway is not running; the switch does not start it.'
    tone = 'warn'
  } else {
    note = zh
      ? '2.16 和 StackChan 的开关互相独立；角色对话里下一句语音跟着换，普通话题不接、不会回退到默认角色。只切页面没发消息时，发一句或点「对齐当前对话」。'
      : 'The 2.16 and StackChan switches are independent. Role chats follow the next voice turn; ordinary chats are not routed and do not fall back to a default role. After switching pages, send a message or tap “Use current chat”.'
    tone = state.online ? 'good' : 'info'
  }

  let remoteNote
  let remoteTone
  if (state.remote?.enabled) {
    if (!state.fileEnabled || !state.gatewayUp || !state.online) {
      remoteNote = zh
        ? '2.16 遥控开着，但 2.16 现在不可用；StackChan 仍然保持静音。等 2.16 上线，或关掉这个遥控开关让 StackChan 恢复。'
        : 'Remote mode is on but the 2.16 is unavailable; StackChan stays muted. Bring the 2.16 online or turn remote mode off to restore it.'
      remoteTone = 'warn'
    } else {
      const photoZh = state.remote.photoAllowed
        ? '拍照小开关已开：只有用户明确说“拍一张 / 看看这个”时才拍，不许自己主动拍。'
        : '拍照小开关关着；要拍先打开它。'
      const photoEn = state.remote.photoAllowed
        ? 'Photo capture is on: only take a picture when the user explicitly asks, never on your own.'
        : 'Photo capture is off; turn on its small switch before taking a picture.'
      remoteNote = zh
        ? `2.16 遥控：StackChan 全程静音，只在 2.16 语音那一轮放开身体动作。明确叫它转头、换表情、亮灯会照做，也允许它偶尔自己轻轻动一下。${photoZh}`
        : `2.16 remote mode: StackChan stays silent; its body is available only during a 2.16 voice turn. Explicit head, face, and LED requests work, and occasional small self-initiated motions are allowed. ${photoEn}`
      remoteTone = 'info'
    }
  } else {
    remoteNote = zh
      ? '2.16 遥控默认关。打开后 StackChan 静音、只做身体动作；拍照也随遥控关闭，要用再单独打开。关掉遥控后恢复它自己的语音。'
      : '2.16 remote mode is off by default. When on, StackChan is silent and body-only; photo capture also follows off and must be enabled separately. Turn remote mode off to restore its own voice.'
    remoteTone = 'info'
  }

  return {
    toggleLabel: state.fileEnabled
      ? zh
        ? '关闭 2.16'
        : 'Turn off 2.16'
      : zh
        ? '打开 2.16'
        : 'Turn on 2.16',
    boardStatus,
    boardRole: state.fileEnabled
      ? role
        ? zh
          ? `${role}（${source}）`
          : `${role} (${source === '跟随当前对话' ? 'follows chat' : 'fixed'})`
        : zh
          ? '普通话题（不接）'
          : 'Normal chat (not routed)'
      : zh
        ? `关（${roleLabel}）`
        : `Off (${roleLabel})`,
    boardState,
    stackStatus,
    stackChatText,
    stackVoiceText,
    stackHandsFreeText,
    stackToggleLabel: stack.enabled
      ? zh
        ? '关闭机器人接管'
        : 'Turn off takeover'
      : zh
        ? '打开机器人接管'
        : 'Turn on takeover',
    batteryText,
    networkText,
    volumeText,
    brightnessText,
    remoteStatus: remoteStatusText(state, zh),
    remoteToggleLabel: state.remote?.enabled
      ? zh
        ? '关闭 2.16 遥控 StackChan'
        : 'Turn off 2.16 remote control'
      : zh
        ? '开启 2.16 遥控 StackChan'
        : 'Turn on 2.16 remote control',
    remotePhotoStatus: remotePhotoStatusText(state, zh),
    remotePhotoToggleLabel: state.remote?.photoAllowed
      ? zh
        ? '关闭 2.16 拍照'
        : 'Turn off 2.16 photo'
      : zh
        ? '开启 2.16 拍照'
        : 'Turn on 2.16 photo',
    remoteNote,
    remoteTone,
    note,
    tone,
  }
}

function panelView(zh) {
  return {
    v: 1,
    type: 'stack',
    title: zh ? '设备' : 'Devices',
    children: [
      { type: 'text', text: zh ? '2.16 随身语音板' : '2.16 board', tone: 'muted' },
      {
        type: 'keyValue',
        items: [
          { label: zh ? '随身 2.16' : '2.16 board', value: { $: 'data.boardStatus' } },
          { label: zh ? '2.16 将接' : '2.16 next role', value: { $: 'data.boardRole' } },
          { label: zh ? '2.16 状态' : '2.16 state', value: { $: 'data.boardState' } },
          { label: zh ? '电量' : 'Battery', value: { $: 'data.batteryText' } },
          { label: zh ? '网络' : 'Network', value: { $: 'data.networkText' } },
          { label: zh ? '音量' : 'Volume', value: { $: 'data.volumeText' } },
          { label: zh ? '亮度' : 'Brightness', value: { $: 'data.brightnessText' } },
        ],
      },
      {
        type: 'actions',
        items: [{ label: { $: 'data.toggleLabel' }, action: 'toggle', style: 'primary' }],
      },
      {
        type: 'actions',
        items: [
          { label: zh ? '音量 −10' : 'Vol −10', action: 'volume_down' },
          { label: zh ? '音量 +10' : 'Vol +10', action: 'volume_up' },
          { label: zh ? '亮度 −10' : 'Bri −10', action: 'brightness_down' },
          { label: zh ? '亮度 +10' : 'Bri +10', action: 'brightness_up' },
        ],
      },
      { type: 'text', text: zh ? '桌上 StackChan' : 'StackChan', tone: 'muted' },
      {
        type: 'keyValue',
        items: [
          { label: zh ? '机器人接管' : 'Takeover', value: { $: 'data.stackStatus' } },
          { label: zh ? '2.16 遥控' : '2.16 remote', value: { $: 'data.remoteStatus' } },
          { label: zh ? '2.16 拍照' : '2.16 photo', value: { $: 'data.remotePhotoStatus' } },
          { label: zh ? '当前会话' : 'Current chat', value: { $: 'data.stackChatText' } },
          { label: zh ? '语音服务' : 'Voice service', value: { $: 'data.stackVoiceText' } },
          { label: zh ? '主动听' : 'Hands-free', value: { $: 'data.stackHandsFreeText' } },
        ],
      },
      {
        type: 'actions',
        items: [
          {
            label: { $: 'data.stackToggleLabel' },
            action: 'toggle_stack',
          },
          { label: zh ? '对齐当前对话' : 'Use current chat', action: 'bind_stack' },
        ],
      },
      {
        type: 'actions',
        items: [{ label: { $: 'data.remoteToggleLabel' }, action: 'toggle_remote' }],
      },
      {
        type: 'actions',
        items: [{ label: { $: 'data.remotePhotoToggleLabel' }, action: 'toggle_remote_photo' }],
      },
      { type: 'callout', text: { $: 'data.note' }, tone: { $: 'data.tone' } },
      { type: 'callout', text: { $: 'data.remoteNote' }, tone: { $: 'data.remoteTone' } },
    ],
  }
}

function toggle(source) {
  const next = !readControl()
  writeControl(next)
  log({ event: 'toggle', source, enabled: next })
  return next
}

function toastFor(enabled, zh) {
  if (zh) return enabled ? '2.16 语音板：已打开' : '2.16 语音板：已关闭'
  return enabled ? '2.16 voice board: on' : '2.16 voice board: off'
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function deviceAction(kind, delta, zh) {
  return {
    pending: { label: zh ? '正在调节…' : 'Adjusting…', timeoutMs: 9000 },
    result: async () => {
      try {
        const state = await snapshot()
        const device = state.device
        const current =
          kind === 'volume' ? device?.audio_speaker?.volume : device?.screen?.brightness
        if (typeof current !== 'number') throw new Error('没有当前值')
        const value = Math.max(0, Math.min(100, Math.round(current + delta)))
        await postDevice({ [kind]: value })
        log({ event: 'device-adjust', kind, value, ok: true })
        return {
          toast: zh
            ? `已设${kind === 'volume' ? '音量' : '亮度'} ${value}`
            : `${kind} set to ${value}`,
        }
      } catch (error) {
        log({ event: 'device-adjust-failed', kind, error: String(error?.message || error) })
        return {
          toast: zh ? '调不了：板子没在线或没回应' : 'Cannot adjust: board offline or no reply',
        }
      }
    },
  }
}

export function apply(ctx) {
  ctx.inject(['dshGo'], (dctx) => {
    log({
      event: 'plugin-loaded',
      version: PLUGIN_VERSION,
      remoteEnabled: readRemoteState().enabled,
    })

    dctx.dshGo.on('toggle-voiceboard', (scope, event) => {
      const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
      try {
        return { toast: toastFor(toggle('capsule'), zh) }
      } catch (error) {
        log({ event: 'toggle-failed', error: String(error?.message ?? error) })
        return { toast: zh ? '切换失败，请再试一次' : 'Toggle failed; try again' }
      }
    })

    dctx.dshGo.strip('voiceboard-status', (scope, emit, caps) => {
      const zh = !String(caps?.locale ?? '').toLowerCase().startsWith('en')
      let alive = true
      let busy = false
      const tick = async () => {
        if (busy) return
        busy = true
        try {
          const state = await snapshot()
          if (!alive) return
          emit({ text: formatStrip(state, zh), icon: 'speaker' })
        } catch {
          if (alive) emit({ text: zh ? '2.16：状态未知' : '2.16: unknown', icon: 'speaker' })
        } finally {
          busy = false
        }
      }
      tick()
      const timer = setInterval(tick, 1500)
      timer.unref?.()
      return () => {
        alive = false
        clearInterval(timer)
      }
    })

    dctx.dshGo.panel('voice-board', {
      view: (scope, caps) => panelView(!String(caps?.locale ?? '').toLowerCase().startsWith('en')),
      data: (scope, emit, caps) => {
        const zh = !String(caps?.locale ?? '').toLowerCase().startsWith('en')
        let alive = true
        let busy = false
        const tick = async () => {
          if (busy) return
          busy = true
          try {
            const state = await snapshot({ stackHealth: true })
            if (!alive) return
            emit(panelData(state, zh))
          } catch {
            if (alive) {
              emit({
                toggleLabel: zh ? '切换 2.16' : 'Toggle 2.16',
                boardStatus: zh ? '未知' : 'Unknown',
                boardRole: zh ? '—' : '—',
                boardState: zh ? '读不到状态' : 'Status unavailable',
                stackStatus: zh ? '—' : '—',
                stackChatText: '—',
                stackVoiceText: '—',
                stackHandsFreeText: '—',
                stackToggleLabel: zh ? '切换机器人接管' : 'Toggle takeover',
                remoteStatus: zh ? '—' : '—',
                remoteToggleLabel: zh ? '切换 2.16 遥控' : 'Toggle 2.16 remote',
                remotePhotoStatus: zh ? '—' : '—',
                remotePhotoToggleLabel: zh ? '切换 2.16 拍照' : 'Toggle 2.16 photo',
                remoteNote: zh ? '暂时读不到遥控状态。' : 'Cannot read remote status.',
                remoteTone: 'warn',
                batteryText: zh ? '—' : '—',
                networkText: zh ? '—' : '—',
                volumeText: zh ? '—' : '—',
                brightnessText: zh ? '—' : '—',
                note: zh ? '暂时读不到语音板状态。' : 'Cannot read the voice board state.',
                tone: 'warn',
              })
            }
          } finally {
            busy = false
          }
        }
        tick()
        const timer = setInterval(tick, 1500)
        timer.unref?.()
        return () => {
          alive = false
          clearInterval(timer)
        }
      },
      actions: {
        toggle: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          try {
            return { toast: toastFor(toggle('panel'), zh), refresh: true }
          } catch (error) {
            log({ event: 'panel-toggle-failed', error: String(error?.message ?? error) })
            return { toast: zh ? '切换失败，请再试一次' : 'Toggle failed; try again' }
          }
        },
        toggle_stack: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          let desired = false
          try {
            desired = !readStackChan().enabled
            writeStackControl({ action: 'setEnabled', enabled: desired })
            log({ event: 'stack-toggle-requested', enabled: desired })
          } catch (error) {
            log({ event: 'stack-toggle-request-failed', error: String(error?.message ?? error) })
            return {
              toast: zh ? '切换请求发不出去，请再试一次' : 'Could not send the switch request',
            }
          }
          return {
            pending: {
              label: zh ? '正在切换…' : 'Switching…',
              timeoutMs: 5000,
            },
            result: async () => {
              const started = Date.now()
              while (Date.now() - started < 2000) {
                await sleep(120)
                const stack = readStackChan()
                if (stack.enabled === desired) {
                  log({ event: 'stack-toggle-observed', enabled: desired })
                  return {
                    toast: zh
                      ? desired
                        ? '机器人接管：已打开'
                        : '机器人接管：已关闭'
                      : desired
                        ? 'Robot takeover: on'
                        : 'Robot takeover: off',
                  }
                }
              }
              log({ event: 'stack-toggle-timeout', enabled: desired })
              return {
                toast: zh
                  ? '已发出切换请求，稍等状态刷新'
                  : 'Request sent; waiting for the state to refresh',
              }
            },
          }
        },
        toggle_remote: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          try {
            const result = toggleRemoteFromUi(scope, 'panel')
            log({ event: 'remote-toggle-requested', enabled: result.enabled })
            return {
              toast: zh
                ? result.enabled
                  ? '2.16 遥控 StackChan：已打开'
                  : '2.16 遥控 StackChan：已关闭'
                : result.enabled
                  ? '2.16 remote control: on'
                  : '2.16 remote control: off',
              refresh: true,
            }
          } catch (error) {
            log({ event: 'remote-toggle-request-failed', error: String(error?.message ?? error) })
            return {
              toast: zh ? '切换失败，请再试一次' : 'Toggle failed; try again',
            }
          }
        },
        toggle_remote_photo: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          try {
            const result = toggleRemotePhotoFromUi(scope, 'panel')
            log({ event: 'remote-photo-toggle-requested', enabled: result.photoAllowed })
            return {
              toast: zh
                ? result.photoAllowed
                  ? '2.16 拍照：已打开（只按明确要求拍）'
                  : '2.16 拍照：已关闭'
                : result.photoAllowed
                  ? '2.16 photo: on (explicit requests only)'
                  : '2.16 photo: off',
              refresh: true,
            }
          } catch (error) {
            const remoteOff = /remote mode is off/i.test(String(error?.message ?? error))
            log({
              event: 'remote-photo-toggle-request-failed',
              error: String(error?.message ?? error),
            })
            return {
              toast: zh
                ? remoteOff
                  ? '先打开 2.16 遥控 StackChan，再开拍照'
                  : '切换失败，请再试一次'
                : remoteOff
                  ? 'Turn on 2.16 remote control first'
                  : 'Toggle failed; try again',
            }
          }
        },
        bind_stack: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          const sessionId =
            typeof scope?.sessionId === 'string' && scope.sessionId ? scope.sessionId : null
          if (!sessionId) {
            return {
              toast: zh ? '还没有会话，先发一句再对齐' : 'No chat yet; send a message first',
            }
          }
          try {
            writeStackControl({ action: 'bindSession', sessionId })
            log({ event: 'stack-bind-requested', sessionId })
            return {
              toast: zh ? '已请求对齐当前对话' : 'Current chat requested',
              refresh: true,
            }
          } catch (error) {
            log({ event: 'stack-bind-request-failed', error: String(error?.message ?? error) })
            return {
              toast: zh ? '对齐请求发不出去，请再试一次' : 'Could not send the sync request',
            }
          }
        },
        volume_down: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          return deviceAction('volume', -10, zh)
        },
        volume_up: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          return deviceAction('volume', 10, zh)
        },
        brightness_down: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          return deviceAction('brightness', -10, zh)
        },
        brightness_up: (scope, event) => {
          const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
          return deviceAction('brightness', 10, zh)
        },
      },
    })
  })
}

export const __test = {
  snapshot,
  formatStrip,
  panelData,
  panelView,
  readControl,
  writeControl,
  readStackChan,
  writeStackControl,
  stackHealthUrl,
  fetchStackHealth,
  projectRole,
  readRemoteState,
  remoteStatusText,
  remotePhotoStatusText,
}
