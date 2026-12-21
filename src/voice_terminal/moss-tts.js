// moss-tts.js — MOSS TTS(流式 48kHz 16bit 双声道 PCM)→ 网关统一的 24kHz 单声道 PCM
// 接口与 tts.js / tts-volc.js 对齐:synth(text, onChunk) → {pcm, tFirst, tTotal, seconds}
// 参考实现: tools/stackchan-mcp/moss_tts.py(那边要 16k,这里要 24k,不能直接照搬)
const fs = require('fs');
const https = require('https');
const path = require('path');

const DEFAULT_URL = 'https://api.mosi.cn/v1/audio/speech';
const DEFAULT_MODEL = 'moss-tts-2.0-flash-preview';
// 在 config.json 的 roleRouting.routes[].voice 填你自己的 MOSS 音色 ID。
const DEFAULT_VOICE = '';
const SRC_RATE = 48000;
const DST_RATE = 24000;

function loadKey(envPath) {
  if (process.env.MOSI_API_KEY) return process.env.MOSI_API_KEY.trim();
  if (process.env.MOSS_API_KEY) return process.env.MOSS_API_KEY.trim();
  const p = envPath || process.env.MOSI_ENV_FILE || path.join(__dirname, 'secrets', 'mosi.env');
  for (let line of fs.readFileSync(p, 'utf8').split('\n')) {
    line = line.trim();
    if (line.startsWith('export ')) line = line.slice(7).trim();
    if (!line || line.startsWith('#')) continue;
    for (const name of ['MOSI_API_KEY', 'MOSS_API_KEY']) {
      if (line.startsWith(name + '=')) return line.slice(name.length + 1).trim().replace(/^["']|["']$/g, '');
    }
  }
  throw new Error('缺 MOSI_API_KEY: 设置环境变量,或在 ' + p + ' 写 MOSI_API_KEY=...');
}

// 48k 双声道 → 24k 单声道:左右取均值,再两帧一组取均值(2:1 降采样 + 简单抗混叠)。
// HTTP 分片会切在任意字节上,所以不足 4 字节的尾巴要留住等下一片;单数帧也留到下一片配对。
class StereoDownsampler {
  constructor() {
    this.rest = Buffer.alloc(0);
    this.pending = null;
  }
  push(chunk) {
    const data = this.rest.length ? Buffer.concat([this.rest, chunk]) : chunk;
    const usable = data.length - (data.length % 4);
    this.rest = data.subarray(usable);
    if (!usable) return Buffer.alloc(0);
    const frames = usable / 4;
    const pairs = Math.floor((frames + (this.pending !== null ? 1 : 0)) / 2);
    const out = Buffer.allocUnsafe(pairs * 2);
    let oi = 0;
    for (let i = 0; i < frames; i++) {
      const l = data.readInt16LE(i * 4);
      const r = data.readInt16LE(i * 4 + 2);
      const m = (l + r) >> 1;
      if (this.pending === null) this.pending = m;
      else {
        out.writeInt16LE((this.pending + m) >> 1, oi);
        oi += 2;
        this.pending = null;
      }
    }
    return oi === out.length ? out : out.subarray(0, oi);
  }
  flush() {
    this.rest = Buffer.alloc(0);
    this.pending = null;
  }
}

class MossTTS {
  constructor(opts = {}) {
    this.key = opts.key || loadKey(opts.envPath);
    this.voice = opts.voice || DEFAULT_VOICE;
    if (!this.voice) throw new Error('缺 MOSS voice_id：在 roleRouting.routes[].voice 填你的音色 ID');
    this.model = opts.model || DEFAULT_MODEL;
    this.url = opts.url || process.env.MOSI_TTS_URL || DEFAULT_URL;
    this.timeoutMs = Number(opts.timeoutMs) || 90000;
  }

  async synth(text, onChunk) {
    const delays = [300, 900];
    for (let i = 0; ; i++) {
      try {
        return await this._synthOnce(text, onChunk);
      } catch (e) {
        const transient = /MOSS TTS HTTP (429|5\d\d)/.test(e.message || '');
        if (!transient || e.partial || i >= delays.length) throw e;
        if (this.onRetry) this.onRetry(i + 1, e.message);
        await new Promise((r) => setTimeout(r, delays[i]));
      }
    }
  }

  _synthOnce(text, onChunk) {
    return new Promise((resolve, reject) => {
      const u = new URL(this.url);
      const body = JSON.stringify({
        model: this.model,
        input: text,
        voice_id: this.voice,
        stream: true,
        response_format: 'pcm',
        stream_format: 'audio',
      });
      const t0 = Date.now();
      let tFirst = 0;
      const parts = [];
      const conv = new StereoDownsampler();
      const req = https.request(u, {
        method: 'POST',
        headers: {
          Authorization: 'Bearer ' + this.key,
          'Content-Type': 'application/json',
        },
      }, (res) => {
        if (res.statusCode !== 200) {
          let e = '';
          res.on('data', (d) => e += d);
          res.on('end', () => reject(new Error(`MOSS TTS HTTP ${res.statusCode}: ${e.slice(0, 200)}`)));
          return;
        }
        res.on('data', (d) => {
          const pcm = conv.push(d);
          if (!pcm.length) return;
          if (!tFirst) tFirst = Date.now() - t0;
          parts.push(pcm);
          if (onChunk) onChunk(pcm);
        });
        res.on('end', () => {
          conv.flush();
          const pcm = Buffer.concat(parts);
          if (!pcm.length) return reject(new Error('MOSS TTS 无音频分片: ' + text.slice(0, 30)));
          resolve({ pcm, tFirst, tTotal: Date.now() - t0, seconds: pcm.length / (DST_RATE * 2) });
        });
        res.on('error', (e) => { e.partial = parts.length > 0; reject(e); });
      });
      req.on('error', (e) => { e.partial = parts.length > 0; reject(e); });
      req.setTimeout(this.timeoutMs, () => req.destroy(new Error('MOSS TTS 超时')));
      req.end(body);
    });
  }
}

module.exports = { MossTTS, StereoDownsampler, SRC_RATE, DST_RATE };
