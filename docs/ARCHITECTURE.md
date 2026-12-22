# 架构与数据流

> 本篇主要讲 StackChan 链路。2.16 语音板的独立链路、插件和端口见 [2.16-VOICE-BOARD.md](2.16-VOICE-BOARD.md)；2.16 遥控 StackChan 的许可/静音/拍照机制见 [2.16-REMOTE-CONTROL.md](2.16-REMOTE-CONTROL.md)。

## 1. 组件一览

| 组件 | 位置 | 职责 |
|---|---|---|
| StackChan 固件 | 设备侧（ESP32-S3） | 连接 WebSocket 网关，负责屏幕、舵机、灯、相机、麦克风和喇叭；支持小智协议以及程序下发的 `listen.start/stop` |
| stackchan-mcp 网关 | 主机 venv（`stackchan_mcp`） | 监听设备 WS（8765）、音频/采集 HTTP（8766）、本地 OTA（8767）；同时作为 DSH 的 stdio MCP server 暴露工具 |
| auto_voice.py | 主机工作区 | 接收设备音频 hook / 连续听采集，做 ASR、按当前接管角色路由 DSH 会话、TTS 合成并推送 PCM；管理连续听循环、摸头 watcher、主动开口 `/speak` |
| dsh-voice-bridge | DSH Cordis 插件 | 提供本机 HTTP `/dsh-voice-bridge-example/{sessions,say}`，把文本送进指定 DSH 会话并等最终回复；`auto_voice` 使用它 |
| local-stackchan-takeover | DSH Go 原生插件 | 维护当前对话/接管状态；显示输入框上方胶囊与状态条；用 `ctx.tools.guard` 限制机器人工具只给当前接管角色；新对话无会话时清空旧路由 |
| stackchan-robot 技能 | DSH skills 目录 | 告诉角色何时使用工具、如何开关连续听、边界与礼仪 |
| TTS 适配 | `minimax_tts.py` / `moss_tts.py` / `qwen_tts.py` | 各供应商的语音合成与重采样到 16 kHz 单声道 PCM |

## 2. 启动顺序

1. 主机启动 DSH 引擎；
2. DSH 的 MCP 管理器根据 `cordis.patch.yml` 启动 `venv/bin/python -m stackchan_mcp`（stdio MCP + WS 网关）；
3. 网关启动时：
   - 监听 8765（设备 WS）、8766（采集/播放）、8767（本地 OTA）；
   - 若 `STACKCHAN_AUTO_VOICE_AUTOSTART=1`，拉起 `auto_voice.py` 子进程（8768）；
4. 设备连接 `ws://<HOST>:8765/`，完成 hello / MCP 初始化；
5. `auto_voice.py` 启动摸头 watcher、worker、HTTP 服务，读取 `voice_state.json` / `takeover_policy.json`；
6. DSH Go 插件 `local-stackchan-takeover` 加载：读取状态与策略、注册工具守卫、显示胶囊/状态条；
7. 用户在 DSH 当前角色对话中打开「机器人接管」（或发一条消息让插件对齐当前会话）。

## 3. 接管与状态文件

`voice_state.json` 示例：

```json
{
  "enabled": false,
  "sessionId": null,
  "workspace": null,
  "role": null,
  "updatedAt": 0
}
```

- 初始示例是 `enabled: false`、`sessionId: null`：先在 DSH 里选好/对齐目标角色对话，再打开「机器人接管」，避免空会话得到 `no-current-session`；
- 插件在用户打开某个对话（发送消息、状态条挂载/点击）时，把当前 `sessionId` 写入状态文件；
- 当前聊天属于某个角色工作区时，`role` 为对应角色；普通工作区时 `role` 为 `null`；
- 关闭接管胶囊：`enabled=false`，所有角色工作区的 `mcp__stackchan__*` 工具调用被守卫拒绝；普通工作区不受守卫限制（作者环境里 `/root/workspace` 是管理会话）；
- **新对话无会话**：刚点开、还没发消息的新对话没有 `sessionId`。插件会清空 `sessionId/workspace/role`（保留 `enabled`），状态条显示「开（无会话）」，点击提示「还没有会话，先发一句再对齐」。此时 `auto_voice` 路由为 `no-current-session`，不会把摸头/语音继续路由到上一个角色；
- 发送第一条消息后，插件收到 `user/message`，重新对齐并解析工作区。

`takeover_policy.json`：

```json
{
  "workspaces": {
    "/workspace/role-a": { "role": "角色A", "engine": "moss" },
    "/workspace/role-b": { "role": "角色B", "engine": "minimax" },
    "/workspace/role-c": { "role": "角色C", "engine": "qwen" }
  },
  "allowedTools": [
    "load_tools", "speak", "hands_free", "take_photo", "move_head",
    "get_head_angles", "set_avatar", "set_mouth", "set_mouth_sequence",
    "set_blink", "set_led", "set_leds", "set_all_leds", "clear_leds",
    "get_status", "get_device_info", "get_touch_state", "get_off_timeout"
  ]
}
```

