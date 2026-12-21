// role-tts.js — 按角色挑 TTS 嗓子；对 turn.js 仍是一个 tts.synth(text, onChunk)
const crypto = require('crypto');
const { QwenTTS } = require('./tts');
const { MossTTS } = require('./moss-tts');
const { MiniMaxTTS } = require('./minimax-tts');

function makeEngine(route) {
  const provider = String(route.provider || '').toLowerCase();
  if (provider === 'moss') {
    return new MossTTS({ voice: route.voice, model: route.model, envPath: route.envFile, url: route.url, timeoutMs: route.timeoutMs });
  }
  if (provider === 'minimax') {
    return new MiniMaxTTS({ voice: route.voice, model: route.model, envPath: route.envFile, url: route.url, timeoutMs: route.timeoutMs });
  }
  if (provider === 'qwen' || provider === 'dashscope') {
    return new QwenTTS({ voice: route.voice, model: route.model, envPath: route.envFile });
  }
  throw new Error('不支持的 TTS 供应商: ' + route.provider);
}

class RoleTTS {
  constructor({ routes, fallbackTTS, fallbackLabel, log }) {
    this.log = log || (() => {});
    this.fallback = fallbackTTS;
    this.fallbackLabel = fallbackLabel || 'fallback';
    this.activeRole = null;
    this._onRetry = null;
    this.routes = new Map();
    for (const r of routes || []) {
      try {
        const engine = makeEngine(r);
        this.routes.set(r.role, {
          route: r,
          engine,
          label: `${r.provider}:${r.model || ''}:${r.voice || ''}`,
        });
      } catch (e) {
        this.log(`[tts] ${r.role} 的 ${r.provider} 不可用 (${e.message}),该角色改用兜底音色`);
        this.routes.set(r.role, { route: r, engine: null, label: this.fallbackLabel });
      }
    }
  }

  set onRetry(fn) {
    this._onRetry = fn;
    if (this.fallback) this.fallback.onRetry = fn;
    for (const v of this.routes.values()) if (v.engine) v.engine.onRetry = fn;
  }
  get onRetry() { return this._onRetry; }

  setActive(role) { this.activeRole = role || null; }

  _pick() {
    const v = this.activeRole ? this.routes.get(this.activeRole) : null;
    if (v && v.engine) return v;
    return { engine: this.fallback, label: this.fallbackLabel, route: null };
  }

  async synth(text, onChunk) {
    const p = this._pick();
    if (!p.engine) throw new Error('没有可用的 TTS');
    return p.engine.synth(text, onChunk);
  }

  // 缓存键跟着实际用的嗓子走；不同角色的思考音/填充语不能混
  cacheTag() {
    const p = this._pick();
    return crypto.createHash('md5').update(String(p.label || 'unknown')).digest('hex').slice(0, 8);
  }
}

module.exports = { RoleTTS };
