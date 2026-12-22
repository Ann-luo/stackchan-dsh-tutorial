# 刷机与设备初始配置

> **状态：已按 Windows 实测补全。**
> 实测环境：Windows、USB 数据线、esptool 5.7.0 / Python 3.14；设备为 M5Stack StackChan（CoreS3 / ESP32-S3R8 / 16MB Flash / 8MB PSRAM / ILI9342E）。
> 目标固件：`kisaragi-mochi/stackchan-mcp` 的 `firmware-v1.18.0`（基于 xiaozhi 2.2.6 / ESP-IDF 5.5.2）的 `merged-binary.bin`。
> 不同硬件/固件版本以官方 README 和 release 页为准；任何 `erase`/`write` 前先备份。
> macOS/Linux 把下面的 `py -m esptool` 换成 `python3 -m esptool`，串口名按实际设备替换。

## 0. 给电脑端 AI / 朋友的一句话

请把一台 **M5Stack StackChan（CoreS3，ESP32-S3R8，16MB Flash，8MB PSRAM）** 先完整备份原厂 16MB Flash，再刷入
`kisaragi-mochi/stackchan-mcp` 的 prebuilt 固件（写作时为 `firmware-v1.18.0`，基于 xiaozhi 2.2.6 / ESP-IDF 5.5.2），
然后配置 2.4GHz Wi-Fi、WebSocket 网关地址/token 和本地 OTA 地址，保证设备重启后能自动连上网关。
**不要开启 Secure Boot / Flash 加密。**

流程：备份 → 擦除 → 写入 `merged-binary.bin`（0x0）→ 重启 → 配网（Wi-Fi + WebSocket + 本地 OTA）→ 确认设备连上网关。

## 1. 需要提前确认

- [ ] 设备确实是 M5Stack StackChan（CoreS3、ESP32-S3R8、16MB Flash、8MB PSRAM）；不是其他 ESP32 开发板；
- [ ] USB 数据线可传数据，设备上电正常；
- [ ] 设备管理器里能看到 USB 串口设备（COMx）；ESP32-S3 原生 USB-Serial/JTAG 一般不需要额外驱动；
- [ ] 已准备 esptool（Windows：`py -m pip install -U esptool`，再用 `py -m esptool version` 确认）；
- [ ] 已记录目标固件版本（如 `firmware-v1.18.0`）和 release 页的 SHA256；第一次整包只用 `merged-binary.bin`；
- [ ] 设备没有开启 Secure Boot / Flash 加密；如果不确定，先停手查清楚；
- [ ] 计划先把整片 16MB Flash 读出来并校验，再考虑擦除。

## 2. 完整备份（必须先做）

- [ ] 先确认端口、芯片和 Flash 容量：

  ```powershell
  py -m esptool --chip esp32s3 --port <PORT> -b 460800 flash_id
  ```

  输出应包含 `ESP32-S3`、`16MB` 和 MAC；型号/容量不对就停手。

- [ ] 读取整片 16MB Flash，保存为 `<your-backup>.bin`：

  ```powershell
  py -m esptool --chip esp32s3 --port <PORT> -b 460800 read_flash 0x0 0x1000000 <your-backup>.bin
  ```

- [ ] 确认 `<your-backup>.bin` 大小正好是 **16,777,216 字节**，并记下 SHA256；
- [ ] 备份设为只读，另外离线留一份。备份包含原厂固件和配置，可能含 Wi-Fi/设备信息，按敏感文件保管，不要上传；
- [ ] 读取失败或大小不对：换 USB 口/线、关掉占用串口的程序，确认后再继续。

> 备份是刷机失败的退路。**不要先 erase 再想备份。**

## 3. 擦除并刷入目标固件

目标固件来自上游项目：<https://github.com/kisaragi-mochi/stackchan-mcp>（`firmware/` 目录，基于 xiaozhi-esp32）。本文实测版本为 `firmware-v1.18.0` 的 `merged-binary.bin`（9,981,049 字节；SHA256 `6729af001514adf287c53586a8d25c5f716123f2be89f40f67981fea1204a0eb`，以 release 页为准）。

**擦除前最后确认（任一项不符就停手，不要往下执行）：**

- [ ] 板型：`flash_id` 确认是 ESP32-S3、16MB Flash；设备确实是 M5Stack StackChan（CoreS3 / 16MB / 8MB PSRAM），不是其他开发板；
- [ ] 备份：已有**独立保存**的整片备份，复核大小正好 16,777,216 字节并记下 SHA256；另有一份离线副本；
- [ ] 下载校验：目标固件来自官方 release，**下载后的文件 SHA256** 与 release 页一致（下面的 9,981,049 字节 / `6729af…` 是作者当时的记录，以 release 页为准）；
- [ ] 供电：USB 线能稳定传输且不会中途松脱；电脑不会在刷写时休眠/断 USB；串口没有被其他程序占用；
- [ ] Secure Boot / Flash 加密未开启；没有混用其他板子的固件；
- [ ] 清楚擦除会清掉 NVS 和 Wi-Fi 配置：本地 OTA、WebSocket、热点凭据都要在刷完后重新配。

全部确认后，才执行擦除（下面命令会清掉 NVS 和 Wi-Fi 配置）：

  ```powershell
  py -m esptool --chip esp32s3 --port <PORT> -b 460800 erase_flash
  ```

