/**
 * Local DSH Session bridge for the voice terminal.
 *
 * The board / voice-terminal gateway will eventually call these localhost-only
 * routes. They only expose:
 *   - GET  /dsh-voice-bridge-example/sessions   list session metadata (no content)
 *   - POST /dsh-voice-bridge-example/say        send one text prompt, wait for the final reply
 *   - GET  /dsh-voice-bridge-example/ping       liveness check
 *
 * A random local token is stored in .token (0600) and must be sent as the
 * x-voice-bridge-token header. The DSH Web server itself listens only on
 * 127.0.0.1; this bridge does not open any additional port.
 */
import { randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
import { chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'dsh-voice-bridge'

const ROUTE_PREFIX = '/dsh-voice-bridge-example'
const TOKEN_HEADER = 'x-voice-bridge-token'
const MAX_BODY_BYTES = 32 * 1024
const DEFAULT_TIMEOUT_MS = 120_000
const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const DEFAULT_TOKEN_FILE = join(PLUGIN_DIR, '.token')

function tokenFile() {
  return process.env.DSH_VOICE_BRIDGE_TOKEN_FILE || DEFAULT_TOKEN_FILE
}

export function ensureToken() {
  const env = String(process.env.DSH_VOICE_BRIDGE_TOKEN || '').trim()
  if (env) return env
  const path = tokenFile()
  try {
    const value = readFileSync(path, 'utf8').trim()
    if (value) return value
  } catch {
    // create below
  }
  const value = randomBytes(24).toString('hex')
  try {
    mkdirSync(dirname(path), { recursive: true })
    writeFileSync(path, value + '\n', { mode: 0o600 })
    try {
      chmodSync(path, 0o600)
    } catch {
      // best effort on filesystems without chmod
    }
  } catch {
    // An env token still works if persistence is unavailable.
  }
  return value
}

function tokenMatches(expected, actual) {
  const a = Buffer.from(String(actual ?? ''), 'utf8')
  const b = Buffer.from(String(expected ?? ''), 'utf8')
  return a.length === b.length && a.length > 0 && timingSafeEqual(a, b)
}

function sessionIdOf(session) {
  const id = session?.id ?? session?.sessionId
  return typeof id === 'string' ? id : ''
}

function assistantText(event) {
  const data = event?.data ?? {}
  if (data.interrupted === true) return ''
  const content = Array.isArray(data.message?.content) ? data.message.content : []
  if (content.some((block) => block?.type === 'tool-call')) return ''
  return content
    .filter((block) => block?.type === 'text' && typeof block.text === 'string')
    .map((block) => block.text)
    .join('')
}

function safeSessionRow(row) {
  const values = row?.projections?.values ?? {}
  return {
    sessionId: row?.sessionId ?? null,
    cwd: typeof row?.cwd === 'string' ? row.cwd : null,
    running: row?.running === true,
    blank: row?.blank === true,
    updatedAt: typeof row?.updatedAt === 'number' ? row.updatedAt : null,
    title:
      typeof values.title === 'string'
        ? values.title
        : typeof row?.title === 'string'
          ? row.title
          : null,
    agentPreset:
      typeof values.agentPreset === 'string'
        ? values.agentPreset
        : typeof row?.agentPreset === 'string'
          ? row.agentPreset
          : null,
  }
}

function positiveTimeout(value, fallback = DEFAULT_TIMEOUT_MS) {
  const number = Number(value)
  if (!Number.isFinite(number)) return fallback
  return Math.min(300_000, Math.max(5_000, Math.round(number)))
}

/**
 * Core, transport-free bridge. Tests use this directly; the HTTP routes below
 * are a thin layer over say()/listSessions().
 */
export function createBridge(ctx) {
  const pending = new Map()
  let disposed = false

  function getController() {
    try {
      return ctx.get?.('sessionController') ?? ctx.sessionController ?? undefined
    } catch {
      return undefined
    }
  }

  function settle(p, result) {
    if (!pending.has(p.requestId)) return
    pending.delete(p.requestId)
    clearTimeout(p.timer)
    if (result.ok) p.resolve(result)
    else p.reject(new Error(result.error || 'DSH session turn failed'))
  }

  function handleEvent(session, event) {
    if (disposed || !event) return
    const sid = sessionIdOf(session)
    if (!sid) return
    for (const p of pending.values()) {
      if (p.sessionId !== sid) continue
      const data = event.data ?? {}
      const type = event.type
      if (type === 'turn/start') {
        const turn = Number(data.turn)
        if (Number.isInteger(turn) && turn > p.lastTurn) p.lastTurn = turn
        continue
      }
      if (type === 'user/message') {
        if (p.admitted) continue
        if (String(data.source?.rpcId ?? '') !== p.requestId) continue
        p.admitted = true
        p.ourTurn = p.lastTurn || null
        continue
      }
      if (!p.admitted) continue
      if (type === 'assistant/message') {
        const turn = Number(data.turn)
        if (p.ourTurn !== null && Number.isInteger(turn) && turn < p.ourTurn) continue
        const text = assistantText(event)
        if (text.trim()) p.reply = text
        continue
      }
      if (type === 'turn/end') {
        const turn = Number(data.turn)
        if (p.ourTurn !== null && Number.isInteger(turn) && turn !== p.ourTurn) continue
        const reason = data.reason ?? {}
        if (reason.kind === 'error' && !p.reply) {
          settle(p, {
            ok: false,
            error: String(reason.error?.message ?? 'DSH session turn failed'),
          })
        } else if (reason.kind === 'aborted' && !p.reply) {
          settle(p, { ok: false, error: 'DSH session turn was aborted' })
        } else {
          settle(p, { ok: true, reply: p.reply, turn: Number.isInteger(turn) ? turn : null })
        }
        continue
      }
      if (type === 'agent/error') {
        settle(p, {
          ok: false,
          error: String(data.error?.message ?? data.message ?? 'DSH session error'),
        })
      }
    }
  }

  async function listSessions() {
    const controller = getController()
    if (!controller || typeof controller.list !== 'function') {
      throw new Error('DSH sessionController is not ready')
    }
    const value = await controller.list({}, AbortSignal.timeout(5_000))
    const items = Array.isArray(value?.items) ? value.items : []
    return items.map(safeSessionRow)
  }

  async function say({ sessionId, text, timeoutMs } = {}) {
    const controller = getController()
    if (!controller || typeof controller.prompt !== 'function') {
      throw new Error('DSH sessionController is not ready')
    }
    if (typeof sessionId !== 'string' || !sessionId) {
      throw new Error('sessionId is required')
    }
    if (typeof text !== 'string' || !text.trim()) {
      throw new Error('text is required')
    }
    const requestId = randomUUID()
    const budget = positiveTimeout(timeoutMs)
    return await new Promise((resolve, reject) => {
      const p = {
        requestId,
        sessionId,
        resolve,
        reject,
        admitted: false,
        ourTurn: null,
        lastTurn: 0,
        reply: '',
        timer: setTimeout(() => {
          settle(p, {
            ok: false,
            error: `DSH session turn timed out after ${budget}ms (message may still run)`,
          })
        }, budget),
      }
      pending.set(requestId, p)
      controller
        .prompt(
          {
            requestId,
            sessionId,
            mode: 'queue',
            content: [{ type: 'text', text }],
          },
          AbortSignal.timeout(30_000),
        )
        .catch((error) => {
          settle(p, { ok: false, error: String(error?.message ?? error) })
        })
    })
  }

  function dispose() {
    disposed = true
    for (const p of [...pending.values()]) {
      settle(p, { ok: false, error: 'bridge disposed' })
    }
  }

  return { handleEvent, listSessions, say, dispose }
}

function readBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    request.on('data', (chunk) => {
      size += chunk.length
      if (size > MAX_BODY_BYTES) {
        reject(new Error('request body too large'))
        request.destroy?.()
        return
      }
      chunks.push(chunk)
    })
    request.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
    request.on('error', reject)
  })
}

