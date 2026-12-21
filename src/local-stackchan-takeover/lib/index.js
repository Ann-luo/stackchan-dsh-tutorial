import {
  appendFileSync,
  chmodSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'local-stackchan-takeover'

const STATE_FILE =
  process.env.STACKCHAN_TAKEOVER_STATE ||
  '/root/workspace/tools/stackchan-mcp/voice_state.json'
const POLICY_FILE =
  process.env.STACKCHAN_TAKEOVER_POLICY ||
  '/root/workspace/tools/stackchan-mcp/takeover_policy.json'
const LOG_FILE =
  process.env.STACKCHAN_TAKEOVER_LOG ||
  '/root/workspace/tools/stackchan-mcp/logs/takeover.log'
const CONTROL_FILE =
  process.env.STACKCHAN_TAKEOVER_CONTROL ||
  '/root/workspace/tools/stackchan-mcp/takeover_control.json'
const REMOTE_CONTROL_FILE =
  process.env.STACKCHAN_REMOTE_CONTROL ||
  '/root/workspace/tools/stackchan-mcp/remote_control.json'
const REMOTE_LEASE_FILE =
  process.env.STACKCHAN_REMOTE_LEASE ||
  '/root/workspace/tools/stackchan-mcp/remote_lease.json'
const STACKCHAN_PREFIX = 'mcp__stackchan__'
const REMOTE_FORBIDDEN_TOOLS = new Set(['speak', 'hands_free', 'say', 'listen'])
let PLUGIN_VERSION = 'unknown'
try {
  const pkg = JSON.parse(
    readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'package.json'), 'utf8'),
  )
  if (typeof pkg?.version === 'string' && pkg.version.trim()) {
    PLUGIN_VERSION = pkg.version.trim()
  }
} catch {}

const DEFAULT_POLICY = {
  workspaces: {
    '/workspace/role-a': { role: '角色A' },
    '/workspace/role-b': { role: '角色B' },
    '/workspace/role-c': { role: '角色C' },
  },
  allowedTools: [
    'load_tools',
    'speak',
    'hands_free',
    'take_photo',
    'move_head',
    'get_head_angles',
    'set_avatar',
    'set_mouth',
    'set_mouth_sequence',
    'set_blink',
    'set_led',
    'set_leds',
    'set_all_leds',
    'clear_leds',
    'get_status',
    'get_device_info',
    'get_touch_state',
    'get_off_timeout',
  ],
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
}

let engineCtx = null
let resolvingSessionId = null
let logModeChecked = false
let controlTimer = null
let lastControlId = null

const runtime = {
  enabled: true,
  sessionId: null,
  workspace: null,
  role: null,
}
const listeners = new Set()

function log(entry) {
  try {
    const dir = dirname(LOG_FILE)
    if (dir) mkdirSync(dir, { recursive: true })
    appendFileSync(LOG_FILE, JSON.stringify({ at: new Date().toISOString(), ...entry }) + '\n')
    if (!logModeChecked) {
      logModeChecked = true
      try {
        chmodSync(LOG_FILE, 0o600)
      } catch {}
    }
  } catch {}
}

function readJson(path) {
  try {
    if (!existsSync(path)) return null
    const raw = readFileSync(path, 'utf8')
    if (!raw.trim()) return null
    return JSON.parse(raw)
  } catch {
    return null
  }
}

function loadPolicy() {
  const raw = readJson(POLICY_FILE)
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return DEFAULT_POLICY
  const workspaces = {}
  if (raw.workspaces && typeof raw.workspaces === 'object' && !Array.isArray(raw.workspaces)) {
    for (const [workspace, value] of Object.entries(raw.workspaces)) {
      if (typeof workspace !== 'string' || !workspace.startsWith('/')) continue
      if (!value || typeof value !== 'object') continue
      workspaces[workspace] = {
        role: typeof value.role === 'string' ? value.role : null,
      }
    }
  }
  if (Object.keys(workspaces).length === 0) return DEFAULT_POLICY
  const allowedTools = Array.isArray(raw.allowedTools)
    ? raw.allowedTools.filter((tool) => typeof tool === 'string' && tool.length > 0)
    : []
  const remoteAllowedTools = Array.isArray(raw.remoteAllowedTools)
    ? raw.remoteAllowedTools.filter((tool) => typeof tool === 'string' && tool.length > 0)
    : DEFAULT_POLICY.remoteAllowedTools
  return { workspaces, allowedTools, remoteAllowedTools }
}

