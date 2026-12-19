# 语音、音色与多角色路由

## 1. ASR（语音识别）

`auto_voice.py` 默认使用阿里云 DashScope 的 `qwen3-asr-flash`（`STACKCHAN_AUTO_ASR_*` 相关配置）；`stt/deepseek_asr.py` 提供 DeepSeek ASR 备用。核心配置项：

| 环境变量/文件 | 说明 |
|---|---|
| `STACKCHAN_ALIYUN_ASR_API_KEY` 或 `${credential:...}` | Aliyun/DashScope API Key（不要提交） |
| `STACKCHAN_LISTEN_LANGUAGE` | 识别语言，默认 `zh` |
| `STACKCHAN_ALIYUN_ASR_CONTEXT` | 可选热词/称呼提示；**公开仓库里请清空或只放通用词** |
| `STACKCHAN_ALIYUN_ASR_MODEL` | 模型名，例如 `qwen3-asr-flash`（按账号可用模型） |

> 热词不要写真实人名或私下称呼；示例仓库默认留空。

## 2. TTS（语音合成）

`auto_voice.py` 按当前接管角色选择引擎；`takeover_policy` 的 `engine` 字段取值：

| engine | 文件 | 说明 |
|---|---|---|
| `moss` | `moss_tts.py` | MOSS TTS（`moss-tts-2.0-flash-preview`，48k 双声道 → 16k 单声道） |
| `minimax` | `minimax_tts.py` | MiniMax T2A v2（`speech-2.8-turbo`，24k → 16k） |
| `qwen` | `qwen_tts.py` | 通义千问/百炼 `qwen3-tts-flash`（流式 SSE，24k → 16k） |
| `deepseek` | `tts/deepseek_tts.py`（内置） | DeepSeek TTS（如 `stella`/`tide`，取决于账号） |

每个适配器读取自己的 Key：

- 优先环境变量，其次本地 secrets 文件（默认路径是作者环境示例，请改成你的路径）；
- **不要**把 Key、token、账号信息写进代码或提交到 Git；
- 各模型、音色 ID 与价格以供应商控制台为准；音色建议用配置项/环境变量覆盖，示例默认值仅为演示；
- 各角色使用哪个音色由你的账号决定；公开示例不绑定真实角色与具体音色。

## 3. 角色路由

`voice_state.json` 由 DSH Go 插件 `local-stackchan-takeover` 写入，`auto_voice.py` 每次路由时读取：

- 读取 `enabled`、`sessionId`、`workspace`、`role`；
- `enabled=true` 且有 `sessionId` 时，通过语音桥 `/sessions` 解析当前工作区，再按 `takeover_policy.json` 映射角色与 TTS 引擎；
- `sessionId` 为空（新对话尚未发消息）时返回 `no-current-session`，忽略点屏录音/摸头/连续听路由；
- `enabled=false` 时所有语音路由停用。

`takeover_policy.json` 的 `workspaces` 把工作区路径映射到角色和引擎；把 `/workspace/role-a/b/c` 换成你自己的角色工作区。语音状态文件 `voice_state.json` 不要手写真实 session ID 到公开仓库。

### 多角色共用一台机器人

- 同一时刻只有“当前接管角色”拥有麦克风和喇叭；切换方式是在 DSH 里切到对应角色的对话（接管开启时插件自动跟随）；
- 回到旧对话时若 App 没重新上报，点一下状态条 `takeover-status` 对齐；
- 新对话没有会话时，插件会清空旧角色路由，状态条显示「开（无会话）」，不会把语音继续送给上一个角色；发第一条消息后自动对齐；
- 三个（或更多）角色共用同一份机器人技能和白名单，但每个角色有独立的 DSH 会话、记忆和 TTS 引擎；
- 这不是多方同时通话；若要多房间/多设备，需要多套网关/实例。

## 4. 控制口令

### 4.1 语音口令（自动兜底）

`auto_voice.py` 里保留开启/停止词匹配（用于 ASR 文本兜底）：