function sendJson(response, status, value) {
  if (response.headersSent) return
  const body = JSON.stringify(value)
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'content-length': Buffer.byteLength(body),
  })
  response.end(body)
}

/**
 * Cordis plugin entry. Registers routes on the existing DSH Web server
 * (127.0.0.1 only) — no new listening port is opened.
 */
export function apply(ctx) {
  const token = ensureToken()
  const bridge = createBridge(ctx)

  // The session controller may mount after this plugin; we subscribe at the
  // host event level and lazily resolve the controller for each request.
  try {
    const offEvents = ctx.on('session/event', (session, event) => bridge.handleEvent(session, event))
    ctx.effect?.(() => () => {
      try {
        offEvents?.()
      } catch {}
      bridge.dispose()
    }, 'dsh-voice-bridge: events')
  } catch {
    // A missing event API will surface as a request failure rather than crashing DSH.
    ctx.effect?.(() => () => bridge.dispose(), 'dsh-voice-bridge: dispose')
  }

  ctx.inject(['webServer'], (wctx) => {
    const web = wctx.webServer
    const guard = async (request, response, work) => {
      if (!tokenMatches(token, request.headers?.[TOKEN_HEADER])) {
        sendJson(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      try {
        await work()
      } catch (error) {
        sendJson(response, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }
    const routes = [
      web.register({
        kind: 'exact',
        path: `${ROUTE_PREFIX}/ping`,
        auth: 'anonymous',
        handler: (request, response) =>
          guard(request, response, async () => sendJson(response, 200, { ok: true })),
      }),
      web.register({
        kind: 'exact',
        path: `${ROUTE_PREFIX}/sessions`,
        auth: 'anonymous',
        handler: (request, response) =>
          guard(request, response, async () => {
            const sessions = await bridge.listSessions()
            sendJson(response, 200, { ok: true, sessions })
          }),
      }),
      web.register({
        kind: 'exact',
        path: `${ROUTE_PREFIX}/say`,
        auth: 'anonymous',
        handler: (request, response) =>
          guard(request, response, async () => {
            if (request.method !== 'POST') {
              sendJson(response, 405, { ok: false, error: 'POST only' })
              return
            }
            const raw = await readBody(request)
            let body
            try {
              body = JSON.parse(raw || '{}')
            } catch {
              sendJson(response, 400, { ok: false, error: 'invalid JSON' })
              return
            }
            try {
              const result = await bridge.say({
                sessionId: body?.sessionId,
                text: body?.text,
                timeoutMs: body?.timeoutMs,
              })
              sendJson(response, 200, { ok: true, ...result })
            } catch (error) {
              sendJson(response, 502, { ok: false, error: String(error?.message ?? error) })
            }
          }),
      }),
    ]
    wctx.effect?.(
      () => () => {
        for (const dispose of routes) {
          try {
            dispose?.()
          } catch {}
        }
      },
      'dsh-voice-bridge: routes',
    )
  })
}