- `engine` 决定当前角色使用的 TTS 引擎；
- 白名单 18 项；`say`、`listen`、音量/亮度、网关配置、刷机、GPIO/I2C 等不开放；
- 守卫只在角色工作区内生效，并校验 `state.enabled === true`、当前 `sessionId` 匹配；
- 用户从另一个已打开过的旧对话切回来、App 未重新上报时：在目标对话里点一下状态条（`takeover-status`）即可对齐；或发送一条消息。

## 4. 语音链路

### 4.1 单句点屏录音

1. 设备端短触屏幕开始录音（设备驱动 `listen.start`）；
2. 网关开启 audio hook，把音频暂存；
3. 再点一下结束（`listen.stop`），网关把音频 POST 到 `auto_voice` 的 `/voice`；
4. `auto_voice`：ASR → 当前接管角色的 DSH 会话（通过 `dsh-voice-bridge /say`）→ 回复文本 → 当前角色 TTS → 推送 PCM 到网关 `/pcm` 播放。

### 4.2 连续主动听（hands-free）

- 启动：`hands_free` 工具或语音口令触发 `auto_voice` 的 `/hands_free/start`；循环等待空闲后进入听音；
- 每一轮：
  1. 调网关 `8766/hands_free_listen`，网关下发 `listen.start`，实时解码设备上传的 Opus 帧；
  2. 网关内能量 VAD 判断说话起止；
  3. 一句话结束后返回 PCM（或返回无语音/超时）；`stalled`（无音频帧）只重试、不结束主动听，重试间隔 0.8 秒起指数退避到约 2 秒；stall 收尾不发 `listen.stop`；只有主动听期间正常收帧时设备发来的 `listen.stop` 才算用户点屏抢占；
  4. `auto_voice` 做 ASR，丢弃 1–2 字纯语气词（如「哇」「哦」），再送 DSH → TTS → 播放；短回复后等约 0.6 秒，长于 4 秒的回复按音频时长每多 1 秒多等 0.4 秒、最多多等 3.0 秒，再开下一轮（避免下一轮 `listen.start` 清空设备未播完的解码队列）；
- 结束：语音口令（ASR 文本匹配「关闭主动听」等）或 `hands_free(action="stop")`；
- **回声/回显处理**：
  - 固件在收到服务端 `listen.start` 进入监听时，会再回发一个 `listen.start` 回显；网关不会把这个回显当作“用户抢麦”；
  - 用户监听中点屏时，固件发的是 `listen.stop`；网关据此中断 hands-free 并释放录音槽；但固件也会回显服务端发出的 `listen.stop`（约 50ms 后）， listening 满 30 秒也会自行 `StopListening` 发 `listen.stop`——网关忽略少于 2 帧的回显停听和临近 30 秒的超时停听；
  - 主动听已 armed/engaged 时，如果设备因卡顿回到 Idle、屏幕点按触发设备自发 `listen.start`，网关会先查 `auto_voice /health` 的 `hands_free.armed`：为真则不启动单次录音，直接调 `/hands_free/stop` 并下发 `listen.stop`；
  - **Wi‑Fi 省电**：设备 `max_modem` 省电会带来约 800ms TCP 抖动；TTS `/pcm` 推流和主动听采集期间用 `wifi.set_power_save none` 租约（已有会话保持/pending 时跳过重复租约），`auto_voice` 在 armed/engaged 时后台调 `POST /hands_free_wifi_hold` 让整个会话保持 `none`（异步请求、失败每秒重试，不阻塞监听），退出时显式恢复 `max_modem`；2026-12-19 真机复测：回复播完约 16ms 即进入监听，107 字长回复 17.28 秒 / 288 帧全部发完，无 stall/409，结束恢复 `max_modem`；但长回复仍可能有轻微断续/杂音，见 `docs/TROUBLESHOOTING.md` 1.7；
- VAD 参数热读 `hands_free_tuning.json`；当前默认见 README，设计目标是在灵敏度和抗噪之间偏向“先听得见”（阈值 350、连续 2 帧、静音 900ms）。

### 4.3 语音口令兜底

`auto_voice.py` 保留语音口令兜底：

- 单句录音的 ASR 文本匹配开启词（如「开启主动听」「开主动听」）→ 回复播放完后自动 arm；
- 连续听循环的 ASR 文本匹配停止词（如「关闭主动听」「别听了」）→ 回复播放完后退出循环。

即使角色因为技能缓存没有调用 `hands_free`，语音口令仍可开关连续听。**打字口令没有兜底**，依赖角色调用 `hands_free` 工具。

## 5. 角色工具体系

