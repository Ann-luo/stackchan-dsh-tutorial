// minimax-tts.js — MiniMax T2A v2 → 网关统一的 24kHz 单声道 PCM(返回是 hex,这里解码)
// 参考实现: tools/stackchan-mcp/minimax_tts.py
const fs = require('fs');
const https = require('https');
const path = require('path');

const DEFAULT_URL = 'https://api.minimaxi.com/v1/t2a_v2';
const DEFAULT_MODEL = 'speech-2.8-turbo';
const DEFAULT_VOICE = 'Chinese (Mandarin)_Reliable_Executive';
const SAMPLE_RATE = 24000;

function loadKey(envPath) {
  if (process.env.MINIMAX_API_KEY) return process.env.MINIMAX_API_KEY.trim();
  const p = envPath || process.env.MINIMAX_ENV_FILE || path.join(__dirname, 'secrets', 'minimax.env');
  for (let line of fs.readFileSync(p, 'utf8').split('\n')) {
    line = line.trim();
    if (line.startsWith('export ')) line = line.slice(7).trim();
    if (!line || line.startsWith('#')) continue;
    if (line.startsWith('MINIMAX_API_KEY=')) return line.slice('MINIMAX_API_KEY='.length).trim().replace(/^["']|["']$/g, '');
  }
  throw new Error('缺 MINIMAX_API_KEY: 设置环境变量,或在 ' + p + ' 写 MINIMAX_API_KEY=...');
}

class MiniMaxTTS {
  constructor(opts = {}) {
    this.key = opts.key || loadKey(opts.envPath);
    this.voice = opts.voice || DEFAULT_VOICE;
    this.model = opts.model || DEFAULT_MODEL;
    this.url = opts.url || process.env.MINIMAX_URL || DEFAULT_URL;
    this.timeoutMs = Number(opts.timeoutMs) || 90000;
  }

  async synth(text, onChunk) {
    const delays = [300, 900];
    for (let i = 0; ; i++) {
      try {
        return await this._synthOnce(text, onChunk);
      } catch (e) {
        const transient = /MiniMax TTS HTTP (429|5\d\d)/.test(e.message || '');
        if (!transient || i >= delays.length) throw e;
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
        text,
        stream: false,
        voice_setting: { voice_id: this.voice, speed: 1, vol: 1, pitch: 0 },
        audio_setting: { sample_rate: SAMPLE_RATE, bitrate: 128000, format: 'pcm', channel: 1 },
        output_format: 'hex',
      });
      const t0 = Date.now();
      const req = https.request(u, {
        method: 'POST',
        headers: {
          Authorization: 'Bearer ' + this.key,
          'Content-Type': 'application/json',
        },
      }, (res) => {
        let raw = '';
        res.setEncoding('utf8');
        res.on('data', (d) => raw += d);
        res.on('end', () => {
          if (res.statusCode !== 200) {
            return reject(new Error(`MiniMax TTS HTTP ${res.statusCode}: ${raw.slice(0, 200)}`));
          }
          let j;
          try { j = JSON.parse(raw); } catch (e) { return reject(new Error('MiniMax TTS 返回的不是 JSON')); }
          const base = (j && j.base_resp) || {};
          if (base.status_code != null && base.status_code !== 0) {
            return reject(new Error('MiniMax TTS 错误: ' + base.status_code + ' ' + (base.status_msg || '')));
          }
          const hex = j && j.data && j.data.audio;
          if (typeof hex !== 'string' || !hex) return reject(new Error('MiniMax TTS 无音频: ' + text.slice(0, 30)));
          const pcm = Buffer.from(hex, 'hex');
          if (pcm.length < 2) return reject(new Error('MiniMax TTS 返回空 PCM'));
          const tFirst = Date.now() - t0;
          if (onChunk) onChunk(pcm);
          resolve({ pcm, tFirst, tTotal: tFirst, seconds: pcm.length / (SAMPLE_RATE * 2) });
        });
        res.on('error', reject);
      });
      req.on('error', reject);
      req.setTimeout(this.timeoutMs, () => req.destroy(new Error('MiniMax TTS 超时')));
      req.end(body);
    });
  }
}

module.exports = { MiniMaxTTS, SAMPLE_RATE };
