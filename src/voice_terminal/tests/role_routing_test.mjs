import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { RoleRouter } from '../role-router.js'

const temp = mkdtempSync(join(tmpdir(), 'role-routing-test-'))
let passed = 0

function check(condition, message) {
  assert.ok(condition, message)
  passed++
}

const sessions = [
  { sessionId: 's-yin', cwd: '/workspace/role-a' },
  { sessionId: 's-xie', cwd: '/workspace/role-b' },
  { sessionId: 's-zhao', cwd: '/workspace/role-c' },
  { sessionId: 's-ws', cwd: '/root/workspace' },
]
const client = { async listSessions() { return sessions } }
const routes = {
  '/workspace/role-a': { role: '角色A', sessionId: 's-yin-fallback' },
  '/workspace/role-b': { role: '角色B', sessionId: 's-xie-fallback' },
  '/workspace/role-c': { role: '角色C', sessionId: 's-zhao-fallback' },
}

function stateFile(name, payload) {
  const file = join(temp, name)
  writeFileSync(file, JSON.stringify(payload))
  return file
}

function makeRouter(file, enabled = true) {
  return new RoleRouter({
    cfg: {
      dshSessionId: 's-yin-fallback',
      roleRouting: {
        enabled,
        defaultRole: '角色A',
        voiceStateFile: file,
        routes,
      },
    },
    client,
    log: () => {},
  })
}

try {
  let router = makeRouter(stateFile('xie.json', { enabled: true, sessionId: 's-xie', workspace: '' }))
  let route = await router.resolve()
  check(route.role === '角色B', '角色B session should map to 角色B')
  check(route.sessionId === 's-xie', '角色B session id should be used')
  check(route.source === 'current', '角色B should be current-conversation route')

  router = makeRouter(stateFile('zhao.json', { enabled: true, sessionId: 's-zhao', workspace: '' }))
  route = await router.resolve()
  check(route.role === '角色C' && route.source === 'current', '角色C current route failed')

  router = makeRouter(stateFile('yin.json', { enabled: true, sessionId: 's-yin', workspace: '' }))
  route = await router.resolve()
  check(route.role === '角色A' && route.source === 'current', '角色A current route failed')

  router = makeRouter(stateFile('ws.json', { enabled: true, sessionId: 's-ws', workspace: '/root/workspace' }))
  route = await router.resolve()
  check(route === null, 'ordinary workspace chat must not fall back to a role')

  router = makeRouter(stateFile('stale.json', { enabled: true, sessionId: 'missing', workspace: '/workspace/role-c' }))
  route = await router.resolve()
  check(route === null, 'missing current session must not fall back to 角色A')

  router = makeRouter(
    stateFile('override-workspace.json', {
      enabled: true,
      sessionId: 's-xie',
      workspace: '/workspace/role-c',
      role: '角色C',
    }),
  )
  route = await router.resolve()
  check(route.role === '角色B', 'session cwd should win over stale workspace/role fields')

  router = makeRouter(stateFile('disabled.json', { enabled: true, sessionId: 's-xie' }), false)
  route = await router.resolve()
  check(route === null, 'disabled role routing should return null')

  console.log(`role routing tests — ${passed} passed, 0 failed`)
} catch (error) {
  console.error('role routing tests — FAIL:', error?.message || error)
  process.exitCode = 1
} finally {
  rmSync(temp, { recursive: true, force: true })
}
