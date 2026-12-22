# 排障与踩坑记录

以下问题都是在实际调试中遇到过的；按现象查找即可。命令/路径均为示例，请按你的环境替换。

> 2.16 语音板的离线/普通话题不接/网关自动启动、2.16 遥控和拍照问题，分别见 [2.16-VOICE-BOARD.md](2.16-VOICE-BOARD.md) 第 8 节和 [2.16-REMOTE-CONTROL.md](2.16-REMOTE-CONTROL.md) 第 7 节。

## 1. 点屏/连续听相关

### 1.1 连续听一开始就断，只有提示音没有红点

- 现象：说/打字开启主动听后立刻停；
- 原因：网关下发 `listen.start` 后，设备进入监听会回发一个 `listen.start` 回显；早期实现把任何设备 `listen.start` 都当成“用户点屏抢麦”；
- 修复/现状：`esp32_client.py` 在连续听占用录音槽时忽略 `listen.start` 回显；设备 `listen.stop` 也会被固件回显（约 50ms 后，落在下一次监听刚开始、还没帧的时候），固件 listening 满 30 秒还会自己发 `listen.stop`；网关把少于 2 帧的停听和临近 30 秒超时的停听都忽略，只有主动听期间正常收帧时的设备 `listen.stop` 才按点屏抢占处理；
- 若复现：查看网关日志是否出现 `device-driven listen.start interrupted hands-free` 之类的旧日志，确认代码版本。

### 1.2 说完一句话它不收尾，12 秒后重新开录

- 原因通常是 VAD 门槛太高、起录连续帧数太多、或最小有声时长太长，人声进不了判定；
- 作者最终使用的参数是 `hands_free_tuning.json` 的 350 / 350 / 2 帧 / 120ms / 900ms；
- 不要同时大幅调高 `rms_threshold` 和 `onset_frames`；一次只改一项，改完说一句完整的话验证；
- 该文件是每请求热读的，改完不用重启。

### 1.3 偶尔会录到一声「哇」（1–2 字语气词）

- 多数是启动提示音、吹风筒/风扇等环境短音被灵敏的 VAD 捕获后，被 ASR 识别成「哇」「哦」「呜」等短语气词；
- 现在 `auto_voice.py` 在提交给角色前会过滤：去掉标点后只有 1–2 个字且全部是「嗯/哦/噢/喔/啊/呀/哇/呜/诶/欸/呃/额/唔/哎/唉/嘿/哼/哈/呵/喂/呐/嘛/哟/呦/咦/噫」时，记 `ignored short interjection` 日志并跳过，不进角色会话；正常句子（如「嗯，知道了。」）不拦；
- 已知边界：5 个字的「哦哦哦哦哦」等超过 2 字的重复语气词不会被这条规则拦住；若噪声会让 ASR 吐出更长的乱句，需要改用本地人声检测（VAD 模型）而不是继续调高音量门槛；
- 不建议为了挡噪声把 `rms_threshold` 调高到 800 或把 `onset_frames` 加到 6（会把正常说话一起挡住）。

### 1.4 说话中途停顿超过 0.9 秒，后半句被吞

- `silence_ms=900` 是“说完一句”的静音阈值；停顿较长时会提前结束本轮；
- 只改 `silence_ms` 到 1200–1500 可缓解，代价是正常说完后要多等一点才回复；
- 不要同时改动其他 VAD 参数；不行就恢复 900。

### 1.5 监听中按屏幕后，普通点屏录音失效

- 修复后监听中点屏会让设备发 `listen.stop`，网关中断连续听并释放录音槽；
- 如果仍然失效，检查是否有多套网关/语音进程同时占用麦克风（见 4.1）或录音槽没释放。
- 补充：主动听期间设备因卡顿回到 Idle 时，点屏可能被固件当成“开始单次录音”。现在网关收到无录音槽的设备 `listen.start` 会先查 `auto_voice /health` 的 `hands_free.armed`：为真就直接调 `/hands_free/stop`、下发 `listen.stop`，不启动单次录音；`auto_voice` 遇到 409「another recording slot is active」也会退出主动听，不会一秒一次空转。

### 1.6 长回复说到一半断掉，或者主动听自己结束

