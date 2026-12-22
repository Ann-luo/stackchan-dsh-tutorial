# StackChan × 2.16 语音板 × DeepSeek Harness：把桌面机器人和随身语音板接成本地多角色语音终端

这是一个“折腾记录 + 可照着做”的开源仓库：把 M5Stack 的 StackChan（CoreS3）和微雪的 2.16 随身语音板接到手机上的 DeepSeek Harness（DSH），让它们成为当前对话角色的**耳朵和嘴**。**两块设备是独立的**：下面先是 StackChan 的主教程，2.16 语音板篇在 [docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md)，可选联动在 [docs/2.16-REMOTE-CONTROL.md](docs/2.16-REMOTE-CONTROL.md)。

**先选阅读路线：**

- **只玩 StackChan 机器人**：读本文件的 StackChan 部分（准备 → 刷机 → 5.2–5.7 → 使用）。不需要安装 2.16 的 `local-voice-board` / `local-voice-gateway`。
- **只玩 2.16 语音板**：不需要 StackChan 硬件，也不刷 StackChan 固件，`stackchan-mcp` 网关 / `auto_voice.py` 这组（5.2/5.3/5.6/5.7）可以跳过；装 `dsh-voice-bridge`（5.4A）、`local-stackchan-takeover`（5.4B，没有机器人也装，它负责记录当前对话），再装 2.16 用的 `local-voice-board` / `local-voice-gateway`，然后跟 [docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md) 走。
- **两块设备都玩**：先把任意一块单独跑通，再加 5.8（2.16 语音板）和 5.9（2.16 遥控 StackChan）；两台设备的 8765/8768 与 8791 互不占端口。

**StackChan 部分支持：**

- 点击屏幕说一句 → 语音识别 → 当前角色回复 → 用该角色自己的 TTS 声音播放；
- **连续主动听**：语音说「开启主动听 / 关闭主动听」，或直接打字「开启主动听 / 关闭主动听」；
- 三角色（可扩展）轮流接管：同一台机器人同一时刻只跟随当前打开的 DSH 对话；
- 角色可以通过 MCP 工具控制转头、表情、灯、拍照、主动说一句，以及开关连续听；
- 摸头互动、主动开口、状态栏/胶囊显示控制权。
- 抵抗短噪声：1–2 个字的纯语气词（如「哇」「哦」「呜」「嗯」）在提交给角色前会被丢弃，不会变成角色会话里的一轮用户消息。

**2.16 语音板部分（新增）支持：**

- 微雪 ESP32-S3-Touch-AMOLED-2.16 按键说话 → 当前角色回复 → 角色音色从 2.16 喇叭播放；普通话题不接；
- 可选 2.16 屏幕 Q 版表情（3 组 × 7 类）、App「设备」面板、随 DSH 引擎自动启停 2.16 网关；
- 可选 2.16 遥控 StackChan：2.16 当耳朵和嘴，StackChan 静音只做身体动作，拍照另有独立开关。

> **重要说明**
> 1. 这是一个非官方 DIY 项目，不保证与未来的 StackChan 固件、2.16 固件、DSH 版本兼容。
> 2. 文字/语音会经过你选择的 ASR / TTS 云服务，请自行确认隐私与费用。
> 3. **不要**把真实 token、API Key、session ID、热点密码、设备 MAC、个人工作区路径提交到仓库；本仓库已脱敏，示例配置均需替换成你自己的值。
> 4. 本方案**没有字幕**：机器人屏幕显示头像，文字内容看手机上的 DSH 对话即可。字幕需要改固件/UI，不在本仓库范围内。
> 5. 刷机部分需要 Windows/Linux 电脑配合。StackChan 刷机章节和 2.16 的电脑端刷机/调试都已按 Windows + esptool 5.7.0 实测补全：StackChan 见 [docs/FLASHING.md](docs/FLASHING.md)，2.16 见 [docs/FLASHING_216.md](docs/FLASHING_216.md)。不同硬件/固件版本仍请以官方 release 为准。

---

## 使用边界与责任（先读）

- 本项目是个人非官方教程和折腾记录，不隶属于 M5Stack、xiaozhi-esp32、DeepSeek/DSH、StackChan 或任何语音/云服务商，也不代表它们；商标和第三方组件归各自所有者。
- 本项目按 **MIT License** 以 **AS IS** 提供（见 [LICENSE](LICENSE)），不提供任何明示或默示担保。刷机、改固件、改插件有风险，可能导致设备变砖、数据丢失、失去保修或账号/服务异常；请先完整备份，按自己的硬件和版本核对命令，后果由操作者自行承担。作者不承诺技术支持、远程代刷或设备维修。
- 录音、拍照、语音识别/合成会把声音和画面送到第三方或本地服务。机器人放在公共区域或他人附近时，必须提前告知并取得合法授权。不得用于偷录、偷拍、监视、骚扰、冒充或其他违法/侵权用途；遵守当地法律、平台规则和他人隐私。
- 不要把 WebSocket 网关、MCP、语音服务、本地 OTA 或设备控制接口暴露到公网；不要关闭鉴权；不要使用默认 token；不要把真实 token、API Key、热点密码、会话 ID、设备 MAC、个人路径或含隐私的截图发到 Issue/PR/仓库。
- 第三方 ASR/TTS/模型、DSH、StackChan、固件及其上游项目各有自己的许可证、条款、费用和可用性；本项目不替代它们，也不对其收费、封号、变更或故障负责。
- Issue/PR 只用于可复现的问题和明确的改进，不保证及时响应；提交前请脱敏。如果你不接受以上任何一条，请不要使用或复制本仓库。

---

## 1. 成品能做什么