- 开启示例：「开启主动听」「打开主动听」「开始主动听」「开启主动聆听」「开主动听」；
- 关闭示例：「关闭主动听」「关掉主动听」「停止主动听」「停止主动聆听」「别听了」「不要听了」「不用听了」「先别听了」。

路径：

1. 点一下屏幕说「开启主动听」→ 识别文本进入 DSH 当前角色 → 角色回复 → TTS 播放 → `auto_voice` 自动进入连续听；
2. 连续听中说「关闭主动听」→ 识别文本进入角色 → 角色回复 → TTS 播放 → 退出连续听；
3. 角色如果自己调用了 `hands_free` 工具，同样生效；兜底只对语音（点屏录音/连续听）生效。

### 4.2 打字口令

在 DSH 角色对话里发送「开启主动听」/「关闭主动听」（或让角色理解的自然说法），流程由角色调用 `hands_free` 完成：

- **开启**：角色调用 `hands_free(action="start", reply="一句短回应")`；
  - 如果是打字请求：语音服务先等空闲，使用角色 TTS 播出 `reply`，静置 `STACKCHAN_HANDS_FREE_START_DELAY_S`（默认 0.8 秒）后 arm 连续听；
  - 如果是语音回合（`/health.voice_turn.waiting=true`）：只 arm，不重复读 `reply`，由语音循环读角色本轮最终回复；
- **关闭**：角色调用 `hands_free(action="stop", reply="一句短回应")`；
  - 先停麦；等语音服务空闲（若播放过语音，最长等约 30 秒）；再用角色声音读 `reply`；
  - 即使连续听已经被点屏停掉，也会读回复；
- `reply` 建议 ≤60 字（工具上限 200 字）；只是给打字请求播报用的口语短句；
- 角色必须先 `load_tools` 带上 `hands_free`；如果角色旧会话缓存了旧技能说明，可能只回文字不调用工具——让它重新加载 `stackchan-robot` 技能或新开对话。

## 5. 连续听 VAD 调参

文件：`hands_free_tuning.json`（网关**每个请求热读**，改后下一次监听生效，不用重启）：

```json
{
  "rms_threshold": 350,
  "voiced_rms_threshold": 350,
  "onset_frames": 2,
  "min_voiced_ms": 120,
  "silence_ms": 900,
  "wait_ms": 12000,
  "max_speech_ms": 25000,
  "pre_roll_frames": 5,
  "stall_s": 2.0
}
```

| 字段 | 含义 | 调整建议 |
|---|---|---|
| `rms_threshold` | 起录门槛（连续超过该值 `onset_frames` 帧才开始） | 过低会误触发环境声；过高会听不到（作者调试时曾把 800/6 帧调得太高导致只听不到人声） |
| `voiced_rms_threshold` | 起录后“有效有声”门槛 | 与 `rms_threshold` 一致最接近第一版行为 |
| `onset_frames` | 连续超过门槛的帧数（每帧约 60ms） | 2 帧（约 120ms）灵敏；6 帧过于严格 |
| `min_voiced_ms` | 整句至少有多少毫秒有效有声才接受 | 低值更宽松；用于过滤极短提示音 |
| `silence_ms` | 连续静音多久算说完 | 900ms 是作者最终使用的值；中途停顿多可试 1200–1500ms（听起来会稍慢） |
| `wait_ms` | 单次监听最长等待时间 | 12000ms；超时后重开一轮（用户会感觉“又开始录了”） |
| `max_speech_ms` | 单句最长录音 | 25000ms（作者调长后；仍受固件 listening 30 秒自动停限制，不建议直接拉到 30 秒） |
| `pre_roll_frames` | 起录前保留的帧数 | 5 帧左右，避免吞掉句首 |
| `stall_s` | 无音频帧多久视为 stall | 2.0s |

**调参原则**：一次只改一项，改完说一句完整的话测试；不行就恢复上一组值。当前值（350/350/2帧/120ms/900ms）是作者实测能稳定捕获人声、且 0.9 秒静音收尾的配置。停顿超过 0.9 秒仍会提前收尾。