- 现象：角色回复较长（例如 10 秒左右）时声音中断；之后 `auto-voice.log` 出现 `hands_free stopped: microphone was taken over (stalled)`，主动听在用户关闭前就结束了；
- 原因一：网关 `/pcm` 返回时只代表 171 帧等音频已按实时节奏发完，不代表设备已经播完；固件在重新开始聆听时会调用 `EnableVoiceProcessing(true)` → `ResetDecoder()` 清空播放队列，如果马上发 `listen.start`，可能切掉长回复尾部；
- 原因二：旧逻辑把 `stall`（2 秒收不到设备音频帧）也置为 `interrupted=true`，`auto_voice` 把它当成“麦克风被抢”，直接结束整段主动听；
- 原因三：设备会回显网关发出的 `listen.stop`，以及固件 listening 满 30 秒会自行 `StopListening` 并回发 `listen.stop`；旧网关把这两种也当用户点屏抢占，直接结束主动听；
- 修复/现状：`hands_free_gateway.py` 的 `stalled` 不再置 `interrupted`，stall 收尾也不再发 `listen.stop`（设备保持 listening，下一次重试继续收帧）；忽略少于 2 帧的停听回显和临近 30 秒的固件超时停听。`auto_voice.py` 对 `stalled` 从 0.8 秒起指数退避（上限约 2 秒，日志带 attempt 次数）；长于 4 秒的回复播放后按音频时长追加等待（每多 1 秒 +0.4 秒，最多 +3.0 秒）；
- 说明：固件长播放本身可能卡顿（固件注释也提到长播放时音频任务超时）；若改动后仍断续，先看 1.7 的 Wi‑Fi 省电排查，再考虑改固件/抓串口日志；
- 如果打字/语音关闭时只听到一句很短的「好，关了。」：说明主动听在关闭请求前已经因 `stalled` 结束了，这是关闭确认句，不是长回复续播；现在 stall 会自动重试，应不会再提前结束。

### 1.7 长回复声音断续，卡一会儿冒出几个字

- 现象：回复语音断断续续；`auto-voice.log` 里 `hands-free played reply` 显示音频帧已全部发完，没有 `stalled`、409 或 `device-stop`（不是收帧失败或主动听结束）；
- 原因：机器人 Wi‑Fi 省电模式可能是 `max_modem`，modem sleep 的 DTIM 周期会带来约 800ms 的 TCP 抖动；上游固件的 `self.wifi.set_power_save` 工具说明里也写了这一点。上游只在姿态/灯带流里临时设 `none`，语音播放/监听原本没设；
- 修复/现状：`send_pcm_stream` 播放 TTS 期间临时 `acquire_wifi_power_save`；`hands_free_gateway.py` 每次采集也临时关闭（会话 hold 已生效或请求中时跳过，避免重复租约阻塞）；`auto_voice.py` 在 `/hands_free/start` 和 engaged 时后台调用 `POST /hands_free_wifi_hold`，整个主动听会话保持 `none`，请求异步不阻塞监听、失败每秒重试，退出时 release 显式恢复 `max_modem`。日志可见 `wifi-ps-hold` / `wifi-ps-acquire` / `wifi-ps-release`（正常空闲时 `previous=max_modem current=none`）；
- 注意：释放时必须显式指定恢复模式 `max_modem`。固件自己的音频通道切换可能把设备设成 `none`，此时租约记录的 `previous` 会变成 `none`，按 `previous` 恢复会把设备一直留在 `none`（虽不卡但更费电）。
- 12-19 真机复测：`/hands_free_wifi_hold` hold=true 返回 `previous=max_modem / current=none`，hold=false 返回 `current=max_modem`；主动听期间日志 `wifi-ps-hold` 生效、结束后 `wifi-ps-hold-release current=max_modem`。107 字长回复 17.28 秒 / 288 帧全部发完，无 stall/409/device-stop；开启主动听时角色回复播完约 16ms 后即进入监听（不再干等约 3 秒）。
- 但仍可能听到轻微断续/杂音：`send_pcm_stream` 按 60ms/帧实时节奏推流、开头没有预缓冲，手机或热点抖动超过约 60ms 就会断音（Opus 丢帧的补偿听起来像杂音）；设备音量 100 时小喇叭也可能失真。可以先降低音量试试；若仍有，可考虑开头先多发几帧建立 0.3–0.5 秒缓冲（会略增延迟），或接电脑抓 115200 串口日志查固件。
- 若仍断续且不是以上情况：说明可能是设备端播放/解码链路或固件的音频任务问题；这时需要接电脑抓 115200 串口日志，再考虑改固件刷机。