- 三个（或更多）角色共用一台 StackChan，每个角色有自己的 DSH 会话和 TTS 音色；
- 在 DSH 里打开「机器人接管」后，机器人只跟当前对话的角色走；
- 点一下屏幕开始单句录音，再点一下结束；或者说/打字「开启主动听」进入连续对话；
- 连续听说完一句约 0.9 秒自动收尾，角色回复时不会录到自己的声音；
- 短促噪声（1–2 字纯语气词）会被过滤掉，不会触发角色回复；暂时收不到设备音频（stall）会等待后重试，不会直接结束主动听；
- 长回复播放完会多留一点时间，避免下一次开始听时切掉回复尾部；
- 监听中按屏幕会中断监听并释放麦克风；
- 摸头会触发当前角色的语音回应；角色也可调用 `speak` 主动开口；
- 可选：每个角色一套 24 帧（16 表情）上半身头像包；切换角色对话时头像自动跟着换，右上角显示电量/充电闪电，换完自动恢复眨眼；详见 [docs/16-EXPRESSIONS.md](docs/16-EXPRESSIONS.md)；
- 角色调用机器人工具受白名单保护，`say`/`listen`、网关配置、GPIO/I2C、刷机等不开放。

**2.16 语音板部分（第二块设备）**

- 按 2.16 最左侧 BOOT 说话，当前打开的 DSH 角色通过 2.16 的喇叭回话；普通话题不接，不会回退到默认角色；
- 2.16 语音板可以有自己的 ASR/TTS 配置和角色音色，和 StackChan 的 `auto_voice.py` 是两套进程；
- 可选：2.16 的 Q 版 7 类表情、App「设备」面板（2.16 开关/在线/电量/音量/亮度）、自动启停 2.16 网关；
- 可选：在 2.16 当前语音轮次里遥控 StackChan（转头/表情/灯），StackChan 静音；拍照要另开小开关，详见 [docs/2.16-REMOTE-CONTROL.md](docs/2.16-REMOTE-CONTROL.md)。

## 2. 你需要准备什么

| 项目 | 说明 |
|---|---|
| 机器人 | M5Stack StackChan（CoreS3 / ESP32-S3），带舵机、屏幕、麦克风、喇叭 |
| 刷机电脑 | Windows 或 Linux；用于备份原厂 Flash、刷 `kisaragi-mochi/stackchan-mcp` 固件（见 [docs/FLASHING.md](docs/FLASHING.md)） |
| 2.16 语音板 | 微雪 ESP32-S3-Touch-AMOLED-2.16（可选带电池版）；官方小智固件；备份、刷机、配网/OTA 见 [docs/FLASHING_216.md](docs/FLASHING_216.md) |
| 主机 | 一台 Android 手机（DSH Go + 引擎 + Ubuntu proot），或一台 Linux 机器；必须能常开并和机器人处在同一 2.4GHz 局域网/热点 |
| DSH | DeepSeek Harness App/引擎（本项目在 2026-12 的版本上开发；参考环境为 DSH Go 2.0.0 / 引擎 0.3.0-rc.2） |
| Python | 3.12（本项目使用 Android Ubuntu proot 内的 Python 3.12） |
| 账号/Key | DashScope（ASR，以及可选的 Qwen TTS）、DeepSeek（可选 TTS / 文本）、MiniMax、MOSS 等，按你启用的引擎准备 |
| 网络 | 2.4GHz Wi-Fi 或手机热点；热点/局域网 IP 固定更省心；手机热点密码变更后可能需要给机器人重新配网 |

> 当前仓库不包含固件二进制；固件来自上游项目：
> <https://github.com/kisaragi-mochi/stackchan-mcp>（镜像基于 xiaozhi-esp32）。请按上游 README 与你实际到手的硬件操作。
>
> 2.16 语音板使用官方小智固件，电脑端刷机/调试部分单独放在 [docs/FLASHING_216.md](docs/FLASHING_216.md)；仓库不包含 2.16 固件或官方资源包二进制。

## 3. 整体架构

```
┌────────────────────┐   WebSocket :8765    ┌───────────────────────────┐
│ StackChan 固件      │◀────────────────────▶│ stackchan-mcp 网关 (Python)│
│ (xiaozhi / stackchan│                      │  · MCP 服务 (stdio)        │
│  mcp firmware)      │   HTTP :8766          │  · 音频采集/回传            │
│  · 屏幕/舵机/灯/相机 │◀────────────────────▶│  · 本地 OTA :8767          │
└────────────────────┘                       └────────────┬──────────────┘
                                                          │ stdio MCP
                                                          ▼
                                               ┌───────────────────────────┐
                                               │ DSH 引擎 + 当前角色会话     │
                                               │  · MCP 工具（受接管守卫）   │
                                               │  · dsh-voice-bridge 插件    │
                                               │  · local-stackchan-takeover │
                                               └────────────┬──────────────┘
                                                            │ HTTP /say（voice bridge）
┌────────────────────┐   HTTP :8768           ┌────────────▼──────────────┐
│ auto_voice.py 语音  │◀──────────────────────▶│ 语音桥 / 路由 / TTS / ASR   │
│ 服务（常驻子进程）  │   /voice /speak         │ 按当前接管角色选择音色       │
│ · ASR / TTS 适配    │   /hands_free/*         └───────────────────────────┘
└────────────────────┘
```

**端口、调用方、绑定地址与凭据（可在配置中修改）：**

| 端口 | 谁来连 | 默认绑定 | 凭据与说明 |
|---|---|---|---|
| 8765 | StackChan 设备 ↔ stackchan-mcp 网关 | `HOST`，默认 `0.0.0.0`（所有本地 IPv4 接口） | 设备侧 Gateway Token = 主机 `STACKCHAN_TOKEN`（或 `BEARER_TOKEN`）；只给设备连 |
| 8766 | 设备录音上传 `/capture`、`auto_voice` 回放 `/pcm`、头像推送、连续听采集 `/hands_free_listen` | 同 `HOST`（默认 `0.0.0.0`） | capture 用 `VISION_TOKEN`，未设时回退 `STACKCHAN_TOKEN`；`/pcm` 用 `STACKCHAN_PCM_TOKEN`，未设时回退 `STACKCHAN_TOKEN` |
| 8767 | StackChan 设备拉本地 OTA | **只绑** `STACKCHAN_LOCAL_OTA_HOST`（未设则关闭） | 无鉴权的最小 OTA 响应；只在可信热点/局域网使用，禁止公网映射；不用就别设这个变量 |
| 8768 | 网关 / `auto_voice.py` 子进程；设备音频 hook 回调 | `STACKCHAN_AUTO_VOICE_HOST`（模板示例 `192.168.1.100`，换网段时必须改） | 语音接口用 StackChan 网关 token；`/health` 带诊断状态。必须和 `STACKCHAN_AUDIO_HOOK_URL` 的主机一致 |
| 8791 | 2.16 语音板 ↔ `voice-terminal` | `config.json` 的 `bindHost`（示例 `0.0.0.0`） | `boardToken`；只在可信 LAN/热点 |
| 3080 | `auto_voice.py` / `voice-terminal` → DSH 本机 Web 语音桥 | DSH Web 本机 `127.0.0.1` | `x-voice-bridge-token`（语音桥 `.token`，和 StackChan 网关 token 不是同一个） |