- MCP 工具通过 `load_tools` 按需加载（`toolLoading: on-demand`）；
- 角色可调用白名单内的工具：`get_status`、`get_head_angles`、`move_head`、`set_avatar`、`set_blink`、`set_mouth*`、`set_led*`、`clear_leds`、`take_photo`、`get_device_info`、`get_touch_state`、`get_off_timeout`、`speak`、`hands_free`、`load_tools`；
- `speak`（主动开口，≤200 字）通过本机 `auto_voice` 的 `/speak` 用当前角色声音播报；
- `hands_free` 负责开关连续听：
  - 参数：`action`（`start` / `stop`），`reply`（一句自然短回应，建议 ≤60 字、上限 200 字）；
  - 实现位于 `stdio_server.py`，通过 `/health` 的 `voice_turn.waiting` 判断当前请求是否来自语音回合：
    - 是从语音桥来的：只调 `/hands_free/start|stop`，由语音循环自己朗读角色的最终回复（不重复读 `reply`）；
    - 是打字来的：`start` 先等语音服务空闲，调 `/speak` 朗读 `reply`，等待 `STACKCHAN_HANDS_FREE_START_DELAY_S`（默认 0.8s）后调 `/hands_free/start`；`stop` 先停麦，等空闲后再 `/speak` 读 `reply`；最长等待约 25–30 秒，409 会轮询重试；
  - 只有 `start` 检查设备 `connected`。

## 6. 摸头与触摸

- 设备触摸事件写入 JSONL（`notify.yml` 配置）；
- `auto_voice.watch_touches` 监听文件末尾新增事件；仅对当前接管角色生效；
- 角色当前忙/未接管/普通工作区时忽略；
- 触摸会作为一条提示送进 DSH 会话，回复自动用角色声音朗读（失败有兜底文本）。

## 7. 自定义补丁位置

`src/stackchan_mcp/` 包含从上游 stackchan-mcp 0.21.0 修改的文件；覆盖到 venv 的 `stackchan_mcp` 包后，主要新增/修改：

- `gateway.py`：随网关自动拉起/停止 `auto_voice.py`、本地 OTA、按角色切换头像 + 电池/充电图标刷新；
- `capture_server.py`：音频 hook、`/pcm`、`/hands_free_listen`、`/hands_free_wifi_hold`；
- `stdio_server.py`：MCP 工具、`speak`、`hands_free` 等；
- `esp32_client.py` / `audio_stream.py`：音视频路、录音槽、listen 回显与打断、点屏停止主动听、安全限位；
- `stt/*`、`tts/*`：阿里云 ASR / DeepSeek TTS 等适配；`tts/orchestrator.py` 的 `send_pcm_stream` 会临时关闭设备 Wi‑Fi 省电；
- `wifi_power_save.py`：Wi‑Fi 省电 ref-count 租约；`release_wifi_power_save` 支持显式 `restore_mode`（语音链路传 `max_modem`）；
- `follow_pose_stream.py`：姿态流与安全范围；
- `audio_input_hook.py` / `capture_server.py` 等设备驱动录音转发。

其他工作区脚本：`auto_voice.py`（语音路由/连续听）、`hands_free_gateway.py`（连续听采集/VAD/中断）、`minimax_tts.py`、`moss_tts.py`、`qwen_tts.py`、`make_role_avatar.py`（按角色头像生成模板，复制后改 `SRC`/`DEFAULT_OUT`）、`make_cute_avatar.py`（可选头像）、`selfcheck.py`（环境自检）。

### 7.1 角色头像与电量图标

- `STACKCHAN_AVATAR_ROLE_MAP` 指向 `avatar_roles.json`，把 `voice_state.json` 里的 `role` 映射到生成脚本和 24 帧（16 表情）输出包；
- 网关的 `_battery_avatar_loop` 每 0.5 秒读角色，角色变为映射内的角色时调用对应脚本 `--battery N --out PATH [--charging]` 生成 24 帧包并 `load_avatar_set`，随后 `set_blink(true)`；
- `role` 为空或不在映射里时保持上一张；接管开关不影响头像切换；
- `STACKCHAN_AVATAR_STATE`（默认 `avatar_state.json`）记录上次头像角色，网关重启后尽量恢复；
- 电量图标按“是否接着外接电源”显示充电闪电：`get_device_info.battery.charging=false` 也可能是满电仍插电，需结合 `self.power.get_external_power_auto_off` 的 `discharging` 判断；生成脚本必须支持 `--charging` 并实际画出闪电；
- 电量刷新默认每 30 秒一次，只在角色/电量/外接电源变化时重新生成；改 `avatar_roles.json` 需热重启网关，改素材/生成脚本不需要。

## 8. 关键状态与接口

- `GET /health`（8768）：返回 `ok`、`features`、`queued`、`busy`、`voice_turn`、`hands_free`、`mode`、`takeover_session`、`workspace`、`role`、`backend`、`tts_engine` 等；
- `voice_turn`：`{waiting: bool, session_id: str|null}`，在 `dsh-voice-bridge /say` 等待回复期间为真；
- `POST /speak`：朗读一句；忙/队列非空/主动听中返回 409；
- `POST /hands_free/start|stop`：连续听开关；
- 设备 WS：8765；音频/采集：8766；OTA：8767。
- 头像相关文件：`avatar_roles.json`（角色→生成脚本/输出包）、`avatar_state.json`（上次头像角色）；头像图片与生成素材不随仓库分发。