### 1.8 主动听一直显示在听、断网后不知道有没有停

- 连续听没有总时长上限；单轮录音受 `wait_ms`（默认 12 秒）和 `max_speech_ms`（默认 25 秒）限制，说完后自动开始下一轮。可在本机请求 `GET http://<HOST>:8768/health`，其中的 `hands_free` 给出 `armed`、`engaged`、`status`（`listening` / `recognizing` / `thinking` / `stopped`）；日志 `auto-voice.log` 也会写 `hands-free ...` 事件；
- 只有在这些情况下会退出：语音/打字说「关闭主动听」；当前对话不再是角色或切换了会话；监听中点屏/别的录音抢走麦克风；打开 2.16 遥控；
- 网络层监听请求失败时每秒重试；设备音频 stall 按约 0.8→2 秒退避重试，**没有次数上限**，因此断网时它可能还保持 `armed/listening` 等待，不会自动退出；
- 人工停止：监听中按屏幕、说/打字「关闭主动听」，或调 `POST /hands_free/stop`；确认状态回到 `stopped`。不放心就直接关设备/断电源；
- 断网重连、长时间连续运行尚未做完整实机长测，发现异常先手动停止再查日志。

## 2. 打字/语音开关相关

### 2.1 打字「开启主动听」没有任何反应

- 打字口令依赖角色调用 `hands_free` 工具（旧插件不再拦截打字口令）；
- 确认：
  1. 当前是角色工作区、接管已打开；
  2. 角色技能已加载新版 `stackchan-robot`（里面有 `hands_free` 用法）；
  3. 角色调用了 `load_tools` 并带上 `hands_free`；
  4. 网关与插件版本已重启加载。
- 角色旧会话如果缓存了旧版技能（曾写“只文字回应、不要调用工具”），可能只回文字；让它重读技能或新开对话。
- 看日志：`takeover.log` 应有 `guard-allow tool=hands_free`，`auto-voice.log` 有 `proactive speak`。

### 2.2 打字开/关时没有听到角色声音

- 开启：`hands_free` 处理器先 `/speak` 播 `reply`，再等 `STACKCHAN_HANDS_FREE_START_DELAY_S`（默认 0.8s）后 arm；若语音服务忙（409），会等待重试最长约 25 秒；
- 关闭：先 `/hands_free/stop`，等 idle 后 `/speak`；若之前有语音正在播放，要等它结束（最长约 30 秒）；
- 检查：
  - `auto-voice.log` 是否有 `proactive speak` / `played proactive speak`；
  - 角色是否把 `reply` 写进了工具参数（不是空的）；
  - 是否正在播放别的回复，导致超时（会返回 `说话失败：...` 或 `已停止监听，但说话失败...`）；
  - 机器人是否 connected、音量是否没被调到 0；
  - `/speak` 是否报 409（忙/正在主动听时拒绝）。

### 2.3 语音口令还能用吗？

- 能。`auto_voice.py` 保留语音口令兜底（点屏录音/连续听中的 ASR 文本匹配）；
- 角色调用 `hands_free` 与语音兜底是幂等的；语音请求时工具不会重复朗读 `reply`，而是由语音循环读角色最终回复；
- 打字口令没有兜底，必须依赖角色工具调用。

### 2.4 开启后“AI 还没说完就开始录”

- 打字开启路径已加等待：`/speak` 完成后默认等待 0.8 秒再 arm（`STACKCHAN_HANDS_FREE_START_DELAY_S` 可调，0–5 秒）；
- 语音开启路径由 `auto_voice` 播放完角色回复后再 arm，循环内每轮之后还有约 0.6 秒的 post-playback delay；
- 若仍觉得抢话，可把 `STACKCHAN_HANDS_FREE_START_DELAY_S` 调到 1.0–1.5 秒（仅影响打字开启）。

