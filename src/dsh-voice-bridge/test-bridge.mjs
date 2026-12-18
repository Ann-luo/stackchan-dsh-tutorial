import assert from 'node:assert/strict'
import { createBridge } from './index.js'

const session = { id: 'session-role-a-test' }
let currentRequest = null

const controller = {
  async list() {
    return {
      items: [
        {
          sessionId: 'session-role-a-test',
          cwd: '/workspace/role-a',
          running: false,
          blank: false,
          updatedAt: 123,
          projections: { values: { title: '测试会话', agentPreset: 'role-a' } },
        },
      ],
    }
  },
  async prompt(request) {
    currentRequest = request
    return { accepted: true }
  },
}

const bridge = createBridge({ get: (key) => (key === 'sessionController' ? controller : undefined) })

const pending = bridge.say({
  sessionId: session.id,
  text: '你好，测试一下',
  timeoutMs: 10000,
})

await new Promise((resolve) => setImmediate(resolve))
assert.equal(currentRequest.sessionId, session.id)
assert.equal(currentRequest.mode, 'queue')
assert.equal(currentRequest.content[0].text, '你好，测试一下')

// A different session and a tool-call assistant message must not settle/capture it.
bridge.handleEvent({ id: 'session-other' }, { type: 'user/message', data: { source: { rpcId: currentRequest.requestId } } })
bridge.handleEvent(session, { type: 'turn/start', data: { turn: 7 } })
bridge.handleEvent(session, { type: 'user/message', data: { source: { rpcId: currentRequest.requestId } } })
bridge.handleEvent(session, {
  type: 'assistant/message',
  data: { turn: 7, step: 1, message: { content: [{ type: 'tool-call', name: 'bash' }] } },
})
bridge.handleEvent(session, {
  type: 'assistant/message',
  data: { turn: 7, step: 2, message: { content: [{ type: 'text', text: '收到，我在。' }] } },
})
bridge.handleEvent(session, { type: 'turn/end', data: { turn: 7, reason: { kind: 'completed' } } })

const result = await pending
assert.equal(result.ok, true)
assert.equal(result.reply, '收到，我在。')
assert.equal(result.turn, 7)

const sessions = await bridge.listSessions()
assert.deepEqual(sessions, [
  {
    sessionId: 'session-role-a-test',
    cwd: '/workspace/role-a',
    running: false,
    blank: false,
    updatedAt: 123,
    title: '测试会话',
    agentPreset: 'role-a',
  },
])

const failedBridge = createBridge({
  get: () => ({
    prompt: async () => {
      throw new Error('session/agent-busy')
    },
  }),
})
await assert.rejects(
  failedBridge.say({ sessionId: session.id, text: 'test', timeoutMs: 10000 }),
  /session\/agent-busy/,
)

console.log('test-bridge ok')
