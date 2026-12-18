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
const STACKCHAN_PREFIX = 'mcp__stackchan__'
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
}

let engineCtx = null
let resolvingSessionId = null
let logModeChecked = false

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
  return { workspaces, allowedTools }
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
  runtime.sessionId = null
  runtime.workspace = null
  runtime.role = null
  persistState()
  broadcast()
  log({ event: 'session-cleared', reason: 'no-session-scope' })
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

function sessionIdOf(session) {
  const id = session?.id ?? session?.sessionId
  return typeof id === 'string' && id ? id : null
}

export function evaluateStackchanToolCall({ name: toolName, cwd, sessionId }) {
  if (typeof toolName !== 'string' || !toolName.startsWith(STACKCHAN_PREFIX)) {
    return { applies: false }
  }
  if (typeof cwd !== 'string' || !cwd.startsWith('/')) {
    return { applies: false }
  }
  const policy = loadPolicy()
  const workspace = matchWorkspace(policy.workspaces, cwd)
  if (!workspace) return { applies: false }

  const state = readStoredState()
  const tool = toolName.slice(STACKCHAN_PREFIX.length)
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
            const decision = evaluateStackchanToolCall({ name: toolName, cwd, sessionId })
            if (!decision.applies) return undefined
            if (decision.allowed) {
              log({
                event: 'guard-allow',
                tool: decision.tool,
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
}