## 3. 状态栏 / 接管

### 3.1 新对话状态条显示「开 · 某角色」，点它没切回普通对话

- 原因：新对话还没发过第一条消息时没有 `sessionId`；旧实现碰到空 scope 既不更新会话，又弹出“已对齐当前对话”，旧角色路由继续生效；
- 修复：插件 `clearUnboundSession()` 在无 session 时清空 `sessionId/workspace/role`（保留 `enabled`）；状态条显示「开（无会话）」，点击提示「还没有会话，先发一句再对齐」；此时 `auto_voice` 路由为 `no-current-session`，不会继续把语音/摸头送给旧角色；
- 在对话里发送第一条消息后自动对齐；或者点已有对话的状态条对齐；
- 若状态条还显示旧角色：检查插件是否已重启加载（版本 0.3.4+）。

### 3.2 切回已打开的旧对话，状态没更新

- App 对缓存页面有时不主动上报 scope；在目标对话里点一下状态条（`takeover-status`）对齐；
- 或在目标对话发送一条消息，`user/message` 会触发插件跟随。

### 3.3 新对话里摸头/语音还会应声

- 正常修复后不会；确认状态条显示「开（无会话）」或普通对话；
- 如果仍应声，检查 `voice_state.json` 的 `sessionId` 是否还指向旧角色，以及网关/插件是否为新版。

## 4. 进程与重启

### 4.1 自检显示 gateways=2

- App 引擎刚重启时，旧网关进程可能尚未退出；等几秒重跑自检通常恢复 1 个网关；
- 若持续 2 个，检查是否有手动启动的网关/测试进程未关。

### 4.2 重启引擎后插件版本没更新

- DSH Go 原生插件的 `lib/` 代码改动需要用户在 App 的引擎页重启引擎；`package.json` 清单改动可能自动重读；
- 运行 `node --check`、检查 `takeover.log` 里最新的 `plugin-loaded` 版本；但注意手动跑插件检查器会写日志（见 4.3）。

### 4.3 手动运行插件检查器后，状态文件变成 `check-session`

- 插件检查器（`dsh-go-plugin/kit/bin/check.mjs` 等）在加载插件时会使用 `STACKCHAN_TAKEOVER_STATE/TAKEOVER_LOG/TAKEOVER_POLICY`；
- **如果手动运行时不带临时 env**，它会改写真实状态/日志文件；`selfcheck.py` 已用临时目录隔离；
- 若误发生：把 `voice_state.json` 恢复成当前 `sessionId/workspace/role`（或让 DSH 在目标对话重新对齐/发一条消息）。

### 4.4 重启后机器人和语音没连上

- 检查主机热点/局域网 IP 是否改变（示例配置中的 `192.168.1.100` 需替换为真实 IP）；
- 检查端口 8765/8766/8767/8768 是否监听；
- 检查 `auto_voice.py` 是否由网关拉起（`ps` 查看）；如没有，看网关日志 / `cordis.patch.yml` 的 `STACKCHAN_AUTO_VOICE_AUTOSTART`；
- 若手机热点尚未开启或绑定 IP 不在，`auto_voice.py` 会每 15 秒重建站点重试绑定，不会直接退出；开热点/IP 恢复后会自动监听（旧版重试会触发 aiohttp “Site already registered” 崩溃）；
- 设备热点密码/SSID 变更后可能需要重新配网；
- 如果设备连上了热点，但串口一直 `Activating...`、屏幕显示 xiaozhi.me 激活码：检查配网页 Advanced 的 Custom OTA URL 是否指向 `http://<HOST_IP>:8767/xiaozhi/ota/`，以及主机 `STACKCHAN_LOCAL_OTA_HOST` 是否绑定到机器人能访问的热点 IP。只填 WebSocket URL/token 不够。

### 4.5 状态条/胶囊显示不对

- 确认 `voice_state.json` 与当前对话匹配；点状态条对齐；
- 在普通工作区，接管插件不守卫工具但也不会把角色工具给出去。