> `0.0.0.0` 只是“监听本机所有 IPv4 接口”，不等于公网可达；但如果你做了端口映射，或在不可信网络里使用，就会被其他设备访问。尽量把 `HOST` / `STACKCHAN_AUTO_VOICE_HOST` 限定到热点或局域网地址，至少不要把这些端口转发到公网。

**身份与路由：**

- DSH 当前打开的对话 + 「机器人接管」开关会写入 `voice_state.json`（`enabled`、`sessionId`、`workspace`、`role`）；
- `auto_voice.py` 根据 `voice_state.json` 找到当前角色、对应 DSH 会话和 TTS 引擎；
- DSH Go 原生插件 `local-stackchan-takeover` 负责：跟随当前对话、机器人工具守卫、状态栏/胶囊、以及新对话无会话时清空旧路由；
- 角色只能使用白名单工具（白名单外的工具默认拒绝；特别地 **不开放原始 `say`/`listen`**）。

**2.16 语音板（独立链路，见 [docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md)）：**

```
2.16 语音板（官方小智固件）
        │  WebSocket :8791
        ▼
voice-terminal（Node 网关；local-voice-gateway 随 DSH 引擎启停）
  · ASR / TTS / 角色路由 / 2.16 设备控制
        │  HTTP /say（DSH 本机语音桥）
        ▼
DSH 当前角色会话（角色工作区匹配 roleRouting）
```

- 2.16 也读 `local-stackchan-takeover` 维护的 `voice_state.json`，但它**不需要 StackChan 硬件**；只跑 2.16 时也要装这个插件来记录当前对话角色；
- 2.16 的网关、插件和配置在 [docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md)；StackChan 原链路和 2.16 互不占端口；
- 2.16 遥控 StackChan 是额外联动：2.16 每轮语音发放 180 秒临时许可，`local-stackchan-takeover` 守卫只放行身体动作，StackChan 的 `auto_voice.py` 同时静音；详见 [docs/2.16-REMOTE-CONTROL.md](docs/2.16-REMOTE-CONTROL.md)。

## 4. 仓库结构

```
README.md                        本文件（总教程）
LICENSE                          MIT（本仓库自有代码）
licenses/                        上游第三方许可证（stackchan-mcp 等）+ voice-terminal 许可说明
docs/
  ARCHITECTURE.md                组件、协议、启动顺序、状态机
  VOICE_AND_ROLES.md             ASR/TTS、音色、命令行/打字口令、VAD 调参
  TROUBLESHOOTING.md             踩坑与排障（含状态栏无会话、回声、重启瞬态）
  FLASHING.md                    刷机、备份、配网和本地 OTA（已补全）
  2.16-VOICE-BOARD.md            2.16 语音板接入 DSH（第二块设备）
  2.16-REMOTE-CONTROL.md         2.16 遥控 StackChan + 独立拍照开关（可选联动）
  FLASHING_216.md                2.16 电脑端刷机/调试（备份、刷写、配网、恢复）
config/
  cordis.patch.example.yml       DSH profile 的 MCP 配置示例（需替换占位符）
  takeover_policy.example.json   角色工作区/白名单示例
  voice_state.example.json       接管状态示例
  avatar_roles.example.json      角色 → 头像生成脚本/输出包映射示例
  notify.example.yml             摸头 JSONL 通知配置示例
  hands_free_tuning.json         连续听 VAD 参数
  voice_terminal.example.json    2.16 voice-terminal 配置示例（含 DSH/角色路由）
src/
  stackchan_mcp/                 需要覆盖进 stackchan-mcp venv 的 14 个修改文件
  stackchan_voice/               语音服务、TTS 适配、连续听网关、头像生成模板、自检（脱敏）
  stackchan_voice/tests/         离线测试
  dsh-voice-bridge/              DSH 语音桥插件（Cordis）
  local-stackchan-takeover/      DSH Go 原生接管插件（含 2.16 遥控守卫）
  local-voice-board/             DSH Go 原生「设备」面板插件（2.16 + StackChan）
  local-voice-gateway/           随 DSH 引擎启停 2.16 voice-terminal 的插件
  voice_terminal/                2.16 网关新增文件、Q 脸脚本、测试和安装说明
  skills/stackchan-robot/        共享给角色的技能说明
  skills/voice-board-216/        2.16 语音板换表情技能
patches/
  firmware-16faces.patch         16 表情固件补丁
  voice-terminal-dsh-216.patch   2.16 voice-terminal 的 DSH/角色路由/遥控补丁
```

> 路径说明：脚本和示例配置里出现的 `/root/workspace/...` 只是作者环境下的**通用示例路径**；请按你的安装位置统一修改。角色工作区、角色名、会话 ID 等全部是占位符。

## 5. 快速开始

### 5.1 刷机与配网（先备份，再刷 merged-binary）

完整命令、校验、本地 OTA 和失败恢复见 [docs/FLASHING.md](docs/FLASHING.md)。最少记住这几点：