更早的“调高门槛/加大最小有声时长”会导致说话仍然进不了 VAD、12 秒超时重开，所以不建议再往 800/6 帧方向调。

### 5.1 噪声过滤与长回复保护（`auto_voice.py`）

- **短语气词过滤**：ASR 文本去掉标点后只有 1–2 个字且全是「嗯/哦/啊/哇/呜/诶/哎/哈/喂…」这类纯语气词时，不提交给角色会话，只记 `ignored short interjection`；单句点屏和连续听都生效。正常句子不受影响（如「嗯，知道了。」「可能进不去。」），超过 2 字的重复语气词（如「哦哦哦哦哦」）也不会被拦。
- **stall 重试**：网关判断 `reason=="stalled"`（默认 `stall_s=2.0` 秒没收到设备音频）时不置 `interrupted`，不结束主动听，stall 收尾不发 `listen.stop`；`auto_voice.py` 从 `STACKCHAN_HANDS_FREE_STALL_RETRY_DELAY_S`（默认 0.8 秒）起指数退避到约 2 秒再请求监听。只有主动听期间正常收帧时设备发来的 `listen.stop` 才按点屏抢占结束；网关自己发出的 `listen.stop` 回显（少于 2 帧）和固件 listening 30 秒超时停听会被忽略。
- **长回复播放保护**：`/pcm` 返回时音频帧只是发完，设备可能还在播；下一轮 `listen.start` 会清空设备解码队列。`_hands_free_post_playback_delay_s()` 对 4 秒以内的回复保持 `STACKCHAN_HANDS_FREE_POST_PLAYBACK_DELAY_S`（默认 0.6 秒），超过 4 秒的部分每多 1 秒多等 0.4 秒，最多 +3.0 秒（13 秒音频约等 3.6 秒）。如果觉得接话太慢可以调小基础值，但长回复尾部被切的风险会上升。
- **Wi‑Fi 省电**：设备 `max_modem` 省电带来约 800ms TCP 抖动，是长回复断续/0 帧卡顿的主要原因；`send_pcm_stream` 推流期间和 `hands_free_gateway` 每次采集期间用 `self.wifi.set_power_save none` 租约（已有会话保持时跳过重复租约）；`auto_voice` 在 `/hands_free/start` 和 engaged 时后台调 `POST /hands_free_wifi_hold` 让整个会话保持 `none`，请求异步不阻塞监听、失败每秒重试，退出时显式恢复 `max_modem`。2026-12-19 真机复测：107 字长回复 17.28 秒 / 288 帧全部发完，无 stall/409/device-stop；开启主动听时角色回复播完约 16ms 即进入监听；结束时日志确认 `max_modem`。
- 固件长播放仍可能自身卡顿（音频任务超时）；关闭 Wi‑Fi 省电后仍可能听到轻微断续/杂音（推流开头无预缓冲或音量 100 失真），先按 `docs/TROUBLESHOOTING.md` 1.7 排查，必要时再抓 115200 串口日志或改固件。

## 6. 添加新角色/新音色

1. 在 `takeover_policy.json` 的 `workspaces` 加一项，设定工作区、`role`、`engine`；
2. 在 `auto_voice.py` 的默认路由/引擎映射中确认支持该 engine（现有的 moss/minimax/qwen/deepseek 已实现，其他需要自己加适配器）；
3. 在 DSH 里准备该角色的会话与工作区，打开接管并确认状态条显示正确角色；
4. 角色通过共享 `stackchan-robot` 技能获得工具使用规则；
5. 测试：打字「开启主动听」、语音「开启主动听/关闭主动听」、点屏中断、摸头、主动开口 `speak`。

## 7. 隐私提醒

- 麦克风音频会发给 ASR 供应商，回复文本会发给 TTS 供应商；请按当地法律/服务条款使用；
- 连续听和摸头只应在你明确同意、并且环境中的其他人知情时开启；
- 角色共享一台机器人时，不要把私密对话放在会被其他角色/会话接管的场景里；
- `STACKCHAN_ALIYUN_ASR_CONTEXT` 等热词可能被云端记录，不要放敏感名字。
