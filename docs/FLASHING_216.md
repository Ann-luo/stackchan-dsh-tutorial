# 2.16 语音板：电脑端刷机与调试

> **状态：已按 Windows 实测补全。**
> 实测环境：2026-12-21，Windows，esptool 5.7.0；设备为微雪 ESP32-S3-Touch-AMOLED-2.16（ESP32-S3，16MB Flash，8MB PSRAM）。
> 目标固件：`xiaozhi-esp32` 上游 release `v2.5.2` 的 `v2.5.2_waveshare-esp32-s3-touch-amoled-2.16.zip` 里的 `merged-binary.bin`（xiaozhi 2.5.2 / ESP-IDF v6.1）。
> 不同硬件/固件版本以官方 README 和 release 页为准；任何 `erase` / `write` 前先备份。macOS/Linux 把下面的 `python -m esptool` 换成 `python3 -m esptool`；串口名和 Python 命令按你的实际环境替换。

## 0. 给电脑端 AI / 朋友的一句话

请先确认这是一块 **微雪 ESP32-S3-Touch-AMOLED-2.16（ESP32-S3 / 16MB Flash / 8MB PSRAM）**，把整片 16MB Flash 读出来并校验，再整片擦除、把 `merged-binary.bin` 写到 `0x0`。刷完是官方小智固件：设备会开一个开放的配网热点（`Xiaozhi-XXXX`），用手机或另一台设备连 `http://192.168.4.1`，先在 **Advanced** 的 **Custom OTA URL** 填 `http://<HOST_IP>:8791/xiaozhi/ota/`，再把 Wi-Fi 配到和手机主机同一个 **2.4GHz** 热点/局域网。之后板子通过 OTA 从手机上的 `voice-terminal` 网关拿 WebSocket 地址和 `boardToken`。

**不要开启 Secure Boot / Flash 加密；不要只改原厂 NVS 的 websocket 键。**

流程：确认芯片 → 整片备份 → 擦除 → 写 `merged-binary.bin`（0x0）→ 首启 → 配网 + Custom OTA URL → 手机端网关 → 串口确认。

## 1. 需要提前确认

- [ ] 设备确实是微雪 ESP32-S3-Touch-AMOLED-2.16，不是另一块 M5Stack StackChan；两篇刷机文档不要混用；
- [ ] USB 数据线能传数据，设备上电正常；ESP32-S3 原生 USB-Serial/JTAG 一般不需要额外驱动；
- [ ] 设备管理器里能看到串口 `<PORT>`，芯片和 Flash 容量对得上；
- [ ] 已准备 esptool（例如 `python -m pip install -U esptool`，用 `python -m esptool version` 确认；本文实测 5.7.0）；
- [ ] 已从 `xiaozhi-esp32` 上游 release 取得 `v2.5.2_waveshare-esp32-s3-touch-amoled-2.16.zip`，核对 SHA-256 和里面的 `merged-binary.bin`；
- [ ] 已把原厂整片 16MB 备份好并校验（见下一节）；**不要先 erase 再想备份**；
- [ ] 手机上的 2.4GHz 热点/局域网已开，手机端 `voice-terminal` 网关已按 [2.16-VOICE-BOARD.md](2.16-VOICE-BOARD.md) 配置并启动，记下 `<HOST_IP>`、SSID 和密码；
- [ ] **配网时不要让电脑临时切热点**：能用手机浏览器配网就用手机；电脑只用 USB 串口看日志，不必断网。

> 为什么必须整片换固件：微雪原厂 Brookesia 固件实测会把 NVS 里的 `websocket:url` / `websocket:token` 写回官方云，只改 NVS 直连本地网关无效。换官方小智固件前先留好原厂整片备份。

## 2. 原厂完整备份（必须先做）

- [ ] 先确认端口、芯片和 Flash 容量：

  ```powershell
  python -m esptool --chip esp32s3 --port <PORT> -b 460800 flash_id
  ```

  输出应包含 `ESP32-S3`、`Detected flash size: 16MB` 和 MAC；型号/容量不对就停手。新版 esptool 把命令写作 `flash-id`、`erase-flash`、`write-flash` 也可以，本文用旧的下划线写法。

- [ ] 读取整片 16MB Flash：

  ```powershell
  python -m esptool --chip esp32s3 --port <PORT> -b 460800 read_flash 0x0 0x1000000 <your-backup>.bin
  ```

- [ ] 确认 `<your-backup>.bin` 大小正好 **16,777,216 字节**，并记下 SHA-256（PowerShell：`Get-FileHash .\<your-backup>.bin -Algorithm SHA256`）；
- [ ] 备份设为只读，另外离线留一份。备份含原厂固件、NVS 和设备/Wi-Fi 信息，按敏感文件保管，不要上传或截图；
- [ ] 读取失败或大小不对：换 USB 口/线、关掉占用串口的程序，确认后再继续。