- 设备：M5Stack StackChan（CoreS3、ESP32-S3R8、16MB Flash、8MB PSRAM）；
- **擦除前必须过一遍集中停止条件**：板型/容量、独立备份与大小、固件下载 SHA256、稳定供电、串口占用、Secure Boot/加密状态——任一项不符就停止；详见 [docs/FLASHING.md](docs/FLASHING.md) 第 3 节；
- 目标固件：`kisaragi-mochi/stackchan-mcp` 的 `firmware-v1.18.0`（基于 xiaozhi 2.2.6）；先核对 release 页的文件名和 SHA256，第一次整包只用 `merged-binary.bin` 写 `0x0`；
- 刷机前**必须完整备份 16MB 原厂 Flash**，确认大小 `16,777,216` 字节并记下校验值；**不要先擦除再备份**；
- 确认未开启 Secure Boot / Flash 加密；不要开启；
- 清空重装时先 `erase_flash` 再 `write_flash 0x0 merged-binary.bin`；`xiaozhi.bin` 写 `0x20000` 是保留 NVS 的应用更新，首次不要混用；
- 首次启动会开 `Xiaozhi-XXXX` 开放热点，手机连上后打开 `http://192.168.4.1`。在 **Advanced** 页填 WebSocket 网关、token 和 **Custom OTA URL**；主机侧要设置 `STACKCHAN_LOCAL_OTA_HOST=<HOST_IP>`，让本地 OTA stub 监听 8767。只填 WebSocket 地址/token 不填本地 OTA，会卡在 xiaozhi.me 激活；
- 设备 OTA 地址示例：`http://<HOST>:8767/xiaozhi/ota/`；WS 网关：`ws://<HOST>:8765/`。

### 5.2 安装 stackchan-mcp 与覆盖补丁

在主机（手机 Ubuntu proot 或 Linux）上：

```bash
mkdir -p /root/workspace/tools
cd /root/workspace/tools/stackchan-mcp

# 1) 创建虚拟环境并安装指定版本
python3 -m venv venv
venv/bin/pip install -U pip
venv/bin/pip install "stackchan-mcp==0.21.0"

# 2) 覆盖本仓库提供的 14 个修改文件
#    用 venv 里的 Python 推导实际 site-packages 路径，不要手写版本号
SITE="$(/root/workspace/tools/stackchan-mcp/venv/bin/python -c 'import sysconfig; from pathlib import Path; print(Path(sysconfig.get_paths()["purelib"]) / "stackchan_mcp")')"
cp -r /path/to/repo/src/stackchan_mcp/. "$SITE"/

# 3) 系统依赖（语音编解码）
#    Debian/Ubuntu 需要 libopus0；若你的环境已装可跳过
sudo apt-get update && sudo apt-get install -y libopus0

# 4) 放入语音服务、摸头事件配置与工具文件
cp /path/to/repo/src/stackchan_voice/*.py /root/workspace/tools/stackchan-mcp/
cp /path/to/repo/src/stackchan_voice/hands_free_tuning.json /root/workspace/tools/stackchan-mcp/
cp /path/to/repo/config/notify.example.yml /root/workspace/tools/stackchan-mcp/notify.yml
# 把 notify.yml 里的 jsonl.path 改成和 .env/配置里的 STACKCHAN_TOUCH_EVENTS_FILE 同一个绝对路径

# 5) 语音离线测试（selfcheck 会从这里运行）
mkdir -p /root/workspace/tools/stackchan-mcp/logs
mkdir -p /root/workspace/tools/stackchan-mcp/tests
cp /path/to/repo/src/stackchan_voice/tests/*.py /root/workspace/tools/stackchan-mcp/tests/
```

> **升级注意**：重新 `pip install` / 升级 `stackchan-mcp` 会覆盖 `site-packages` 里的修改文件。升级前先备份、对照 `src/stackchan_mcp/` 重贴，并运行自检。本项目写于 `stackchan-mcp 0.21.0`。

测试文件对应关系（只复制顶层脚本会漏掉测试，自检会报 SKIP/缺失）：

| 仓库里的测试 | 放到哪里 | 谁运行 |
|---|---|---|
| `src/stackchan_voice/tests/*.py` | `<stackchan-mcp>/tests/` | `selfcheck.py` |
| `src/local-stackchan-takeover/tests/typed_hands_free_plugin_test.mjs` | 插件安装目录的 `tests/`（或复制到 `<stackchan-mcp>/tests/`） | `selfcheck.py` |
| `src/voice_terminal/tests/*.mjs`、`src/dsh-voice-bridge/test-bridge.mjs` | 各自插件/网关目录，随 2.16 安装 | 手动运行（2.16 篇） |

### 5.3 配置 DSH MCP 与语音服务

1. 复制 `config/cordis.patch.example.yml` 中 `mcp-stackchan` 的 `env` 到你的 DSH profile 的 `cordis.patch.yml`，替换：
   - `${credential:...}` 为你自己的凭据引用，或改成明确的环境变量；
   - `/root/workspace/...` 为你的实际路径；
   - `192.168.1.100` 为你的主机 IP（手机热点/局域网地址），并且 **`STACKCHAN_LOCAL_OTA_HOST`、`STACKCHAN_AUDIO_HOOK_URL`、`STACKCHAN_AUTO_VOICE_HOST` 三处主机必须是同一个本机地址**；换网段时三处一起改，否则语音服务可能绑定失败、机器人也连不回本地 OTA；
   - `STACKCHAN_AUTO_VOICE_HOST` 还可以设为 `0.0.0.0` 监听所有接口（注意别暴露到公网）；`STACKCHAN_AUTO_VOICE_PORT` 默认 8768；
   - `STACKCHAN_AUTO_DSH_SESSION` 为你的角色会话 ID（旧版 env 兜底；接管开启后通常由状态文件动态路由）。
2. 准备 **StackChan 网关 token** 文件（权限 0600）：`/root/workspace/tools/stackchan-mcp/token`，内容与机器人配置里的网关 token 一致；不要把真实 token 提交到 Git。注意它和语音桥 token（5.4A）是两套不同的凭据。
3. ASR/TTS Key 放本地 secrets 文件或使用 `${credential:...}` 引用；示例配置中只出现占位符。
4. 确认 `STACKCHAN_AUTO_VOICE_AUTOSTART=1`，这样网关启动时会自动拉起 `auto_voice.py`。
5. 确认 `STACKCHAN_NOTIFY_CONFIG` 指向的 `notify.yml` 已按 5.2 复制，且其中的 `jsonl.path` 与 `STACKCHAN_TOUCH_EVENTS_FILE` 是同一个路径；不启用摸头事件时可以不配这两项，自检会把该项标为 SKIP。

