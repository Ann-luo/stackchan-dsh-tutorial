# 2.16 voice-terminal overlay（DSH 后端 / 角色路由 / Q 脸 / 遥控许可）

这个目录不是完整的 voice-terminal 项目，而是一组**新增文件**和**针对上游的补丁**，配合上游项目使用：

- 上游：<https://github.com/airem2024/voice-terminal>（常用提交 `96b1617`）
- 补丁：`patches/voice-terminal-dsh-216.patch`（仓库根目录 `patches/` 下）
- 许可：上游已采用 MIT License，作者也同意保留本仓库的补丁和适配文件；本仓库不打包上游完整源码，详见 [licenses/voice-terminal-NOTICE.md](../../licenses/voice-terminal-NOTICE.md) 和 [上游许可证原文](../../licenses/voice-terminal-LICENSE.txt)

## 里面有什么

| 文件 | 作用 |
|---|---|
| `dsh-client.js` | 通过本机 DSH 语音桥 `/sessions`、`/say` 收发，不再依赖 Telos 后端 |
| `role-router.js` | 每轮读取 `voice_state.json`，按当前工作区/会话匹配角色，普通话题不接 |
| `role-tts.js` | 按角色选择 TTS（MOSS / MiniMax / Qwen），给 turn 提供统一的 `synth()` |
| `remote-control.js` | 2.16 遥控 StackChan 的每轮 180 秒临时许可、板子提示；由 `local-stackchan-takeover` 持有总开关 |
| `face-map.js`、`qface-map.json` | 3 组 × 7 类 Q 版表情的角色映射模板；图片/字体/模型不在仓库里 |
| `moss-tts.js`、`minimax-tts.js` | 新增 TTS 适配；MOSS 的 voice ID 必须由配置提供，仓库不含真实音色 |
| `build_qface_assets216.py`、`push_qface_assets216.mjs` | 把 7 类 Q 脸打包进资源包并让 2.16 下载/重启（需要你自己的素材） |
| `tests/` | 角色路由、表情映射、遥控许可的离线测试；部分测试需要先在打补丁后的上游目录里运行 |

补丁修改的上游文件包括：`index.js`、`core/turn.js`、`harness.js`、`asr.js`、`tts.js`、`board/server.js`、`config.example.json`。补丁在公开版里额外支持了 `dshBridgeBaseUrl`、`dshBridgeTokenFile`、`dshBridgePrefix` 配置项。

## 安装

在 `voice-terminal` 上游目录（重新 clone 一份更干净）里：

```bash
git checkout 96b1617
git apply /path/to/stackchan-dsh-tutorial/patches/voice-terminal-dsh-216.patch

cp /path/to/stackchan-dsh-tutorial/src/voice_terminal/*.js .
cp /path/to/stackchan-dsh-tutorial/src/voice_terminal/*.py .
cp /path/to/stackchan-dsh-tutorial/src/voice_terminal/qface-map.json .
cp -r /path/to/stackchan-dsh-tutorial/src/voice_terminal/tests .

npm install
```

然后以本仓库的 `config/voice_terminal.example.json` 为模板生成 `voice-terminal/config.json`，按 [docs/2.16-VOICE-BOARD.md](../../docs/2.16-VOICE-BOARD.md) 第 5 节修改 `boardToken`、`publicWsUrl`/`publicHttpUrl`、`dshBridge*` 和 `roleRouting`。

上线推荐用 `src/local-voice-gateway` 插件随 DSH 引擎自动启停，不要手动再起第二个进程抢 8791。

## 配置里和 DSH 相关的项

- `backend: "dsh"`：使用 `dsh-client.js`；
- `dshSessionId`：兜底会话；正常由角色路由每轮指定；
- `dshBridgeBaseUrl`：默认 `http://127.0.0.1:3080`；
- `dshBridgeTokenFile`：DSH 语音桥生成的 `.token` 路径；
- `dshBridgePrefix`：要和 `dsh-voice-bridge` 的 `ROUTE_PREFIX` 一致；默认示例是 `dsh-voice-bridge-example`；
- `roleRouting`：每轮角色/工作区/TTS 路由；
- `roleFaces.enabled` / `roleFaces.safeTiming`：Q 版表情及安全换图时序。

## 测试

在已经打补丁的 `voice-terminal` 目录里：

```bash
node tests/role_routing_test.mjs
node tests/face_map_test.mjs
node tests/remote_control_test.mjs
```

`remote_control_test.mjs` 会 `require('../core/turn.js')`，所以必须先打补丁；如果 `npm install` 后的依赖在，测试可以直接跑。`src/local-stackchan-takeover/tests/` 和 `src/local-voice-board/tests/` 是 DSH 原生插件的离线测试，可在本仓库结构里直接运行。

## Q 版素材

`assets216/` 已在 `.gitignore` 中。构建需要你自己的 7 张/角色的透明 PNG、官方资源包里的字体和 `srmodels`、以及对应的 `source-index.json`；具体步骤和 480×360 的坑见 [docs/2.16-VOICE-BOARD.md](../../docs/2.16-VOICE-BOARD.md) 第 7 节。
