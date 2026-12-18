# dsh-voice-bridge

Minimal local HTTP bridge that lets a voice front-end send text into one DSH
session and wait for the final reply. It is a DSH Cordis plugin, not a
third-party service.

Routes (all bound to the DSH local Web server):

| Method | Path | Purpose |
|---|---|---|
| GET | `/dsh-voice-bridge-example/ping` | liveness |
| GET | `/dsh-voice-bridge-example/sessions` | session metadata (no chat content) |
| POST | `/dsh-voice-bridge-example/say` | `{sessionId, text, timeoutMs?}` → `{ok, reply, ...}` |

Authentication: `x-voice-bridge-token` header must match the token in
`your-local-token-file` (placeholder path `.token`, 0600, never committed).

Before use, change `ROUTE_PREFIX` in `index.js` to a random string and keep
`auto_voice.py`'s `STACKCHAN_AUTO_DSH_URL` /
`STACKCHAN_AUTO_DSH_SESSIONS_URL` in sync. The example prefix
`dsh-voice-bridge-example` is not a secret and must not be used as-is on an
exposed host.