- [ ] 写入整包。首次用 `merged-binary.bin`，地址 `0x0`：

  ```powershell
  py -m esptool --chip esp32s3 --port <PORT> -b 460800 write_flash 0x0 merged-binary.bin
  ```

  成功后应显示 `Hash of data verified`。这是 esptool 对**写入内容**的校验，不能替代上面下载前的 SHA256 核对，也不等于启动/配网成功。

- [ ] 不要开启 Secure Boot / Flash 加密；不要用其他板子的固件。
- [ ] `xiaozhi.bin` 写 `0x20000` 是保留 NVS 的 app-only 更新，不是首次整包。第一次不要混用。
- [ ] 写入后硬复位，用 115200 读串口启动日志；如果屏幕黑/花但串口正常，**先保存日志，不要连续重刷**。

**刷坏恢复**：确认端口和备份文件后，把原厂整包写回 `0x0`：

```powershell
py -m esptool --chip esp32s3 --port <PORT> -b 460800 write_flash 0x0 <your-backup>.bin
```

## 4. 第一次启动配网与本地 OTA

设备启动后会开一个开放的配网热点，SSID 通常由设备 MAC 生成（如 `Xiaozhi-XXXX`，实际以屏幕/串口为准）。用手机连上它，浏览器打开 `http://192.168.4.1`。

- 在 Wi-Fi 页面填 **2.4GHz** SSID 和密码：`<YOUR_WIFI_SSID>` / `<YOUR_WIFI_PASSWORD>`。ESP32-S3 不支持 5GHz；热点名/密码保持简单。
- 在 **Advanced** 页面填：
  - WebSocket Gateway URL：`ws://<HOST_IP>:8765/`
  - Gateway Token：和主机侧 `STACKCHAN_TOKEN` 一致（不要提交到 Git）
  - Custom OTA URL：`http://<HOST_IP>:8767/xiaozhi/ota/`
  - Fallback Gateway URL：可空
- 主机侧必须让 gateway 的本地 OTA stub 监听起来：`STACKCHAN_LOCAL_OTA_HOST=<HOST_IP>`、`STACKCHAN_LOCAL_OTA_PORT=8767`（见 `config/cordis.patch.example.yml`）。
- **关键**：只填 WebSocket URL/token、不填 Custom OTA URL 时，设备会继续访问 `api.tenclass.net`，串口反复 `Activating...`、屏幕显示 xiaozhi.me 激活码，不会连接你的 gateway。本地 OTA stub 返回最小响应，用来跳过这个官方激活；实际踩过这个坑。
- 保存 Advanced，再保存 Wi-Fi。设备会重启/重连；串口应出现 `Connected to WiFi`、`Got IP`，主机网关应出现设备连接。
- 如果每次开机都弹激活码，先检查 OTA 地址和 8767 的可达性，不要先怀疑刷机失败。

> 不要把 WebSocket/OTA/语音端口暴露到公网；不要把真实 token、热点密码、设备 MAC 写进仓库或截图。

## 5. 设备自检

- [ ] 串口有 `Connected to WiFi`、`Got IP`，且不再反复 `Activating...`；
- [ ] 本地 OTA `http://<HOST_IP>:8767/xiaozhi/ota/` 能从机器人网络访问；
- [ ] 主机上能查到设备 `connected: true`；
- [ ] 设备工具列表正常（约 49 个设备工具）；
- [ ] 扬声器音量正常（建议先设到合适值，不要默认最大声吓到人）；
- [ ] 舵机安全范围：左右约 ±75°、上下约 10–80°、速度受限；自动释放力矩默认开启；
- [ ] 屏幕头像/表情可切换，首屏无花屏；
- [ ] 拍照（如需要）能返回图像/描述；
- [ ] 摸头/触摸事件能上报。

## 6. 复核记录

- 固件：`firmware-v1.18.0` 的 `merged-binary.bin`，写 `0x0`，esptool 5.7.0 显示 `Hash of data verified`；
- 备份：`read_flash 0x0 0x1000000`，文件 16,777,216 字节；
- 启动：115200 串口显示 `xiaozhi 2.2.6` / `ESP-IDF 5.5.2` / `SKU=stackchan`；
- 配网：开放热点 `Xiaozhi-XXXX` → `192.168.4.1`；Advanced 配 `ws://<HOST_IP>:8765/` + `Custom OTA URL http://<HOST_IP>:8767/xiaozhi/ota/`；
- 已知坑：只配 WebSocket、不配本地 OTA 会卡在 xiaozhi.me 激活；
- 刷机、备份、启动和“不填本地 OTA 会卡激活”均在本机复现；本地 OTA 绕过方案按 gateway 源码整理，仍需按你的网络实测确认。不同硬件/固件版本仍以官方 release 为准。

---

**安全与边界**：不要把个人热点密码、真实设备 MAC、个人 Wi-Fi 名称、账号信息、token、API Key、会话 ID 写进仓库或公开教程；示例一律使用 `<HOST_IP>`、`<YOUR_WIFI_SSID>` 等占位符。刷机有风险，请自行备份并核对硬件/版本；本项目是非官方 DIY 教程，按 MIT License **AS IS** 提供，不对变砖、数据丢失、第三方服务/账号问题或使用中的隐私/法律问题负责；不要把网关、本地 OTA 或语音/控制端口暴露到公网。
