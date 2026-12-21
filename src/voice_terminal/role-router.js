// role-router.js — 每轮按 App 当前对话决定：哪个角色、哪条 DSH 会话
// 依据: stackchan-takeover 插件维护的 voice_state.json + DSH 语音桥的会话 cwd。
// 规则: 当前对话在角色工作区 → 用该角色 + 该会话；普通话题/未绑定 → 不接，绝不回退角色A。
const fs = require('fs');

function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { return null; }
}

function matchWorkspace(routesObj, cwd) {
  if (typeof cwd !== 'string' || !cwd.startsWith('/')) return null;
  let found = null;
  for (const [ws, route] of Object.entries(routesObj)) {
    if (cwd !== ws && !cwd.startsWith(ws + '/')) continue;
    if (!found || ws.length > found.ws.length) found = { ws, route };
  }
  return found;
}

class RoleRouter {
  constructor({ cfg, client, log }) {
    this.cfg = cfg;
    this.client = client;
    this.log = log || (() => {});
    this.config = cfg.roleRouting || {};
    this.routes = this.config.routes || {};
    this.defaultRole = this.config.defaultRole || '角色A';
    this.stateFile = this.config.voiceStateFile || '/root/workspace/tools/stackchan-mcp/voice_state.json';
    this.current = null;
    this._lastKey = '';
    this._sessions = null;
    this._sessionsAt = 0;
  }

  enabled() {
    return this.config.enabled !== false && Object.keys(this.routes).length > 0;
  }

  async _listSessions() {
    if (this._sessions && Date.now() - this._sessionsAt < 2000) return this._sessions;
    const timeout = new Promise((_, rej) => {
      const t = setTimeout(() => rej(new Error('会话列表超时')), 2000);
      t.unref?.();
    });
    const sessions = await Promise.race([this.client.listSessions(300), timeout]);
    this._sessions = sessions;
    this._sessionsAt = Date.now();
    return sessions;
  }

  async resolve() {
    if (!this.enabled()) return null;
    const st = readJson(this.stateFile) || {};
    let sid = typeof st.sessionId === 'string' ? st.sessionId.trim() : '';
    let workspace = typeof st.workspace === 'string' ? st.workspace : '';
    let sessions = null;
    try { sessions = await this._listSessions(); }
    catch (e) { this.log('[route] 读取会话列表失败，退回 voice_state 里的工作区: ' + e.message); }

    if (sid && sessions) {
      const row = sessions.find((x) => x && (x.sessionId === sid || x.id === sid));
      if (row && typeof row.cwd === 'string' && row.cwd.startsWith('/')) workspace = row.cwd;
      if (!row) { sid = ''; }
    }

    const matched = matchWorkspace(this.routes, workspace);
    if (!matched || !sid) {
      const key = `blocked|${workspace || ''}|${sid || ''}`;
      if (key !== this._lastKey) {
        this._lastKey = key;
        const short = sid ? sid.slice(0, 8) + '…' : '(无会话)';
        this.log(`[route] 未绑定角色（${workspace || (matched && matched.ws) || '普通/未知话题'}，${short}）——不接`);
      }
      this.current = null;
      return null;
    }
    const role = matched.route.role;
    const pickedSid = sid;
    const pickedWs = matched.route.workspace || matched.ws;
    const source = 'current';

    const key = role + '|' + pickedSid;
    if (key !== this._lastKey) {
      this._lastKey = key;
      const short = pickedSid ? pickedSid.slice(0, 8) + '…' : '(无会话)';
      this.log(`[route] ${role} · ${short} ${source === 'current' ? '(跟随当前对话)' : '(默认)'}`);
    }
    this.current = { role, sessionId: pickedSid, workspace: pickedWs, source };
    return this.current;
  }
}

module.exports = { RoleRouter };