> 原厂分区表里 `nvsfactory` 在 `0x9000`、`nvs` 在 `0x3b000`；网上有些 2.16 旧教程写 `0x9000` 改 NVS，那和实测原厂布局不是一回事。整片备份/恢复按上面 `0x0 + 0x1000000` 来，不要去猜地址。

## 3. 擦除并刷入官方小智固件

本文实测固件来自 `xiaozhi-esp32` 上游 release `v2.5.2` 的资产 `v2.5.2_waveshare-esp32-s3-touch-amoled-2.16.zip`：

- zip SHA-256：`f6978cc536c84100187e48f803521020be06e1edf32ecbef3c93b0b7cfcae948`；
- 解压后只有 `merged-binary.bin`：**11,374,409 字节**，SHA-256 `f7095b0d9360b20dff55d60c37a888d8f075d6ebd049ee357ebd89dc136bead2`；
- esptool `image_info` 校验 checksum / validation hash 均 valid，镜像为 ESP32-S3、16MB、ESP-IDF v6.1。

- [ ] 确认备份完成、固件哈希一致。擦除会清掉原厂固件、NVS、Wi-Fi 配置：

  ```powershell
  python -m esptool --chip esp32s3 --port <PORT> -b 460800 erase_flash
  ```

- [ ] 只写这一个完整镜像到 `0x0`：

  ```powershell
  python -m esptool --chip esp32s3 --port <PORT> -b 460800 write_flash 0x0 merged-binary.bin
  ```

  成功后应显示 `Hash of data verified.`。不要叠加写入其他分区，不要把别的板子的 `merged-binary.bin` 拿来试，也不要开启 Secure Boot / Flash 加密。
- [ ] 首次整片刷写不要用 app-only 的 `xiaozhi.bin`；它只写 app 区，不是整包。
- [ ] 刷完 esptool 会硬复位；接着用 115200 读串口启动日志（见第 5 节）。屏幕还没显示或短暂黑屏不代表失败，先看串口。

**恢复原厂**：确认端口和备份文件后，把原厂整包写回 `0x0`：

```powershell
python -m esptool --chip esp32s3 --port <PORT> -b 460800 write_flash 0x0 <your-backup>.bin
```

需要的话先执行一次 `erase_flash` 再写回。恢复后板子回到原厂 Brookesia（以你备份时的状态为准）。

## 4. 首次启动、配网与本地 OTA

首启串口（115200）应能看到 `Project name: xiaozhi`、`App version: 2.5.2`、ESP-IDF v6.1、`SKU=esp32-s3-touch-amoled-2.16`，以及 LCD/触摸初始化日志；随后进入 `wifi_configuring`。整片擦除后没有 Wi-Fi 凭据，设备会开一个开放的配网热点 `Xiaozhi-XXXX`（后缀由设备生成，实际以屏幕和串口为准），地址 `http://192.168.4.1`。

1. 保持手机热点和手机上的 `voice-terminal` 网关运行；手机端 `config.json` 已填好 `boardToken`、`publicWsUrl` / `publicHttpUrl`、`bindHost: "0.0.0.0"`、`boardPort: 8791` 等；
2. 用手机（或另一台能切网的设备）连接开放热点 `Xiaozhi-XXXX`，浏览器打开 `http://192.168.4.1`；
3. 先点 **Advanced**：如果页面有 **Custom OTA URL**，填 `http://<HOST_IP>:8791/xiaozhi/ota/` 并 **Save**。`<HOST_IP>` 是运行 `voice-terminal` 的主机在同一个 2.4GHz 热点/局域网里的 IP；
4. 回到 **Wi-Fi** 页，选择/填写 `<YOUR_WIFI_SSID>`（2.4GHz）和密码，点 **Connect**。提交后配网热点会关闭，板子尝试连 Wi-Fi；
5. 板子连上 Wi-Fi 后会向 Custom OTA URL 拉配置；网关返回的 `websocket.url` / `token` 会被板子保存并用于连接 8791 的 WebSocket。之后按 2.16 最左侧 BOOT 键即可测试语音。

**这版小智固件的配网页只有 Advanced 的 `ota_url`、`max_tx_power`、`remember_bssid`、`sleep_mode` 等项，没有 WebSocket URL / token 输入框。** 不要到处找；`boardToken` 只在手机端 `voice-terminal/config.json` 里设置，板子通过 OTA 响应自动拿到。不要把真实 token 写进板子文档或截图。

- **如果 Advanced 里看不到 Custom OTA URL**：先停下来核对固件版本/页面，别盲目执行旧版 `flash.py seturl` 的 NVS 写入——它写死的 `0x9000` 不是这块板子存 Wi-Fi 配置的地方（原厂 Brookesia 实测 `nvs` 在 `0x3b000`，刷成小智后分区又变了）。本文没有验证隐藏该字段时的其他改法。
- **如果板子连上 Wi-Fi 仍停在 xiaozhi.me 激活**：先查 Custom OTA URL 是否填对、`<HOST_IP>:8791` 在板子所在网络是否可达、`voice-terminal` 是否在监听且 `publicWsUrl` 指向同一个 IP，不要先反复重刷。
- 热点/局域网 IP 变了：电脑端/板子侧要重新配 Custom OTA URL，手机端同步改 `publicWsUrl` / `publicHttpUrl` 并重启网关。