启动 DSH 后，网关默认监听 `0.0.0.0:8765`（`HOST` 没改时），设备重连；`get_status` 应返回 `connected: true`，工具数量约 49（加上自定义工具）。

### 5.4 安装两个 DSH 插件

**A. `dsh-voice-bridge`（Cordis 插件，本地语音桥）**

- 源码在 `src/dsh-voice-bridge/`；它把 `/dsh-voice-bridge-example/{ping,sessions,say}` 注册到 DSH 本机 Web 服务（仅监听 127.0.0.1），使用 `x-voice-bridge-token` 请求头校验。
- 按你的 DSH 版本的本地插件安装方式加载（`src/dsh-voice-bridge/package.json` 是 Cordis 插件）；加载/重启后先验证：用插件 token 请求 `GET http://127.0.0.1:3080/<你的前缀>/ping`，应返回 `{"ok":true}`；应能在 DSH 日志/插件列表里看到 `dsh-voice-bridge` 已加载。返回 404 说明路由没注册/前缀不一致，403 说明 token 不对。
- **两套凭据要分开**（见 5.3 第 2 步）：
  - StackChan 网关 token：`<stackchan-mcp>/token`（0600），给 ESP32 设备、网关和 audio hook 用；
  - 语音桥 token：插件首次运行会在**插件自己的目录**生成 `.token`（0600），也可用 `DSH_VOICE_BRIDGE_TOKEN_FILE` 指定；`auto_voice.py` 的 `STACKCHAN_AUTO_DSH_TOKEN_FILE`（或 `STACKCHAN_AUTO_DSH_TOKEN`）必须读到同一个值。不要把网关 token 填到这里，也不要提交任何 token 文件。
- 把路由前缀从示例 `dsh-voice-bridge-example` 换成你自己随机字符串：改 `src/dsh-voice-bridge/index.js` 的 `ROUTE_PREFIX`，并同步 `STACKCHAN_AUTO_DSH_URL`、`STACKCHAN_AUTO_DSH_SESSIONS_URL`（2.16 还要改 `config.json` 的 `dshBridgePrefix`）。

**B. `local-stackchan-takeover`（DSH Go 原生插件，接管开关与工具守卫）**

```bash
# 在本机 DSH Go 环境中安装（路径按实际修改）
dsh plugin --profile web add /path/to/repo/src/local-stackchan-takeover
```

- 插件会在输入框上方添加「机器人接管」胶囊与状态条；
- 状态文件默认 `.../stackchan-mcp/voice_state.json`，策略文件默认 `.../stackchan-mcp/takeover_policy.json`；
- 改插件代码后需要重启 App 引擎（或按 App 原生插件加载方式重载）；改清单/配置可以自动重读。

**C. 角色技能**

把 `src/skills/stackchan-robot/SKILL.md` 复制到你的 DSH skills 目录（如 `~/.dsh/skills/stackchan-robot/SKILL.md`）。角色通过该技能知道何时调用 `load_tools`、`speak`、`hands_free`，以及不要碰 `say`/`listen`。如果角色旧会话里缓存了旧版技能，让它重新加载技能或新开对话。

> 2.16 语音板还需要 `local-voice-board`、`local-voice-gateway`、新版接管插件和 2.16 技能，见 5.8。

### 5.5 配置角色与音色

1. 复制 `config/takeover_policy.example.json` 为 `tools/stackchan-mcp/takeover_policy.json`，将工作区路径、角色名、TTS 引擎替换为你自己的设置；
2. 复制 `config/voice_state.example.json` 为 `tools/stackchan-mcp/voice_state.json`（或交给插件初始化），保持字段 `enabled`、`sessionId`、`workspace`、`role`。示例默认 **`enabled: false`、`sessionId: null`**——先不要直接开：
   - 第一步：在 DSH 里打开目标角色的对话，确认插件已对齐/绑定当前会话（`voice_state.json` 里出现 `sessionId` 和对应 `workspace`/`role`）；
   - 第二步：再打开「机器人接管」开关（`enabled: true`）；
   - 第三步：让机器人复述/查看 `get_status` 或看状态条，确认当前目标会话就是你要的角色；空会话会得到 `no-current-session`，不会发到别的角色；
   - 如果没有绑定就开启，自检会提示 `voice state session binding` 待处理。
3. 在 `auto_voice.py` 支持的后端中选择 ASR/TTS（DeepSeek / MiniMax / MOSS / Qwen 等），把对应 API Key 写入本地 secrets 文件或 env；
4. 如果用 MOSS，设置 `STACKCHAN_AUTO_MOSS_VOICE=<你的 MOSS 音色 ID>`；仓库不提供真实音色 ID，示例策略里的 `moss` 只是引擎示例；
5. 每个角色一个 DSH 会话；TTS 引擎按角色映射（示例策略中的 `engine` 字段）；
6. 当前开启接管时，角色工具有白名单；**原始 `say`/`listen` 不开放**。

> 注意：`auto_voice.py` 中的默认角色映射/路径只是示例；请按你的实际角色名、工作区路径修改。不要复制真实角色名到公开仓库。

### 5.6 启动与自检

- 启动 DSH 引擎后，`auto_voice.py` 由网关自动拉起；检查 `GET http://<HOST>:8768/health` 返回 `ok: true`（`<HOST>` 取 `STACKCHAN_AUTO_VOICE_HOST` 的实际监听地址；若设为 `0.0.0.0`，本机可用 `127.0.0.1:8768`，见 `STACKCHAN_AUDIO_HOOK_URL` 的主机）。
- 运行自检（自检默认从脚本所在目录和当前解释器推导路径，也可以用 `STACKCHAN_SELFCHECK_BASE`、`STACKCHAN_SELFCHECK_PLUGIN`、`STACKCHAN_SELFCHECK_PROFILE`、`STACKCHAN_SELFCHECK_SITE`、`STACKCHAN_SELFCHECK_HEALTH_URL` 覆盖）：
  ```bash
  cd /root/workspace/tools/stackchan-mcp
  venv/bin/python selfcheck.py
  ```
  期望全部 PASS（不适用项显示 SKIP 并计数）。`selfcheck.py` 会检查补丁、进程、健康接口、插件版本与离线测试；语音桥 token 文件只报告“是否可读”，不打印内容；会话只显示是否已绑定，不打印真实 session ID。
