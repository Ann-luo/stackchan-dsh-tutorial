// Shared remote-control files for the 2.16 -> StackChan linkage.
//
// remote_control.json is owned by the local-stackchan-takeover plugin (the
// independent on/off switch). This module only reads it and writes the
// short-lived per-turn lease that the gateway issues for a 2.16 voice turn.
const fs = require('fs');
const path = require('path');

const DEFAULT_MODE_PATH = '/root/workspace/tools/stackchan-mcp/remote_control.json';
const DEFAULT_LEASE_PATH = '/root/workspace/tools/stackchan-mcp/remote_lease.json';
const DEFAULT_LEASE_TTL_MS = 180000;

function modePath() {
  return process.env.STACKCHAN_REMOTE_CONTROL || DEFAULT_MODE_PATH;
}

function leasePath() {
  return process.env.STACKCHAN_REMOTE_LEASE || DEFAULT_LEASE_PATH;
}

function readJson(file) {
  try {
    const raw = fs.readFileSync(file, 'utf8');
    if (!raw.trim()) return null;
    const value = JSON.parse(raw);
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
  } catch (e) {
    return null;
  }
}

function writeJsonAtomic(file, payload) {
  const dir = path.dirname(file);
  if (dir) fs.mkdirSync(dir, { recursive: true });
  const tmp = file + '.tmp-' + process.pid + '-' + Date.now();
  fs.writeFileSync(tmp, JSON.stringify(payload, null, 2) + '\n', { mode: 0o600 });
  try { fs.chmodSync(tmp, 0o600); } catch (e) {}
  fs.renameSync(tmp, file);
}

function readMode() {
  const raw = readJson(modePath());
  if (!raw) return { enabled: false, modeId: null, photoAllowed: false, updatedAt: 0 };
  return {
    enabled: raw.enabled === true,
    modeId: typeof raw.modeId === 'string' && raw.modeId.trim() ? raw.modeId.trim() : null,
    photoAllowed: raw.photoAllowed === true,
    updatedAt: Number.isFinite(raw.updatedAt) ? Number(raw.updatedAt) : 0,
  };
}

function readLease() {
  const raw = readJson(leasePath());
  if (!raw) {
    return {
      enabled: false, modeId: null, sessionId: null, role: null,
      photoAllowed: false, turnId: null, issuedAt: 0, expiresAt: 0,
    };
  }
  return {
    enabled: raw.enabled === true,
    modeId: typeof raw.modeId === 'string' && raw.modeId.trim() ? raw.modeId.trim() : null,
    sessionId: typeof raw.sessionId === 'string' && raw.sessionId.trim() ? raw.sessionId.trim() : null,
    role: typeof raw.role === 'string' && raw.role ? raw.role : null,
    photoAllowed: raw.photoAllowed === true,
    turnId: typeof raw.turnId === 'string' && raw.turnId ? raw.turnId : null,
    issuedAt: Number.isFinite(raw.issuedAt) ? Number(raw.issuedAt) : 0,
    expiresAt: Number.isFinite(raw.expiresAt) ? Number(raw.expiresAt) : 0,
  };
}

function leaseIsActive(options = {}) {
  const mode = options.mode || readMode();
  const lease = options.lease || readLease();
  const now = Number.isFinite(options.now) ? options.now : Date.now();
  if (!mode.enabled || !mode.modeId) return false;
  if (!lease.enabled || lease.modeId !== mode.modeId) return false;
  if (options.sessionId && lease.sessionId !== options.sessionId) return false;
  if (options.role && lease.role && lease.role !== options.role) return false;
  return lease.expiresAt > now;
}

function remoteHint(mode = readMode()) {
  if (!mode || !mode.enabled) return '';
  const photo = mode.photoAllowed
    ? '本轮可做身体动作；拍照开关开，仅在用户明确要求拍一张时才能拍'
    : '本轮只做身体动作，不能拍照';
  return `2.16 遥控 StackChan：开（StackChan 静音，${photo}，不能让它说话/听）`;
}

function startLease({ modeId, sessionId, role, ttlMs } = {}) {
  const mode = readMode();
  if (!mode.enabled) throw new Error('remote mode is off');
  if (!mode.modeId || (modeId && modeId !== mode.modeId)) {
    throw new Error('remote mode id does not match');
  }
  const sid = typeof sessionId === 'string' ? sessionId.trim() : '';
  if (!sid) throw new Error('sessionId is required');
  const ttl = Number.isFinite(ttlMs) && ttlMs > 0 ? ttlMs : DEFAULT_LEASE_TTL_MS;
  const now = Date.now();
  const lease = {
    enabled: true,
    modeId: mode.modeId,
    sessionId: sid,
    role: typeof role === 'string' && role ? role : null,
    photoAllowed: mode.photoAllowed === true,
    turnId: `remote-turn-${now}-${Math.random().toString(36).slice(2, 10)}`,
    issuedAt: now,
    expiresAt: now + ttl,
  };
  writeJsonAtomic(leasePath(), lease);
  return lease;
}

function clearLease(reason = 'turn-end') {
  try {
    writeJsonAtomic(leasePath(), {
      enabled: false,
      clearedAt: Date.now(),
      reason: String(reason || ''),
    });
    return true;
  } catch (e) {
    return false;
  }
}

module.exports = {
  DEFAULT_LEASE_TTL_MS,
  modePath,
  leasePath,
  readMode,
  readLease,
  leaseIsActive,
  remoteHint,
  startLease,
  clearLease,
};