function readStoredState() {
  const raw = readJson(STATE_FILE)
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  return {
    enabled: raw.enabled === true,
    sessionId:
      typeof raw.sessionId === 'string' && raw.sessionId.trim() ? raw.sessionId.trim() : null,
    workspace: typeof raw.workspace === 'string' ? raw.workspace : null,
    role: typeof raw.role === 'string' ? raw.role : null,
  }
}

function atomicWriteJson(path, payload) {
  const dir = dirname(path)
  if (dir) mkdirSync(dir, { recursive: true })
  const temp = path + '.tmp-' + process.pid + '-' + Date.now()
  writeFileSync(temp, JSON.stringify(payload, null, 2) + '\n', { mode: 0o600 })
  try {
    chmodSync(temp, 0o600)
  } catch {}
  renameSync(temp, path)
}

function newRemoteModeId() {
  return `remote-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

function readRemoteControlState() {
  const raw = readJson(REMOTE_CONTROL_FILE)
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { enabled: false, modeId: null, photoAllowed: false, updatedAt: 0 }
  }
  return {
    enabled: raw.enabled === true,
    modeId:
      typeof raw.modeId === 'string' && raw.modeId.trim() ? raw.modeId.trim() : null,
    photoAllowed: raw.photoAllowed === true,
    updatedAt: Number.isFinite(raw.updatedAt) ? Number(raw.updatedAt) : 0,
  }
}

function readRemoteLeaseState() {
  const raw = readJson(REMOTE_LEASE_FILE)
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return {
      enabled: false,
      modeId: null,
      sessionId: null,
      role: null,
      photoAllowed: false,
      turnId: null,
      issuedAt: 0,
      expiresAt: 0,
    }
  }
  return {
    enabled: raw.enabled === true,
    modeId:
      typeof raw.modeId === 'string' && raw.modeId.trim() ? raw.modeId.trim() : null,
    sessionId:
      typeof raw.sessionId === 'string' && raw.sessionId.trim()
        ? raw.sessionId.trim()
        : null,
    role: typeof raw.role === 'string' && raw.role ? raw.role : null,
    photoAllowed: raw.photoAllowed === true,
    turnId: typeof raw.turnId === 'string' && raw.turnId ? raw.turnId : null,
    issuedAt: Number.isFinite(raw.issuedAt) ? Number(raw.issuedAt) : 0,
    expiresAt: Number.isFinite(raw.expiresAt) ? Number(raw.expiresAt) : 0,
  }
}

function clearRemoteLease(reason = 'mode-change') {
  try {
    atomicWriteJson(REMOTE_LEASE_FILE, {
      enabled: false,
      clearedAt: Date.now(),
      reason: String(reason),
    })
  } catch (error) {
    log({
      event: 'remote-lease-clear-failed',
      reason: String(reason),
      error: String(error?.message ?? error),
    })
  }
}

function writeRemoteControlState(enabled) {
  const payload = {
    enabled: enabled === true,
    modeId: enabled === true ? newRemoteModeId() : null,
    photoAllowed: false,
    updatedAt: Date.now(),
    updatedBy: 'local-stackchan-takeover',
  }
  atomicWriteJson(REMOTE_CONTROL_FILE, payload)
  clearRemoteLease(payload.enabled ? 'mode-enabled' : 'mode-disabled')
  return payload
}

// Read-only snapshot for the unified device panel and tests. A lease is only
// valid for the mode that issued it and only while its expiry is in the future.
export function readRemoteUiState(now = Date.now()) {
  const mode = readRemoteControlState()
  const lease = readRemoteLeaseState()
  const leaseActive =
    mode.enabled === true &&
    lease.enabled === true &&
    !!mode.modeId &&
    lease.modeId === mode.modeId &&
    !!lease.sessionId &&
    lease.expiresAt > now
  return {
    enabled: mode.enabled === true,
    modeId: mode.modeId,
    photoAllowed: mode.photoAllowed === true,
    updatedAt: mode.updatedAt,
    leaseActive,
    leaseSessionId: leaseActive ? lease.sessionId : null,
    leaseRole: leaseActive ? lease.role : null,
    leaseExpiresAt: leaseActive ? lease.expiresAt : null,
  }
}

// The unified device panel calls this. The takeover plugin remains the single
// owner of remote_control.json; turning either way invalidates old leases.
export function toggleRemoteFromUi(scope, source = 'panel') {
  const next = !readRemoteControlState().enabled
  try {
    const payload = writeRemoteControlState(next)
    log({
      event: 'remote-toggle',
      source,
      enabled: payload.enabled,
      modeId: payload.modeId,
      sessionId: scopeSessionId(scope),
    })
    return { enabled: payload.enabled, modeId: payload.modeId }
  } catch (error) {
    log({
      event: 'remote-toggle-failed',
      source,
      enabled: next,
      error: String(error?.message ?? error),
    })
    throw error
  }
}

// Photo capture is a separate opt-in inside remote mode. Toggling it does not
// disturb the current turn lease, so it takes effect on the next guarded call.
export function toggleRemotePhotoFromUi(scope, source = 'panel') {
  const current = readRemoteControlState()
  if (!current.enabled || !current.modeId) {
    throw new Error('2.16 remote mode is off')
  }
  const payload = {
    enabled: true,
    modeId: current.modeId,
    photoAllowed: current.photoAllowed !== true,
    updatedAt: Date.now(),
    updatedBy: 'local-stackchan-takeover',
  }
  atomicWriteJson(REMOTE_CONTROL_FILE, payload)
  log({
    event: 'remote-photo-toggle',
    source,
    enabled: payload.photoAllowed,
    modeId: payload.modeId,
    sessionId: scopeSessionId(scope),
  })
  return { enabled: true, photoAllowed: payload.photoAllowed }
}

// The persisted state is shared with the unified device panel in
// local-voice-board. Refresh the in-memory enabled flag before we write the
// rest of the route so a toggle made from that panel is never overwritten.
function refreshEnabledFromStored() {
  const stored = readStoredState()
  if (stored && typeof stored.enabled === 'boolean') {
    runtime.enabled = stored.enabled
  }
}

function matchWorkspace(workspaces, cwd) {
  if (typeof cwd !== 'string' || !cwd.startsWith('/')) return null
  let found = null
  for (const [workspace, value] of Object.entries(workspaces)) {
    if (cwd !== workspace && !cwd.startsWith(workspace + '/')) continue
    if (!found || workspace.length > found.key.length) {
      found = { key: workspace, role: value?.role ?? null }
    }
  }
  return found
}

function roleForCwd(cwd) {
  return matchWorkspace(loadPolicy().workspaces, cwd)?.role ?? null
}

function syncWorkspace(sessionId, cwd) {
  refreshEnabledFromStored()
  if (!sessionId || runtime.sessionId !== sessionId) return
  if (typeof cwd !== 'string' || !cwd.startsWith('/')) return
  const role = roleForCwd(cwd)
  if (runtime.workspace === cwd && runtime.role === role) return
  runtime.workspace = cwd
  runtime.role = role
  persistState()
  broadcast()
}

function persistState() {
  try {
    const dir = dirname(STATE_FILE)
    if (dir) mkdirSync(dir, { recursive: true })
    const payload = {
      enabled: runtime.enabled === true,
      sessionId: runtime.sessionId || null,
      workspace: runtime.workspace || null,
      role: runtime.role || null,
      updatedAt: Date.now(),
    }
    const temp = STATE_FILE + '.tmp-' + process.pid + '-' + Date.now()
    writeFileSync(temp, JSON.stringify(payload, null, 2) + '\n', { mode: 0o600 })
    try {
      chmodSync(temp, 0o600)
    } catch {}
    renameSync(temp, STATE_FILE)
  } catch (error) {
    log({ event: 'state-write-failed', error: String(error?.message ?? error) })
  }
}

function formatStatus(zh) {
  refreshEnabledFromStored()
  if (!runtime.enabled) return zh ? '机器人接管：关' : 'Takeover: off'
  if (!runtime.sessionId) return zh ? '机器人接管：开（无会话）' : 'Takeover: on (no chat)'
  if (runtime.role) {
    return zh ? `机器人接管：开 · ${runtime.role}` : `Takeover: on · ${runtime.role}`
  }
  if (runtime.workspace) return zh ? '机器人接管：开（普通对话）' : 'Takeover: on (other)'
  return zh ? '机器人接管：开（识别中）' : 'Takeover: on (checking)'
}

function broadcast() {
  for (const listener of [...listeners]) {
    try {
      listener()
    } catch {}
  }
}

function clearUnboundSession() {
  // A brand-new chat has no sessionId until the first message is sent.
  // Do not keep routing the robot to the previously open role while the
  // user is sitting in that new, not-yet-created conversation.
  if (
    runtime.sessionId === null &&
    runtime.workspace === null &&
    runtime.role === null
  ) {
    return
  }
  refreshEnabledFromStored()
  runtime.sessionId = null
  runtime.workspace = null
  runtime.role = null
  persistState()
  broadcast()
  log({ event: 'session-cleared', reason: 'no-session-scope' })
}

function applyControlRequest(entry) {
  if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return
  const requestId = typeof entry.requestId === 'string' ? entry.requestId : ''
  if (!requestId || requestId === lastControlId) return
  lastControlId = requestId
  if (entry.action === 'setEnabled' && typeof entry.enabled === 'boolean') {
    runtime.enabled = entry.enabled
    persistState()
    broadcast()
    log({
      event: 'control-set-enabled',
      enabled: runtime.enabled,
      requestId,
    })
    return
  }
  if (
    entry.action === 'bindSession' &&
    typeof entry.sessionId === 'string' &&
    entry.sessionId.trim()
  ) {
    const sessionId = entry.sessionId.trim()
    observeSession(sessionId)
    log({ event: 'control-bind-session', sessionId, requestId })
    return
  }
  log({ event: 'control-ignored', action: entry.action, requestId })
}

function startControlWatcher(ctx) {
  const stop = () => {
    if (controlTimer) {
      clearInterval(controlTimer)
      controlTimer = null
    }
  }
  const poll = () => {
    const entry = readJson(CONTROL_FILE)
    if (!entry) return
    applyControlRequest(entry)
  }
  // A request left over from before the engine restart must not replay. The
  // voice-board plugin writes a fresh requestId for each user action.
  const existing = readJson(CONTROL_FILE)
  if (existing && typeof existing === 'object' && typeof existing.requestId === 'string') {
    lastControlId = existing.requestId
    log({ event: 'control-stale-ignored', requestId: lastControlId })
  }
  controlTimer = setInterval(poll, 250)
  controlTimer.unref?.()
  try {
    ctx.effect?.(() => () => stop(), 'stackchan-takeover: control watcher')
  } catch {}
}

function getController() {
  try {
    return engineCtx?.get?.('sessionController') ?? engineCtx?.sessionController
  } catch {
    return undefined
  }
}

async function resolveSession(sessionId) {
  if (!sessionId || resolvingSessionId === sessionId) return
  resolvingSessionId = sessionId
  try {
    const controller = getController()
    if (!controller || typeof controller.list !== 'function') {
      log({ event: 'session-resolve-unavailable', sessionId })
      return
    }
    const value = await controller.list({}, AbortSignal.timeout(5000))
    const items = Array.isArray(value?.items) ? value.items : []
    const row = items.find(
      (item) => item?.sessionId === sessionId || item?.id === sessionId,
    )
    if (runtime.sessionId !== sessionId) return
    const cwd =
      typeof row?.cwd === 'string'
        ? row.cwd
        : typeof row?.header?.cwd === 'string'
          ? row.header.cwd
          : null
    if (!cwd && runtime.workspace) {
      // The session list can lag behind a user-message event that already
      // carried the session cwd. Do not erase a known takeover route.
      log({
        event: 'session-resolve-kept',
        sessionId,
        workspace: runtime.workspace,
        role: runtime.role,
      })
      return
    }
    runtime.workspace = cwd
    runtime.role = cwd ? matchWorkspace(loadPolicy().workspaces, cwd)?.role ?? null : null
    persistState()
    broadcast()
    log({
      event: 'session-resolved',
      sessionId,
      workspace: runtime.workspace,
      role: runtime.role,
    })
  } catch (error) {
    log({
      event: 'session-resolve-failed',
      sessionId,
      error: String(error?.message ?? error),
    })
  } finally {
    if (resolvingSessionId === sessionId) resolvingSessionId = null
  }
}

function observeSession(sessionId) {
  if (typeof sessionId !== 'string' || !sessionId.trim()) return
  refreshEnabledFromStored()
  if (runtime.sessionId !== sessionId) {
    runtime.sessionId = sessionId
    runtime.workspace = null
    runtime.role = null
    persistState()
    broadcast()
    log({ event: 'session-changed', sessionId, enabled: runtime.enabled })
  }
  if (!runtime.role && !runtime.workspace && resolvingSessionId !== sessionId) {
    resolveSession(sessionId)
  }
}

function scopeSessionId(scope) {
  return typeof scope?.sessionId === 'string' && scope.sessionId ? scope.sessionId : null
}

// Read-only snapshot for the unified device panel. It deliberately does not
// observe or clear a session: panel polling must never change robot routing.
export function readTakeoverUiState() {
  const stored = readStoredState()
  const source = stored || runtime
  return {
    enabled: source.enabled === true,
    sessionId: source.sessionId || null,
    workspace: source.workspace || null,
    role: source.role || null,
  }
}

// User-initiated toggle from the unified device panel. The takeover plugin
// remains the only owner of runtime state, taking the exact same path as its
// own capsule toggle.
export function toggleTakeoverFromUi(scope, source = 'panel') {
  const sessionId = scopeSessionId(scope)
  refreshEnabledFromStored()
  if (sessionId) observeSession(sessionId)
  runtime.enabled = !runtime.enabled
  persistState()
  broadcast()
  log({
    event: 'toggle',
    source,
    enabled: runtime.enabled,
    sessionId: runtime.sessionId,
    role: runtime.role,
  })
  return { enabled: runtime.enabled }
}

// User-initiated "align current chat" from the unified device panel. This is
// the same sync the StackChan status strip does when tapped.
export function syncTakeoverFromUi(scope, source = 'panel') {
  const sessionId = scopeSessionId(scope)
  refreshEnabledFromStored()
  if (sessionId) {
    observeSession(sessionId)
    log({ event: 'panel-sync', source, sessionId })
    return { sessionId, enabled: runtime.enabled }
  }
  clearUnboundSession()
  log({ event: 'panel-sync-unbound', source })
  return { sessionId: null, enabled: runtime.enabled }
}

function sessionIdOf(session) {
  const id = session?.id ?? session?.sessionId
  return typeof id === 'string' && id ? id : null
}

export function evaluateStackchanToolCall({ name: toolName, cwd, sessionId, args }) {
  if (typeof toolName !== 'string' || !toolName.startsWith(STACKCHAN_PREFIX)) {
    return { applies: false }
  }
  if (typeof cwd !== 'string' || !cwd.startsWith('/')) {
    return { applies: false }
  }
  const policy = loadPolicy()
  const workspace = matchWorkspace(policy.workspaces, cwd)
  if (!workspace) return { applies: false }

  const tool = toolName.slice(STACKCHAN_PREFIX.length)
  const remoteMode = readRemoteControlState()
  if (remoteMode.enabled && remoteMode.modeId) {
    const lease = readRemoteLeaseState()
    const leaseActive =
      lease.enabled === true &&
      lease.modeId === remoteMode.modeId &&
      lease.sessionId === sessionId &&
      lease.expiresAt > Date.now() &&
      (!lease.role || lease.role === workspace.role)
    if (leaseActive) {
      if (!policy.remoteAllowedTools.includes(tool)) {
        return {
          applies: true,
          allowed: false,
          reason: `2.16 遥控模式下，工具 ${tool} 不开放（StackChan 本轮只做身体动作或按开关拍照）。`,
        }
      }
      if (tool === 'take_photo' && !(remoteMode.photoAllowed && lease.photoAllowed)) {
        return {
          applies: true,
          allowed: false,
          reason: '2.16 遥控没有开启拍照；先打开「2.16 拍照」，并且只在你明确让它拍一张时才拍。',
        }
      }
      if (
        tool === 'set_avatar' &&
        args &&
        typeof args === 'object' &&
        typeof args.face === 'string' &&
        args.face.trim().toLowerCase() === 'off'
      ) {
        return {
          applies: true,
          allowed: false,
          reason: '2.16 遥控模式下不能用 off 收起机器人头像。',
        }
      }
      return {
        applies: true,
        allowed: true,
        mode: 'remote',
        workspace: workspace.key,
        role: workspace.role,
        tool,
      }
    }
    // Remote mode keeps StackChan silent for the whole mode, not just the
    // 2.16 turn. Even a normal takeover turn must not make it speak or listen.
    if (REMOTE_FORBIDDEN_TOOLS.has(tool)) {
      return {
        applies: true,
        allowed: false,
        reason: `2.16 遥控已开启，StackChan 暂时静音，不能调用 ${tool}。`,
      }
    }
  }

  const state = readStoredState()
  if (!state || state.enabled !== true) {
    return { applies: true, allowed: false, reason: '机器人接管已关闭，现在不能操作 StackChan。' }
  }
  if (!state.sessionId || !sessionId || state.sessionId !== sessionId) {
    return { applies: true, allowed: false, reason: '当前对话没有机器人控制权。' }
  }
  if (!policy.allowedTools.includes(tool)) {
    return {
      applies: true,
      allowed: false,
      reason: `工具 ${tool} 不在机器人允许名单里。`,
    }
  }
  return {
    applies: true,
    allowed: true,
    mode: 'takeover',
    workspace: workspace.key,
    role: workspace.role,
    tool,
  }
}

function installGuard(ctx) {
  try {
    ctx.inject(['tools'], (toolCtx) => {
      try {
        const tools = toolCtx.tools
        if (!tools || typeof tools.guard !== 'function') {
          log({ event: 'guard-unavailable' })
          return
        }
        const guard = (exec) => {
          const toolName = exec?.name
          if (typeof toolName !== 'string' || !toolName.startsWith(STACKCHAN_PREFIX)) {
            return undefined
          }
          const cwd = exec?.agent?.session?.header?.cwd
          const sessionId = exec?.agent?.session?.id
          try {
            const decision = evaluateStackchanToolCall({
              name: toolName,
              cwd,
              sessionId,
              args: exec?.arguments,
            })
            if (!decision.applies) return undefined
            if (decision.allowed) {
              log({
                event: 'guard-allow',
                tool: decision.tool,
                mode: decision.mode || null,
                cwd,
                sessionId,
                role: decision.role,
              })
              return undefined
            }
            log({
              event: 'guard-deny',
              tool: toolName.slice(STACKCHAN_PREFIX.length),
              cwd,
              sessionId,
              reason: decision.reason,
            })
            return decision.reason
          } catch (error) {
            log({
              event: 'guard-error',
              tool: toolName,
              cwd,
              sessionId,
              error: String(error?.message ?? error),
            })
            return matchWorkspace(DEFAULT_POLICY.workspaces, cwd)
              ? '机器人控制检查失败，本次调用已拒绝。'
              : undefined
          }
        }
        const dispose = tools.guard(guard)
        if (typeof dispose === 'function') {
          try {
            toolCtx.effect?.(() => () => {
              try {
                dispose()
              } catch {}
            }, 'stackchan-takeover: guard')
          } catch {}
        }
        log({ event: 'guard-installed' })
      } catch (error) {
        log({ event: 'guard-install-failed', error: String(error?.message ?? error) })
      }
    })
  } catch (error) {
    log({ event: 'guard-inject-failed', error: String(error?.message ?? error) })
  }
}

export function apply(ctx) {
  engineCtx = ctx
  const stored = readStoredState()
  if (stored) {
    runtime.enabled = stored.enabled
    runtime.sessionId = stored.sessionId
    runtime.workspace = stored.workspace
    runtime.role = stored.role
  }
  log({
    event: 'plugin-loaded',
    version: PLUGIN_VERSION,
    enabled: runtime.enabled,
    sessionId: runtime.sessionId,
    remoteEnabled: readRemoteControlState().enabled,
  })

  // The App caches chat pages: returning to an already-opened chat does not
  // ask for a fresh composer strip scope. A direct owner message in a Session
  // is a reliable signal that this conversation is the one being used now.
  try {
    if (typeof ctx.on !== 'function') {
      log({ event: 'session-events-unavailable' })
    } else {
      const offSessionEvents = ctx.on('session/event', (session, event) => {
        try {
          if (!event) return
          const sid = sessionIdOf(session)
          if (!sid) return
          if (event.type !== 'user/message') return
          const source = event.data?.source
          if (!source || (source.kind !== 'user' && source.kind !== 'retry')) return
          if (source.principal) return
          if (typeof source.rpcId !== 'string' || !source.rpcId) return
          const parent = session?.header?.parentSession ?? session?.parentSession
          if (parent) return
          observeSession(sid)
          const cwd = typeof session?.header?.cwd === 'string' ? session.header.cwd : null
          if (cwd) syncWorkspace(sid, cwd)
          log({ event: 'user-message-observed', sessionId: sid })
        } catch (error) {
          log({ event: 'user-message-handler-failed', error: String(error?.message ?? error) })
        }
      })
      log({ event: 'session-events-installed' })
      if (typeof offSessionEvents === 'function') {
        try {
          ctx.effect?.(() => () => {
            try {
              offSessionEvents()
            } catch {}
          }, 'stackchan-takeover: session events')
        } catch {}
      }
    }
  } catch (error) {
    log({ event: 'session-events-unavailable', error: String(error?.message ?? error) })
  }

  ctx.inject(['dshGo'], (dctx) => {
    dctx.dshGo.on('toggle-takeover', (scope, event) => {
      const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
      try {
        refreshEnabledFromStored()
        if (typeof scope?.sessionId === 'string' && scope.sessionId) {
          observeSession(scope.sessionId)
        }
        runtime.enabled = !runtime.enabled
        persistState()
        broadcast()
        log({
          event: 'toggle',
          enabled: runtime.enabled,
          sessionId: runtime.sessionId,
          role: runtime.role,
        })
        return {
          toast: zh
            ? runtime.enabled
              ? '机器人接管：已打开'
              : '机器人接管：已关闭'
            : runtime.enabled
              ? 'Robot takeover: on'
              : 'Robot takeover: off',
        }
      } catch (error) {
        log({ event: 'toggle-failed', error: String(error?.message ?? error) })
        return { toast: zh ? '切换失败，请再试一次' : 'Toggle failed; try again' }
      }
    })

    dctx.dshGo.on('takeover-status', (scope, event) => {
      const zh = !String(event?.locale ?? '').toLowerCase().startsWith('en')
      try {
        const scopeSessionId =
          typeof scope?.sessionId === 'string' && scope.sessionId ? scope.sessionId : null
        if (scopeSessionId) {
          observeSession(scopeSessionId)
          log({ event: 'strip-sync', sessionId: scopeSessionId })
          return {
            toast: zh
              ? runtime.enabled
                ? '已对齐当前对话'
                : '已对齐当前对话（接管仍关闭）'
              : runtime.enabled
                ? 'Current chat selected'
                : 'Current chat selected (takeover still off)',
          }
        }
        clearUnboundSession()
        log({ event: 'strip-sync-unbound' })
        return {
          toast: zh
            ? runtime.enabled
              ? '还没有会话，先发一句再对齐'
              : '还没有会话；接管仍关闭，先发一句再对齐'
            : runtime.enabled
              ? 'No session yet; send a message first'
              : 'No session yet; takeover stays off',
        }
      } catch (error) {
        log({ event: 'strip-sync-failed', error: String(error?.message ?? error) })
        return { toast: zh ? '对齐失败，请再试一次' : 'Sync failed; try again' }
      }
    })

    dctx.dshGo.strip('takeover-status', (scope, emit, caps) => {
      const zh = !String(caps?.locale ?? '').toLowerCase().startsWith('en')
      const sessionId =
        typeof scope?.sessionId === 'string' && scope.sessionId ? scope.sessionId : null
      log({ event: 'strip-start', sessionId })
      if (sessionId) {
        observeSession(sessionId)
      } else {
        clearUnboundSession()
      }
      const push = () => {
        try {
          emit({ text: formatStatus(zh), icon: 'robot' })
        } catch {}
      }
      listeners.add(push)
      push()
      return () => {
        listeners.delete(push)
      }
    })
  })

  installGuard(ctx)
  startControlWatcher(ctx)
}