- 在 DSH 当前角色对话里打开「机器人接管」，状态条应显示 `机器人接管：开 · 角色名`。

### 5.7 多角色头像自动切换（可选）

适合给不同角色各做一套 24 帧、160×120 RGB565 的分层头像包（16 表情 + 3 眼睛 + 5 嘴型），切到某个角色就自动换头像，同时继续刷新电量、重新开启眨眼。旧的 6 表情 14 帧包仍兼容。完整扩展方法见 **[docs/16-EXPRESSIONS.md](docs/16-EXPRESSIONS.md)**。

- **素材**：每个角色准备 4:3 上半身图（黑底、白色描边、同一姿势，只改表情）：12 张基础图
  `base.png`（平静，同时用作睁眼/闭嘴）、`happy.png`、`thinking.png`、`sad.png`、`surprised.png`、`shy.png`、`eyes_half.png`、`eyes_closed.png`、`mouth_half.png`、`mouth_open.png`、`mouth_e.png`、`mouth_u.png`，再加可选的 10 张新表情 `extra1.png`..`extra10.png`（缺省用 `base.png` 占位）。
- **生成脚本**：复制 `src/stackchan_voice/make_role_avatar.py`，每个角色一份，改文件里的 `SRC` 和 `DEFAULT_OUT`；脚本把源图缩放成 160×120，按 24 帧顺序排好（16 表情 + 3 眼 + 5 嘴），并在右上角画电量/充电图标。CLI 必须接受 `--battery N --out PATH [--charging]`。
- **角色映射**：复制 `config/avatar_roles.example.json` 为 `tools/stackchan-mcp/avatar_roles.json`，把角色名（要与 `voice_state.json` 里的 `role` 一致）映射到对应角色的生成脚本和输出包路径。
- **DSH 配置**：在 `cordis.patch.yml` 的 env 里加 `STACKCHAN_AVATAR_ROLE_MAP`、`STACKCHAN_AVATAR_ROLE_STATE`（= `voice_state.json`）、`STACKCHAN_AVATAR_STATE`（= `avatar_state.json`），并保留原有的 `STACKCHAN_AVATAR_SET_PATH` / `STACKCHAN_AVATAR_SET_MODE` / `STACKCHAN_AVATAR_BATTERY_REFRESH_S` / `STACKCHAN_AVATAR_BATTERY_SCRIPT` 作为默认回退。
- **行为**：
  - 每 0.5 秒检查 `voice_state.json` 的 `role`，只在 role 变为映射里的角色时生成并加载对应 24 帧包；
  - 普通对话/role 为空，或者 role 不在映射里：保持上一张头像；
  - 机器人接管开着或关着都跟角色换（头像只是显示，不影响工具权限）；
  - 每 30 秒或角色、电量、外接电源状态变化时，按当前角色重新生成并加载，然后重新开启眨眼；
  - 充电图标按“是否接着外接电源”判断：满电时即使 `charging=false`，只要仍接着外接电源就继续显示闪电；
  - 上次头像角色写入 `avatar_state.json`，网关重启后尽量恢复。
- **生效**：改 `avatar_roles.json` 后需要热重载网关才会读取；只改素材或生成脚本不用重启，下次切角色/电量刷新时会重新生成。
- **注意**：头像图片和生成素材不放进仓库；不要把真实角色名、工作区、会话 ID、IP 或设备信息提交到公开仓库。

### 5.8 2.16 语音板（第二块设备）

只玩 2.16 不需要 StackChan 机器人。完整步骤、配置字段和排障见 **[docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md)**。最短路径：

1. 电脑端先完成 2.16 的刷机/配网/串口调试，见 [docs/FLASHING_216.md](docs/FLASHING_216.md)；
2. 除了主教程的 `dsh-voice-bridge`，再装 `local-stackchan-takeover`（没有机器人也装，它负责记录当前打开的 DSH 对话）；然后装 2.16 用的 `local-voice-board` 和 `local-voice-gateway`（安装命令见 2.16 篇）；
3. 拉上游 `voice-terminal`（提交 `96b1617`）→ 应用 `patches/voice-terminal-dsh-216.patch` → 复制 `src/voice_terminal/` 的新增文件 → `npm install`；
4. 以 `config/voice_terminal.example.json` 为模板生成 `voice-terminal/config.json`：改 `boardToken`、`publicWsUrl`/`publicHttpUrl`、`dshBridge*`、`roleRouting` 和 ASR/TTS secrets；
5. 把 `src/skills/voice-board-216/SKILL.md` 放进 DSH skills；要玩 2.16 遥控 StackChan 再装新版 `stackchan-robot` 技能；
6. 重启引擎，按 2.16 最左侧 BOOT；在 App 的「设备」面板确认 2.16 开关、角色、在线状态；按 2.16 BOOT 说话测试。

- **Q 版表情是可选进阶**：2.16 的 Q 脸素材、字体、模型和 `assets.bin` 不在仓库里；脚本和映射模板在 `src/voice_terminal/`，步骤见 2.16 篇第 7 节。先跑通语音再折腾表情，记住 **320×240** 比 480×360 稳。
- **普通话题不接**：工作区不在 `roleRouting.routes`、会话不存在、或 App 还没对齐当前对话时，2.16 这一句不会发给任何角色。先在角色对话里发消息或点「对齐当前对话」。
- **2.16 待机可能显示离线**：官方固件待机不保持 WebSocket，按 BOOT 上线是正常行为；别把面板“待命（按 BOOT 说话）”当成坏了。

### 5.9 2.16 遥控 StackChan（可选联动）

把两块设备串起来时：2.16 当耳朵和嘴，StackChan 静音只做身体动作；遥控开关和拍照开关都在「设备」面板里，默认关。完整步骤见 **[docs/2.16-REMOTE-CONTROL.md](docs/2.16-REMOTE-CONTROL.md)**。

