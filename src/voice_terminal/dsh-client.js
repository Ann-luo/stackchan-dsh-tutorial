// dsh-client.js — voice-terminal 的 DSH 后端客户端（替代 TelosClient）
//
// 通过我们自己的本机桥 @local/dsh-voice-bridge 把一句话送进指定的 DSH 会话，
// 等这一轮结束取回最终回复。事件形状与 telos-client.js 兼容（say/delta/turn_start…），
// 但当前只支持「最终整段文本」——不流式、不读工具过程、不创建新会话。
// 目标会话用 DSH_VOICE_SESSION_ID 或构造参数 sessionId 指定。
// 桥的路由前缀用 DSH_VOICE_BRIDGE_PREFIX 或 routePrefix 指定，默认示例前缀。
const EventEmitter = require('events');
const fs = require('fs');

const DEFAULTS = {
  baseUrl: process.env.DSH_VOICE_BRIDGE_URL || 'http://127.0.0.1:3080',
  tokenFile:
    process.env.DSH_VOICE_BRIDGE_TOKEN_FILE ||
    '/root/workspace/tools/dsh-voice-bridge/.token',
  sessionId: process.env.DSH_VOICE_SESSION_ID || '',
  timeoutMs: 180000,
};

class DshClient extends EventEmitter {
  constructor(opts = {}) {
    super();
    const routePrefix = String(
      opts.routePrefix || process.env.DSH_VOICE_BRIDGE_PREFIX || 'dsh-voice-bridge-example'
    ).replace(/^\/+|\/+$/g, '');
    this.opts = { ...DEFAULTS, ...opts, routePrefix };
    this.closed = false;
    this.authed = false;
  }

  _token() {
    const env = String(process.env.DSH_VOICE_BRIDGE_TOKEN || '').trim();
    if (env) return env;
    return fs.readFileSync(this.opts.tokenFile, 'utf8').trim();
  }

  connect() {
    if (this.closed) return;
    try {
      if (!this._token()) throw new Error('empty token');
    } catch (error) {
      this.emit('log', '读取 DSH 桥令牌失败: ' + error.message);
      setTimeout(() => this.connect(), 3000).unref?.();
      return;
    }
    this.authed = true;
    this.emit('ready');
  }

  close() {
    this.closed = true;
    this.authed = false;
  }

  async _call(pathname, options = {}) {
    const headers = {
      'content-type': 'application/json',
      'x-voice-bridge-token': this._token(),
      ...(options.headers || {}),
    };
    const response = await fetch(this.opts.baseUrl + pathname, {
      ...options,
      headers,
    });
    let body;
    try {
      body = await response.json();
    } catch (error) {
      throw new Error(`DSH bridge HTTP ${response.status}: non-JSON response`);
    }
    if (!response.ok || body?.ok === false) {
      throw new Error(body?.error || `DSH bridge HTTP ${response.status}`);
    }
    return body;
  }

  async listSessions(limit = 200) {
    const body = await this._call(`/${this.opts.routePrefix}/sessions`);
    const sessions = Array.isArray(body?.sessions) ? body.sessions : [];
    return sessions.slice(0, limit);
  }

  moodGet() {
    // The DSH bridge does not expose Telos moods.
  }

  async say(text, sessionId) {
    const target = String(sessionId || this.opts.sessionId || '').trim();
    if (!target) {
      throw new Error('没有指定 DSH 会话 id（设置 DSH_VOICE_SESSION_ID）');
    }
    const t0 = Date.now();
    this.emit('turn_start');
    const body = await this._call(`/${this.opts.routePrefix}/say`, {
      method: 'POST',
      body: JSON.stringify({
        sessionId: target,
        text,
        timeoutMs: this.opts.timeoutMs,
      }),
    });
    const reply = typeof body?.reply === 'string' ? body.reply : '';
    const total = Date.now() - t0;
    if (reply) {
      this.emit('delta', reply);
      this.emit('text', reply);
    }
    this.emit('session', target);
    return {
      sessionId: target,
      text: reply,
      cost: 0,
      timings: { start: 0, firstDelta: total, total },
    };
  }
}

module.exports = DshClient;
