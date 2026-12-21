// Keep the 2.16 voice-terminal gateway in the engine's lifecycle:
// start it when the engine starts, restart it if it dies, and stop it on dispose.
import { spawn } from 'node:child_process'
import {
  appendFileSync,
  closeSync,
  mkdirSync,
  openSync,
  readFileSync,
  readdirSync,
  readlinkSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs'
import { dirname, join } from 'node:path'

export const name = 'local-voice-gateway'

const VOICE_DIR = process.env.VOICE_GATEWAY_DIR || '/root/workspace/tools/voice-terminal'
const LOG_PATH = process.env.VOICE_GATEWAY_LOG || '/tmp/voice-terminal-2.16.log'
const PID_PATH = process.env.VOICE_GATEWAY_PID || '/tmp/voice-terminal-2.16.pid'
const PLUGIN_LOG = join(VOICE_DIR, 'logs', 'gateway-plugin.log')

function log(entry) {
  try {
    mkdirSync(dirname(PLUGIN_LOG), { recursive: true })
    appendFileSync(PLUGIN_LOG, JSON.stringify({ at: new Date().toISOString(), ...entry }) + '\n')
  } catch {}
}

function runningPids() {
  const pids = []
  let entries = []
  try {
    entries = readdirSync('/proc')
  } catch {
    return pids
  }
  for (const entry of entries) {
    if (!/^\d+$/.test(entry)) continue
    try {
      const cmd = readFileSync(`/proc/${entry}/cmdline`, 'utf8').replace(/\0/g, ' ').trim()
      if (!cmd.includes('node') || !cmd.includes('index.js')) continue
      const cwd = readlinkSync(`/proc/${entry}/cwd`)
      if (!cwd.endsWith(VOICE_DIR)) continue
      pids.push(Number(entry))
    } catch {}
  }
  return pids
}

function writePid(pid) {
  try {
    mkdirSync(dirname(PID_PATH), { recursive: true })
    writeFileSync(PID_PATH, String(pid) + '\n')
  } catch {}
}

function clearPid(pid) {
  try {
    const current = Number(readFileSync(PID_PATH, 'utf8').trim())
    if (!pid || current === pid) unlinkSync(PID_PATH)
  } catch {}
}

export function apply(ctx) {
  ctx.effect(() => {
    let stopping = false
    let child = null
    let ownedPids = new Set()
    let restartTimer = null

    const scheduleRestart = (delay = 1200) => {
      if (stopping || restartTimer) return
      restartTimer = setTimeout(() => {
        restartTimer = null
        ensureRunning()
      }, delay)
      restartTimer.unref?.()
    }

    const spawnGateway = () => {
      if (stopping) return
      const existing = runningPids()
      if (existing.length) {
        ownedPids = new Set(existing)
        writePid(existing[0])
        log({ event: 'adopted', pids: existing })
        return
      }
      try {
        const fd = openSync(LOG_PATH, 'a')
        const started = spawn('node', ['index.js'], {
          cwd: VOICE_DIR,
          env: process.env,
          stdio: ['ignore', fd, fd],
        })
        closeSync(fd)
        child = started
        ownedPids = new Set([started.pid])
        writePid(started.pid)
        log({ event: 'started', pid: started.pid })
        started.on('exit', (code, signal) => {
          log({ event: 'gateway-exit', pid: started.pid, code, signal })
          if (child === started) child = null
          clearPid(started.pid)
          if (!stopping) scheduleRestart()
        })
        started.on('error', (error) => {
          log({ event: 'gateway-error', pid: started.pid, error: String(error?.message || error) })
          if (child === started) child = null
          if (!stopping) scheduleRestart(3000)
        })
      } catch (error) {
        log({ event: 'spawn-failed', error: String(error?.message || error) })
        if (!stopping) scheduleRestart(3000)
      }
    }

    const ensureRunning = () => {
      if (stopping || child) return
      const existing = runningPids()
      if (existing.length) {
        if (!ownedPids.size) {
          ownedPids = new Set(existing)
          writePid(existing[0])
          log({ event: 'adopted', pids: existing })
        }
        return
      }
      spawnGateway()
    }

    const initial = runningPids()
    if (initial.length) {
      ownedPids = new Set(initial)
      writePid(initial[0])
      log({ event: 'adopted', pids: initial })
    } else {
      spawnGateway()
    }

    const timer = setInterval(() => {
      if (stopping || child) return
      const existing = runningPids()
      if (existing.length) {
        if (!ownedPids.size) ownedPids = new Set(existing)
        return
      }
      scheduleRestart(300)
    }, 3000)
    timer.unref?.()

    return () => {
      stopping = true
      clearInterval(timer)
      if (restartTimer) clearTimeout(restartTimer)
      const pids = new Set(ownedPids)
      if (child?.pid) pids.add(child.pid)
      if (child) {
        const pid = child.pid
        child.removeAllListeners('exit')
        // removeAllListeners('error') would hide a late spawn error; errors are harmless here
        child.on('error', () => {})
        try {
          child.kill('SIGTERM')
        } catch {}
        clearPid(pid)
      }
      for (const pid of pids) {
        if (pid === child?.pid) continue
        try {
          process.kill(pid, 'SIGTERM')
        } catch {}
      }
      if (pids.size) {
        const hard = setTimeout(() => {
          for (const pid of pids) {
            try {
              process.kill(pid, 'SIGKILL')
            } catch {}
          }
        }, 1500)
        hard.unref?.()
      }
      log({ event: 'stopped', pids: [...pids] })
    }
  })
}