- 需要两块设备分别跑通，并使用本仓库最新版 `local-stackchan-takeover`（0.4.1+）、`local-voice-board`（0.4.1+）、`src/stackchan_voice/auto_voice.py`；
- 2.16 每轮语音只发 180 秒、限会话/模式的临时许可；普通 App 对话拿不到这个许可；
- 拍照是遥控内的独立小开关，关遥控/重开遥控会重置；只允许在明确要求时拍；详见 2.16 遥控篇“拍照的边界”。

## 6. 使用方式

### 6.1 单句录音

- 点一下机器人屏幕，听到提示音后说话；再点一下结束；
- 录音会进入当前接管角色的 DSH 会话，角色用自己的 TTS 声音回答。

### 6.2 连续主动听

- **语音开启**：点一下屏幕说「开启主动听」（或「开主动听」）；角色回一句后会进入连续监听；
- **语音关闭**：连续监听中说「关闭主动听」（或「关掉主动听」）；角色回复后停止；
- **打字开启/关闭**：在角色对话里直接发「开启主动听」/「关闭主动听」。角色会调用 `hands_free` 工具：
  - 开启：角色先回复 → 机器人用角色声音读回复 → 约 0.8 秒后开始监听；
  - 关闭：先停麦 → 等语音服务空闲 → 用角色声音读回复；
- 监听中按一下屏幕：中断监听并释放麦克风（之后普通点屏录音恢复）；
- 连续监听的 VAD 参数在 `hands_free_tuning.json`，每请求热读：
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
- 短促噪声会被过滤：ASR 结果去掉标点后只有 1–2 个字且全是「嗯/哦/啊/哇/呜/诶/哎/哈/喂…」这类语气词时，`auto_voice.py` 不会把它送进角色会话，而是记日志后继续听（单句录音和连续听都生效）。注意它只挡纯短语气词，噪声若被识别成更长的乱句仍可能通过。
- 连续听等待设备音频超过 `stall_s`（默认 2 秒）时不再结束主动听：`auto_voice.py` 从 0.8 秒起指数退避（约 2 秒封顶）重试；stall 收尾不发 `listen.stop`，设备保持 listening。网关会忽略自己的 `listen.stop` 回显（少于 2 帧）和固件 listening 30 秒超时，只有正常收帧时的设备 `listen.stop` 才算点屏抢占。
- 长回复保护：`/pcm` 返回只代表音频帧已发完，设备可能还在播放；固件在开始新的聆听时清空解码队列，所以 `auto_voice.py` 在短回复后保持 0.6 秒间隔，回复长于 4 秒时按音频时长每多 1 秒多等 0.4 秒、最多 3.0 秒（13 秒回复约等 3.6 秒）。
- **Wi‑Fi 省电**：设备 `max_modem` 省电会造成约 800ms TCP 抖动，是长回复断续/0 帧卡顿的主要原因；播放和主动听期间会临时用设备工具 `self.wifi.set_power_save none`，主动听整段会话通过 `POST /hands_free_wifi_hold` 保持关闭（后台异步请求、失败自动重试，不阻塞开麦；开启主动听不再干等约 3 秒），结束显式恢复 `max_modem`。2026-12-19 真机复测：107 字长回复 17.28 秒/288 帧全部发完，无 stall/409/device-stop，结束后日志 `wifi-ps-hold-release current=max_modem`。
- **连续听持续多久、怎么停、什么时候自己停**：连续听没有“总时长上限”，会一直循环到退出条件成立；单轮录音受 `wait_ms`（默认 12 秒）和 `max_speech_ms`（默认 25 秒）限制，说完/超时后进入下一轮。当前状态可看 `GET /health` 的 `hands_free`（`armed`、`engaged`、`status`：`listening` / `recognizing` / `thinking` / `stopped` 等）或 `auto-voice.log`。自动退出的条件：语音/打字说「关闭主动听」；当前 DSH 对话不再是角色或切换了会话；监听中点屏/别的录音抢占麦克风；打开 2.16 遥控（StackChan 静音、停止主动听）。**网络异常**：单次监听请求失败会每秒重试，设备音频 stall 会按约 0.8→2 秒退避重试、没有次数上限，所以断网时它可能仍显示 `armed/listening` 并持续等待，不会自动退出；这时请手动停止。**人工停止**：监听中按一下屏幕、说/打字「关闭主动听」，或调用 `/hands_free/stop`；最稳妥的兜底仍是设备端物理断开/断电。断网重连与长时间连续运行未做实机长测。
- 仍存在的小毛病：说话中途停顿超过 0.9 秒可能提前收尾；长回复偶发轻微断续/杂音（作者 17 秒长回复实测有一点，帧都发完、TTS 源无明显断点；可能是推流开头没有预缓冲或音量 100 小喇叭失真，当前未改，可先降音量试或加 0.3–0.5 秒预缓冲）；若设备端仍偶发断音/0 帧，需要抓固件串口日志或改固件。想改停顿可先把 `silence_ms` 调到 1200–1500 试；见 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。

### 6.3 摸头与主动开口

- 摸机器人头部会触发当前接管角色的语音回应（watcher 读取 `logs/touch-events.jsonl`）；
- 角色可以调用 MCP 工具 `speak` 用自己声音说一句（≤200 字）；机器人忙或正在监听时会拒绝；
- `local-stackchan-takeover` 会把工具调用限制在当前会话 + 白名单内。

### 6.4 2.16 语音板

- 打开「设备」面板，确认 2.16 开着、角色显示当前对话；按 2.16 最左侧 **BOOT** 唤醒，等它上线后说话；
- 2.16 的语音只进当前绑定的角色会话；切到普通对话或别的角色后，下一轮语音跟着换；只切页面没发消息时，发一句或点「对齐当前对话」；
- 面板可看 2.16 在线/电量/网络/音量/亮度，也可开关 2.16；Q 版表情和 2.16 的 `[face:xxx]` 由 `voice-board-216` 技能处理；
- 2.16 待机断开 WebSocket 是正常行为；不会自己常驻；常亮/自动唤醒需要另改固件；
- 2.16 遥控 StackChan 的用法见 5.9 和 [docs/2.16-REMOTE-CONTROL.md](docs/2.16-REMOTE-CONTROL.md)。

## 7. 已知限制与排障