## 5. 电脑端串口调试与需要对齐的信息

- 串口参数 **115200 8N1**；Windows 设备管理器里的 `COMx` 或 `USB 串口设备` 对应 `<PORT>`。只接 USB 供电/看日志时不需要切电脑 Wi-Fi，也不影响手机热点上的板子。
- 可用任意串口工具（如 pyserial 自带的 miniterm，或你自己的脚本）读日志；开日志前关掉占用串口的其他程序。用 pyserial 硬件复位：`DTR=False`、`RTS=True` 保持约 0.2 秒，再 `RTS=False`（本机首启日志就是这样抓的）。
- 启动日志关键点：`Project name: xiaozhi`、`App version: 2.5.2`、`SKU=esp32-s3-touch-amoled-2.16`、`State: ... wifi_configuring`、`Access Point started with SSID Xiaozhi-XXXX`、`Web server started`。配网后看是否出现连上 Wi-Fi、获得 IP、访问 OTA、连上 WebSocket 的日志；仍报激活/连不上时先按上一节查 OTA 地址与网关。
- 串口日志和截图可能含设备 MAC、IP、SSID、token 等；对外分享前把 `Xiaozhi-XXXX`、`<HOST_IP>`、热点名等一并脱敏。

**电脑端和手机端要对齐的信息：**

| 项目 | 放在哪 / 怎么用 |
|---|---|
| `<HOST_IP>` | 手机主机在同一 2.4GHz 热点/局域网中的 IP；板子 Custom OTA URL 和手机端 `publicWsUrl` / `publicHttpUrl` 都用它，写文档时用占位符 |
| 端口 | 默认 `8791`；OTA 地址是 `http://<HOST_IP>:8791/xiaozhi/ota/`，WebSocket 也走这个端口 |
| Wi-Fi/热点 | `<YOUR_WIFI_SSID>` 必须 2.4GHz，密码只在配网页填；不要写进仓库/聊天/截图 |
| `boardToken` | 只填手机端 `voice-terminal/config.json`（长随机串，不用默认值）；板子从 OTA 响应自动拿到，不用在板子页面手填 |
| 网关状态 | 手机端 `voice-terminal` 必须已启动并监听 `0.0.0.0:8791`（或有可信的反向代理）；不要暴露到公网 |

## 6. 复核记录

- 2026-12-21 实测：整片 `read_flash 0x0 0x1000000` 得到 16,777,216 字节备份；`erase_flash` 成功；`write_flash 0x0 merged-binary.bin` 后 esptool 显示 `Hash of data verified.`；
- 首启（115200）：`Project name: xiaozhi`、`App version: 2.5.2`、ESP-IDF v6.1、`SKU=esp32-s3-touch-amoled-2.16`、CO5300 LCD 初始化成功、CST9217 触摸芯片识别；进入 `wifi_configuring`，开放热点 `Xiaozhi-XXXX`，`http://192.168.4.1` 可打开配网页；
- 实测配网页 Advanced 只有 `ota_url`、`max_tx_power`、`remember_bssid`、`sleep_mode` 等项；页面的 OTA URL 输入框是否显示由固件决定，没有看到时不要硬写 NVS；
- `OTA → 响应里的 websocket{url,token} → 板子用 Bearer 连 WebSocket` 这一链路按上游 `voice-terminal` 的 `board/server.js` 源码核对（`payload.websocket = { url: publicWsUrl, token: this.token }`）；手机网关/DSH/语音的完整联调以 [2.16-VOICE-BOARD.md](2.16-VOICE-BOARD.md) 为准，电脑端不重复实测；
- 本次未开启 Secure Boot / Flash 加密，未写入 app-only `xiaozhi.bin` 或其他板子的固件。

## 7. 安全与边界

- 不要把个人热点密码、真实设备 MAC、个人 Wi-Fi 名称、账号信息、token、API Key、会话 ID 写进仓库或公开教程；示例一律使用 `<HOST_IP>`、`<PORT>`、`<YOUR_WIFI_SSID>` 等占位符。
- 不要把 8791 的网关/OTA/设备控制端口暴露到公网；只在可信热点或家里局域网使用；远程调试优先走本机回环或可信隧道。
- 刷机有风险：可能导致设备变砖、数据丢失或失去保修；先完整备份，按自己的硬件和版本核对命令与哈希，后果由操作者自行承担。
- 本项目是非官方 DIY 教程，按 MIT License **AS IS** 提供；`xiaozhi-esp32`、微雪、DeepSeek Harness、`voice-terminal` 及其他第三方组件/服务各有自己的许可、条款、费用和隐私政策。仓库不包含 2.16 固件二进制和官方资源包。