### 4.6 切角色后头像不换 / 电量闪电不显示

- **切了对话要等几秒才换**：正常。网关每 0.5 秒轮询一次角色，切换后还要生成并加载 24 帧头像包；延迟几秒是预期行为，不是失败。
- **一直不换**：先看 `voice_state.json` 的 `role` 是否已经更新成目标角色；再确认该角色名在 `avatar_roles.json` 里有映射（拼写要完全一致）；映射里的生成脚本和输出包路径要存在。改过 `avatar_roles.json` 必须热重载网关才会重新读取。
- **普通对话 / 未映射角色不换**：这是设计行为，保持上一张头像；机器人接管关着也会正常跟角色换。
- **插着电却没有小闪电**：满电时充电芯片可能上报 `charging=false`，所以不能只看这个字段；网关会结合 `get_external_power_auto_off` 的 `discharging=false` 判断仍接着外接电源。还要确认你的生成脚本支持 `--charging` 并真的画出闪电。重新加载头像后网关会调用 `set_blink(true)` 重新开眨眼。
- **眨眼/位置轻微跳**：检查 12 张源图是否都是 4:3、同一姿势和大小、黑底白色描边，只让表情变化；不同源图混用不同裁剪时，整帧切换会跳。

## 5. 升级、依赖与环境

### 5.1 升级 stackchan-mcp 后功能失效

- `pip install`/升级会覆盖 `site-packages/stackchan_mcp`；本项目修改了多个文件，需要重新备份并覆盖 `src/stackchan_mcp/` 下的对应文件；
- 升级前记录版本（本项目基线 `stackchan-mcp 0.21.0`）；升级后跑自检并测试；
- 上游更新后接口可能变化，覆盖前先对照 diff。

### 5.2 依赖泄露/密钥暴露

- 如果不小心提交了 token/API key：立即在供应商后台吊销并替换，历史提交也要清理；
- 不要使用真实角色名、聊天内容、session ID、热点密码、MAC/IP 写教程/issue/截图。

### 5.3 没有字幕

- 本方案机器人屏幕显示头像/表情/状态，字幕需要改固件 UI；当前**不支持**字幕，看手机 DSH 对话即可；
- 如果你看到别人的方案有字幕，那是另一套固件/界面改造。

### 5.4 摸头/主动开口不工作

- 摸头 watcher 依赖 `notify.yml` 的 JSONL 路径与 `auto_voice` 的 `STACKCHAN_TOUCH_EVENTS_FILE` 一致；
- 只对当前接管角色生效；普通对话/接管关闭/忙时忽略；
- `speak` 只在当前接管角色、机器人 connected、语音服务空闲时成功；忙/正在听时 409，不要连续重试。

## 6. 仍存在的已知限制（作者环境）

- 无字幕；
- 1–2 字纯语气词（「哇」「哦」等）已过滤；更长的噪声乱句仍可能通过（未上本地 VAD 模型）；
- 长回复卡顿已针对 Wi‑Fi 省电做了临时关闭（含整段主动听保持）；如果设备端仍偶发断音/0 帧，属于固件音频链路，需要抓串口日志或改固件；
- 说话停顿超过 0.9 秒可能提前收尾；
- 同一时间只服务一个当前接管角色；
- 依赖主机常开（手机/电脑）；主机重启后设备需要重新连网关；
- 手机整机重启后的完整自启链路未做长期验证（App 重启已验证）；
- 上游/供应商模型、接口、音色名和价格可能变化。

---

## 附：提交公开仓库前的脱敏检查清单

- [ ] 无真实人名、角色名、私下称呼；
- [ ] 无聊天原文/截图/语音样本；
- [ ] 无 token、API Key、`sk-...`、账号、cookie、`.env` 真实值；
- [ ] 无真实 session ID（替换为 `session-REPLACE_ME` 等）；
- [ ] 无真实设备 MAC、热点 SSID/密码、公网/内网 IP；
- [ ] 无个人文件路径（工作区/角色目录）——统一为 `/workspace/role-a` 等占位；
- [ ] 检查 git 历史、commit author、注释和日志；
- [ ] 检查示例配置中没有从真实环境复制过来的默认值。