- **没有字幕**：屏幕是头像/状态，文字在手机 DSH 对话里看；字幕需要改固件（本仓库不做）。
- **一次只能一个角色**：机器人只有一个麦克风/喇叭，接管跟随当前对话；不是三个人同时说话。
- **重启后的瞬态**：App 引擎刚重启时，自检可能瞬时看到两个网关进程（旧网关还在退出），等几秒再跑即可。
- **手动运行插件检查器的坑**：检查器会读写 `STACKCHAN_TAKEOVER_STATE/LOG/POLICY`；如果不带临时路径，会把你的真实 `voice_state.json` 写成 `check-session`。运行检查器时务必带临时 env。
- **升级**：`pip install`/更新会覆盖修改过的 site-packages 文件；更新前备份并按 `src/stackchan_mcp/` 重贴。
- **热点/配网**：机器人保存的 Wi-Fi 密码与热点名需匹配；换密码后可能重新配网。
- **配网后卡在 xiaozhi.me 激活**：设备连上了 Wi-Fi 但串口反复 `Activating...`、屏幕显示激活码时，先检查配网页 Advanced 的 Custom OTA URL 是否指向 `http://<HOST_IP>:8767/xiaozhi/ota/`，以及主机 `STACKCHAN_LOCAL_OTA_HOST` 是否绑定到机器人能访问的热点 IP。只填 WebSocket URL/token 不够；gateway 的本地 OTA stub 就是为跳过这一步准备的。
- 详细排障见 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)；组件细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)；语音与角色见 [docs/VOICE_AND_ROLES.md](docs/VOICE_AND_ROLES.md)。
- **2.16 的离线/待机、普通话题不接、Q 脸白屏/吞音、2.16 网关自动启动**：见 [docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md) 第 8 节；2.16 遥控 StackChan 的权限/拍照/静音问题见 [docs/2.16-REMOTE-CONTROL.md](docs/2.16-REMOTE-CONTROL.md) 第 7 节。

## 8. 隐私与安全

- 语音会送到 ASR 云服务，回复会送到 TTS 云服务；确认你接受哪些供应商、费用和隐私条款；
- API Key、token、会话 ID、热点信息不要提交到 Git；仓库所有示例都是占位符；
- 分享排错输出前先脱敏：`auto-voice.log`、`takeover.log`、`/health` 和自检输出可能包含角色名、工作区路径、语音桥地址或会话标识（自检默认只显示“是否已绑定”，不打印 session ID）；token 文件只报告是否可读，不要贴内容或截图；
- 机器人不应放在能录制他人隐私的环境里长期开麦；连续听只在明确开启时工作；
- 公开部署时给仪表/控制接口加鉴权，别把网关端口暴露到公网；
- 三个角色共享一台机器人意味着“谁当前接管谁就能听/说”，不要把它当作保密通信设备。
- 2.16 语音板没有声纹识别，放在公共区域同样要先告知；它的 ASR/TTS 也走你配置的云服务；
- 2.16 遥控 StackChan 时，整个遥控模式期间 StackChan 静音；拍照是独立小开关，默认关、关遥控/重开遥控会重置；图片进当前角色会话，当前不会自动清理 captures 目录；
- 2.16 的 Q 版原图、字体、唤醒模型、`assets.bin` 和设备配置、真实 token/会话 ID 不要提交到仓库。

## 9. 刷机与电脑端分工

StackChan 和 2.16 的刷机步骤都已按 Windows 实测补全，分别见 [docs/FLASHING.md](docs/FLASHING.md) 和 [docs/FLASHING_216.md](docs/FLASHING_216.md)。分工：

- StackChan 电脑端：备份 16MB Flash 并校验；用 esptool 擦除和刷入；用 115200 串口日志确认启动；配网时填 Wi-Fi、WebSocket URL/token 和**本地 OTA 地址**；确认设备不再卡在 xiaozhi.me 激活。
- 主机端：DSH、MCP 网关、`STACKCHAN_LOCAL_OTA_HOST`/8767、语音服务、插件、角色路由与自检。
- 设备端：2.4GHz Wi-Fi、屏幕/舵机/音频/触摸；首次整包写 `0x0`，不要把 `xiaozhi.bin` 当成首次刷写。
- 2.16 电脑端：备份原厂 16MB Flash、整片刷官方小智 2.5.2 固件、配网/OTA、电脑端串口调试与恢复；具体见 [docs/FLASHING_216.md](docs/FLASHING_216.md)。
- 2.16 主机端：`voice-terminal`（上游 + 本仓库补丁/新增文件）、DSH 语音桥、角色路由、3 个 DSH 插件（`local-stackchan-takeover`/`local-voice-board`/`local-voice-gateway`）、Q 版表情（可选）；见 [docs/2.16-VOICE-BOARD.md](docs/2.16-VOICE-BOARD.md)。

## 10. 许可证与致谢

- 本仓库自有代码以 **MIT License** 发布（见 [LICENSE](LICENSE)）。
- `src/stackchan_mcp/` 中修改自 [kisaragi-mochi/stackchan-mcp](https://github.com/kisaragi-mochi/stackchan-mcp) 的文件保留其 MIT 许可与版权声明；上游项目还包含 GPL-3.0 的 SCServo 舵机 SDK（本仓库未包含固件二进制/SDK，如分发固件请遵循其许可证）。
- 2.16 语音网关来自 [airem2024/voice-terminal](https://github.com/airem2024/voice-terminal)；上游已采用 **MIT License**（`Copyright (c) 2026 airem2024`），作者也在 [issue #1](https://github.com/airem2024/voice-terminal/issues/1) 同意本仓库保留补丁和适配文件。本仓库不复制上游完整源码，只提供补丁和新增文件，详见 [licenses/voice-terminal-NOTICE.md](licenses/voice-terminal-NOTICE.md) 和 [licenses/voice-terminal-LICENSE.txt](licenses/voice-terminal-LICENSE.txt)。
- xiaozhi-esp32、DeepSeek Harness、M5Stack StackChan 及相关 TTS/ASR 服务归各自作者/厂商所有。

---

*本仓库是脱敏后的整理版；如果照着做遇到问题，请按你自己的环境版本和日志排查。*
