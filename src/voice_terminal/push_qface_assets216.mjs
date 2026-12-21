#!/usr/bin/env node
// Ask the 2.16 board to download the Q-version assets packet from this gateway.
// Run when the board is online: node push_qface_assets216.mjs [--reboot]
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const dir = path.dirname(fileURLToPath(import.meta.url))
const cfg = JSON.parse(fs.readFileSync(path.join(dir, 'config.json'), 'utf8'))
const port = Number(cfg.boardPort) || 8791
const token = cfg.boardToken || ''
const base = cfg.publicHttpUrl || `http://127.0.0.1:${port}/`
const original = process.argv.includes('--original')
const assetUrl = new URL(
  original ? 'assets/voiceboard-original.bin' : 'assets/voiceboard.bin',
  base.endsWith('/') ? base : base + '/',
).toString()
const reboot = process.argv.includes('--reboot')

async function adminState() {
  const response = await fetch(`http://127.0.0.1:${port}/admin/state`, {
    headers: { 'x-token': token },
    signal: AbortSignal.timeout(4000),
  })
  if (!response.ok) throw new Error('admin state HTTP ' + response.status)
  return await response.json()
}

async function mcp(name, args, timeout = 12000) {
  const response = await fetch(`http://127.0.0.1:${port}/admin/mcp`, {
    method: 'POST',
    headers: { 'x-token': token, 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', method: 'tools/call', params: { name, arguments: args || {} } }),
    signal: AbortSignal.timeout(timeout),
  })
  const text = await response.text()
  if (!response.ok) throw new Error(`${name} HTTP ${response.status}: ${text.slice(0, 200)}`)
  try {
    return JSON.parse(text)
  } catch {
    return { raw: text }
  }
}

function mcpFailed(result) {
  return !!result?.error || result?.result?.isError === true
}

const packet = path.join(dir, 'assets216', 'assets.bin')
if (!fs.existsSync(packet)) {
  console.error('missing assets216/assets.bin')
  process.exit(1)
}
try {
  const state = await adminState()
  if (!state?.board?.online) {
    console.error('2.16 board offline; nothing sent')
    process.exit(2)
  }
  console.log('2.16 online; asking it to download', assetUrl)
  const setResult = await mcp('self.assets.set_download_url', { url: assetUrl })
  console.log('set_download_url ->', JSON.stringify(setResult).slice(0, 300))
  if (mcpFailed(setResult)) {
    console.error('set_download_url failed; not rebooting')
    process.exit(3)
  }
  if (reboot) {
    console.log('rebooting the board so it downloads the new assets...')
    try {
      const rebootResult = await mcp('self.reboot', {}, 8000)
      console.log('reboot ->', JSON.stringify(rebootResult).slice(0, 200))
    } catch (error) {
      console.log('reboot call ended (board may already be restarting):', String(error?.message || error))
    }
  } else {
    console.log('URL stored; reboot the board or call this script with --reboot')
  }
} catch (error) {
  console.error('failed:', String(error?.message || error))
  process.exit(1)
}
