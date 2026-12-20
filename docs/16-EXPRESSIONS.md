# 把 StackChan 表情槽从 6 个扩到 16 个（进阶）

本章是 [README](../README.md) 5.7 节的扩展版：在原有 6 个表情之外，再增加 10 个可自定义的表情槽（共 16 个），让角色拥有更多情绪表情。原来的 6 表情 14 帧头像包依然兼容；如果不需要更多表情，按 README 基础版即可。

> 固件编译与刷机步骤见第 7 节：电脑端已用官方 ESP-IDF v5.5.2 实测编译并校验 `xiaozhi.bin`；本次没有执行 OTA 或 USB 写入，刷机前请先看 [FLASHING.md](FLASHING.md) 并完成备份。

## 1. 结果是什么样

- 表情槽：**16 个**（原 6 个 + 新增 10 个），眼睛 3 个、嘴型 5 个不变。
- 头像包还是 160×120 RGB565 小端、分层模式（layered）；固件按文件大小自动识别表情数量 6..16：
  - 16 表情 → 24 帧 = 16 表情 + 3 眼睛 + 5 嘴型 = **921,600 字节**；
  - 旧的 6 表情 → 14 帧 = **537,600 字节**，仍然可用；
  - 矩阵模式（matrix）只保留旧的 6 表情 90 帧兼容。16 表情矩阵是 240 帧、约 9MB，超出 8MB PSRAM，不采用。
- 推荐新增的 10 个表情别名（可以自行改名/改含义，见第 3 节的 `avatar_faces.json`）：

| 槽位 | 别名（face） | 含义 |
|---|---|---|
| 6 | `speechless` | 无语 |
| 7 | `smirk` | 冷笑 / 坏笑 |
| 8 | `doting` | 宠溺 |
| 9 | `angry` | 生气 |
| 10 | `wronged` | 委屈 |
| 11 | `sleepy` | 困倦 |
| 12 | `smug` | 得意 |
| 13 | `suspicious` | 怀疑 |
| 14 | `dangerous` | 危险 |
| 15 | `serious` | 严肃 |

## 2. 设备端（固件）改动

源码基于上游 `kisaragi-mochi/stackchan-mcp` 的 `firmware/`（v0.21.0 的 StackChan 板级代码），补丁见仓库 [`patches/firmware-16faces.patch`](../patches/firmware-16faces.patch)。

- `firmware/main/boards/stackchan/avatar_set.h` / `avatar_set.cc`：
  - `kMinFaces = 6`、`kMaxFaces = 16`；`LayeredFaceCountForSize()` 按 payload 字节数推断表情数（`(faces + 3 + 5) * 38400`，faces 取 6..16）；
  - 分层布局仍为 `[faces...][eyes 3][mouths 5]`；旧的 14 帧包继续被接受；
  - matrix 保留旧 6 表情 90 帧兼容；
  - `face_table_` 扩到 16 项，`face_count_` 记录当前加载包的实际表情数。
- `firmware/main/boards/stackchan/stackchan.cc`：
  - `FaceNameToIndex` 支持内部槽位名 `slot:N`（0..15）；
  - 新增设备 MCP 工具 `self.display.set_avatar_slot(index)`（index 0..15），给第 7~16 个表情槽使用；
  - 原来的 `self.display.set_avatar(face)`、`off` 以及 6 个内置表情名保持不变。
  - 收紧了失败路径的状态一致性：无效槽位渲染失败时回滚当前索引和图层，只有渲染成功才取消头像隐藏；换到表情更少的头像包后，如果当前槽位已不存在就回退到 `idle`。
- 刷好后设备会多出 1 个工具：`get_status` 里设备 `tools_count` 从 49 变 50，包含 `self.display.set_avatar_slot`。

## 3. 网关与 MCP 工具改动

仓库 `src/stackchan_mcp/gateway.py` 与 `src/stackchan_mcp/stdio_server.py` 已包含以下改动：

- `gateway.py`：
  - `layered` 头像包的尺寸校验从固定 14 帧改为 6..16 个表情（`(faces + 3 + 5) * 38400` 字节）；
  - 连接时自动加载（`STACKCHAN_AVATAR_SET_PATH`）和 `load_avatar_set` 工具都使用同一规则；
  - 旧的 14 帧/537,600 字节包仍正常；matrix 仍只接受 90 帧（6 表情）。
- `stdio_server.py`：
  - MCP 的 `set_avatar(face=...)` 不再用固定 6 个名字的 enum；
  - 支持从 `avatar_faces.json` 读取别名映射（槽位 6..15），也支持直接传 `slot:6` .. `slot:15`；
  - 别名命中时，网关转发给设备的 `self.display.set_avatar_slot(index)`；内置 6 个名字和 `off` 仍走原来的 `self.display.set_avatar`；
  - 别名文件路径：默认网关进程工作目录下的 `avatar_faces.json`，可用环境变量 `STACKCHAN_AVATAR_FACES_PATH` 指定。
- 别名文件格式示例见 [`config/avatar_faces.example.json`](../config/avatar_faces.example.json)：
  ```json
  {
    "faces": {
      "speechless": {"slot": 6, "desc": "无语"},
      "smirk": {"slot": 7, "desc": "冷笑/坏笑"},
      "doting": {"slot": 8, "desc": "宠溺"}
    }
  }
  ```
  也接受简单的 `"smirk": 7` 写法。非法槽位（不在 6..15）会被忽略。
- 更新已有安装：把仓库里的 `src/stackchan_mcp/gateway.py`、`src/stackchan_mcp/stdio_server.py` 对应改动同步到 venv 的 `site-packages/stackchan_mcp/`（或按改动手动修改）；重载/重启网关后生效。只改文件、不重启的话运行中的进程仍是旧逻辑（旧 6 表情包不受影响）。

## 4. 头像素材与生成脚本（24 帧）

- 每个角色一套源图：原有 `base.png`、`happy.png`、`thinking.png`、`sad.png`、`surprised.png`、`shy.png`、`eyes_half.png`、`eyes_closed.png`、`mouth_half.png`、`mouth_open.png`、`mouth_e.png`、`mouth_u.png`，再加可选的新表情 `extra1.png` .. `extra10.png`（对应槽位 6..15）。缺少 `extraN.png` 时脚本会回退用 `base.png` 占位，16 个槽仍然可以加载。
- `src/stackchan_voice/make_role_avatar.py` 已升级为 24 帧：顺序为 16 个表情（6 个内置 + `extra1`..`extra10`）→ 3 个眼睛帧 → 5 个嘴型帧，总 921,600 字节；CLI 不变：`--battery N --out PATH [--charging]`；右上角电量/充电图标照旧绘制。
- 角色映射 `avatar_roles.json` 的用法不变；改素材或生成脚本后，下一次角色切换/电量刷新会重新生成并加载。也可以手动调用 `load_avatar_set(archive_path="...rgb565", mode="layered")`，成功后记得 `set_blink(true)`。
- `selfcheck.py` 与 `avatar_role_switch_test.py` 里的头像包大小断言已同步改成 24 帧（921,600 字节）。
- 旧固件只认 14 帧包：请先刷第 7 节的新固件，再把生成脚本/头像包换成 24 帧；新固件能同时吃旧的 14 帧包，可以平滑升级。

## 5. 让角色自己按情绪换表情（可选，推荐）

`skills/stackchan-robot/SKILL.md`（仓库里是 `src/skills/stackchan-robot/SKILL.md`）已补充：

- 列出 16 个表情名（原 6 个 + 新增 10 个别名）；
- 允许角色在聊天/说话时按当下的情绪**主动**调用 `set_avatar` 换一个贴合的表情；
- **换不换、换哪个由角色自由决定**，不强制、也不用事先请示；
- 给出情绪→表情参考表（开心→`happy`/`doting`、思考→`thinking`、委屈→`wronged`、冷笑/调侃→`smirk`、生气→`angry`、怀疑→`suspicious`、困倦→`sleepy`、危险→`dangerous`、严肃→`serious` 等）；
- 提醒不要每句都切、不要快速来回切（刷屏式换脸），只在情绪/话题真的变了时自然换一次；换完可以留着，不必切回 `idle`；
- 只有当前取得机器人控制权的对话才能操作；被拒绝或没有控制权时忽略，继续正常聊天；
- 旧对话如果还保留着旧版技能文本，让它重新加载 `stackchan-robot` 技能或开一个新对话即可。

调用示例（角色工具）：

- `set_avatar(face="doting")` → 网关转为 `self.display.set_avatar_slot(index=8)`；
- `set_avatar(face="serious")` 或 `set_avatar(face="slot:15")` → 槽位 15。

## 6. 刷好固件后怎么验证

1. `get_status`：设备已连接，`tools_count` = 50，工具列表里有 `self.display.set_avatar_slot`；
2. `load_avatar_set(archive_path="<你的24帧头像包>.rgb565", mode="layered")`：返回 `ok: true`、`bytes_transferred: 921600`；
3. `set_blink(true)`；再 `set_avatar(face="doting")` 或 `set_avatar(face="slot:15")`，返回 `ok: true` 且 index 正确；
4. 切换角色对话/等一次电量刷新，确认对应角色的 24 帧包被重新生成并加载；右上角电量图标正常。

## 7. 固件编译与刷机

本节按 2026-12-20 的电脑端编译记录整理：源码检查、补丁修复、编译和镜像校验已实际完成；**本次没有在机器人上执行 OTA 或 USB 写入**。刷机前先读 [FLASHING.md](FLASHING.md)，确认已有原厂 16MB Flash 备份，并且机器人已经能通过网络连接手机上的 StackChan 网关。

### 7.1 源码版本与补丁

- 上游仓库：<https://github.com/kisaragi-mochi/stackchan-mcp>
- 版本：`v0.21.0`，commit `8ffa4f42d1b69483987ec1f4b8f60663e78f713d`
- 子模块 `firmware/components/smooth_ui_toolkit` 的锁定提交：`2a18ff5d3fd6b402339d0f4f3c2834f574e3cb05`
- 补丁：[`patches/firmware-16faces.patch`](../patches/firmware-16faces.patch)。它基于干净的 `v0.21.0`，只改 `avatar_set.h`、`avatar_set.cc`、`stackchan.cc`；仓库里这份是最终编译用的修复版（包含第 2 节末尾的无效槽位回滚和换包回退）。

在 PowerShell 里拉源码并应用补丁（把两个目录换成你的短路径）：

```powershell
$Repo = "C:\work\stackchan-mcp"
$Tutorial = "C:\work\stackchan-dsh-tutorial"
git clone --branch v0.21.0 --depth 1 --recursive https://github.com/kisaragi-mochi/stackchan-mcp.git $Repo
Set-Location $Repo
git submodule update --init --recursive
git apply --check "$Tutorial\patches\firmware-16faces.patch"
git apply "$Tutorial\patches\firmware-16faces.patch"
```

`git apply --check` 没有任何输出、退出码为 0 才继续。若失败，通常是源码不是 `v0.21.0` 或工作树已经改过；回到干净的同版本源码重新应用，不要靠手工猜着改。

### 7.2 构建环境与完整命令

需要 **ESP-IDF v5.5.2**。本次实际成功的是 Windows 本地安装：

1. 运行 Espressif 官方 Windows 离线安装包 `esp-idf-tools-setup-offline-5.5.2.exe`（约 1.47GB；官方地址 <https://dl.espressif.com/dl/idf-installer/esp-idf-tools-setup-offline-5.5.2.exe>，本次文件 SHA-256 `fd8ffc8852900adda74779964c4f24aada46927b570bb400bb67c854afa6f7c2`，需确认数字签名是 Espressif）。安装完成后打开开始菜单里的 **ESP-IDF 5.5 PowerShell**；它会激活安装器自带的 Python 3.11 虚拟环境、CMake、Ninja 和 Xtensa 工具链。不要用系统默认的 Python 去跑。
2. 把源码放在**短且只含 ASCII 字符**的路径（例如上面的 `C:\work\stackchan-mcp`）。Windows 下过长的中文/深层路径容易触发路径长度或工具链问题。
3. 在这个 PowerShell 里进入 `firmware`，用仓库的发布脚本编译：

```powershell
Set-Location C:\work\stackchan-mcp\firmware
python .\scripts\release.py stackchan
```

`release.py stackchan` 会先 `idf.py set-target esp32s3`，再给 `sdkconfig` 追加 `stackchan/config.json` 里的配置（包括 `CONFIG_BOARD_TYPE_STACKCHAN=y`、`CONFIG_STACKCHAN_SERVO_FEETECH=y`、`CONFIG_SPIRAM_MODE_QUAD=y` 和 GC0308 摄像头配置），然后 `idf.py build`、`merge-bin`、打包。**不要用 `idf.py set-target esp32s3 && idf.py build` 代替它**：这仓库默认目标可能选到别的板子，导致 PSRAM 配置不匹配、开机反复重启。

首次构建需要联网，ESP-IDF Component Manager 会解析并下载约 69 个组件（本次日志里的 `managed_components/` 和生成的 `dependencies.lock` 就是这一步的产物）；之后编译主要用本地缓存。本次实际用本地 ESP-IDF 完成；上游也提供等价的 Docker 方式（在 `firmware` 目录、PowerShell 中运行）：

```powershell
docker run --rm --cpus=4 --ulimit nofile=65536:65536 -v "${PWD}:/project" -w /project espressif/idf:v5.5.2 python ./scripts/release.py stackchan
```

### 7.3 产物、大小和完整性检查

`release.py` 结束时会打印 `Project build complete.`，并生成：

- `firmware/build/xiaozhi.bin`：**应用镜像，WiFi OTA 只发这一个**。
- `firmware/build/merged-binary.bin`：含 bootloader/分区表/应用/资源的整片镜像，只用于 USB 整片刷写；**不能拿它做 OTA**。
- `firmware/releases/v2.2.6_stackchan.zip`：发布脚本打包的整片 zip，也不是本次 OTA 的输入。

编译后先在电脑上检查（仍用 ESP-IDF PowerShell）：

```powershell
Set-Location C:\work\stackchan-mcp\firmware
$bin = ".\build\xiaozhi.bin"
$size = (Get-Item $bin).Length
if ($size -ge 0x3F0000) { throw "xiaozhi.bin 超过 OTA 槽：$size" }
"size=0x{0:X} ({0} bytes), free={1} bytes" -f $size, (0x3F0000 - $size)
Get-FileHash $bin -Algorithm SHA256
python -m esptool --chip esp32s3 image_info $bin
```

- OTA 槽上限 `0x3F0000` = 4,128,768 字节（见 `firmware/partitions/v2/16m.csv` 的 `ota_0`/`ota_1`）；`xiaozhi.bin` 必须严格小于这个值。
- `esptool image_info` 应显示 `Image version: 1`、`Checksum: ... (valid)`、`Validation Hash: ... (valid)`；不合法就不要发到手机。
- 手机网关还会用 `validate_firmware_image()` 预检：魔数 `0xE9`、ESP32-S3、附加 SHA-256、项目名 `xiaozhi`、board 含 `stackchan`、大小不超 `0x3F0000`。`merged-binary.bin` 会在发送给设备之前被拒绝。

**本次编译的实测参考值（2026-12-20，Windows + 官方 ESP-IDF v5.5.2）**：

- 工程版本 `PROJECT_VER = 2.2.6`，目标 `esp32s3`，板名 `stackchan`，舵机为 MIT 的 FEETECH 路径；没有创建 `sdkconfig.defaults.local`，没有把 Wi-Fi、IP、Token 编进镜像。
- `xiaozhi.bin`：**3,113,200 字节**（`0x2F80F0`），OTA 槽剩余 `0xF7F10` = 1,015,568 字节（约 25%）。
- `xiaozhi.bin` SHA-256：`89b1823e05f3b4e2280dc15a387b77b3480e70b585933ae04d5bd5b3a8075664`
- `xiaozhi.elf` SHA-256（也就是网关读到的 `elf_sha256`）：`572f3bbd7669729492e0fa99f96f31697b3026cce69869302149f392a93cec6e`
- `merged-binary.bin` 本次为 9,981,139 字节。重新编译会因工具链/时间戳/组件解析结果产生不同的哈希或少量大小差异，以上是本次这份文件的参考值；最终以网关预检和 OTA 后回读的 ELF 哈希对照那份镜像自己的值为准。

### 7.4 推荐刷机：手机网关 WiFi OTA

把电脑上的 `xiaozhi.bin` 发到手机本地，然后在已连接机器人的手机 StackChan 网关维护/MCP 会话里调用（普通角色工具白名单不包含刷机）：

```text
upgrade_firmware(firmware_path="<手机本地路径>/xiaozhi.bin", timeout=180)
```

网关会做这些事：

1. 先校验上面的镜像头/项目/板名/大小/ELF SHA-256；不合格直接返回错误，不会联系机器人。
2. 把镜像挂在网关抓取端口的随机、短时、一次性 URL 上，通过已连接的设备工具 `self.upgrade_firmware` 让机器人从**它当前连接的网关地址**下载；所以要确保手机热点/局域网允许机器人和手机互通，且网关的抓取端口没有被防火墙挡住。
3. 等待机器人下载、重启、重连并回读运行信息。默认约一分钟，`timeout` 是等待下载、重启和重连的总上限。

成功时返回的关键字段：`ok: true`、`sent_to_device: true`、`after.elf_sha256` 等于本次镜像的 `image.elf_sha256`。**旧固件和 16 槽固件的版本号都还是 `2.2.6`，不要只看 `after.version` 就宣布升级成功**；要看到 `after.elf_sha256` 等于 `572f3bbd7669729492e0fa99f96f31697b3026cce69869302149f392a93cec6e`，然后按第 6 节确认 `tools_count` 从 49 变成 **50**，并且工具列表里出现 `self.display.set_avatar_slot`。OTA 只写应用分区，保留 NVS 里的 Wi-Fi/网关配置，不需要重新配网。

如果返回 `device_did_not_download` 或超时，通常是机器人到手机网关的抓取端口不通（热点/网络变了、防火墙、手机切了网络），先修网络再重试，不要反复上传。若返回 `running_image_mismatch` / `upgrade_failed_on_device`，说明镜像已发给设备但回读不对；本工程启用了 ESP-IDF 的 OTA 回滚（`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`），新固件未正常确认时引导器会回到上一个可启动的应用槽。此时看机器人屏幕/串口日志，必要时用下一节救回，不要连续重刷。

### 7.5 USB 救回与回滚

仅在 WiFi OTA 不可用或需要救回时用，命令里的 `<PORT>` 换成实际串口。先备份当前可用整片 Flash（`read_flash 0x0 0x1000000` 得到 16,777,216 字节），备份含 Wi-Fi/设备信息，按敏感文件保管。更完整的首次备份/恢复说明见 [FLASHING.md](FLASHING.md)。

- 对已经按本教程刷成上游 `stackchan` 布局、当前从 `ota_0` 启动的机器，USB 只更新应用（保留 NVS），写 `0x20000`：

  ```powershell
  python -m esptool --chip esp32s3 --port <PORT> -b 460800 write_flash 0x20000 .\build\xiaozhi.bin
  ```

  正常应看到 `Hash of data verified`。不要把 `xiaozhi.bin` 写到 `0x0`；`0x0` 是 bootloader 的位置，应用镜像不能单独从那里启动。
- 如果设备之前已经 OTA 过、当前应用槽切到了 `ota_1`，直接写 `0x20000`（`ota_0`）后可能仍从旧槽启动。上游给出的处理是先清 `otadata` 再写：`python -m esptool --chip esp32s3 --port <PORT> -b 460800 erase_region 0xd000 0x2000`，然后回到上一条命令。**执行前先确认端口和分区未被改过**；不想动分区选择，就直接恢复整片备份。
- 恢复原厂 / 某一版能正常启动的整片备份：核对文件大小 16,777,216 字节和已知哈希后写回 `0x0`：

  ```powershell
  python -m esptool --chip esp32s3 --port <PORT> -b 460800 write_flash 0x0 <你的整片备份>.bin
  ```

  备份是唯一的原厂退路；`merged-binary.bin` 只适合在已确认布局和懂后果时做整片重装，不要把它当作“恢复原厂”的替代。
- USB 救回或恢复后，重新按第 6 节查设备连接、`tools_count=50` 和 `self.display.set_avatar_slot`；如果只是首装、换分区或从很老/非本仓库固件过来，先按 [FLASHING.md](FLASHING.md) 走完整备份与整片流程，不要直接套用 app-only 命令。

### 7.6 常见问题速查

- `git apply --check` 失败：确认 tag `v0.21.0`、commit `8ffa4f4`，并确认没有对那三个文件做过别的修改。
- 编译报缺少 Kconfig / 首次 `set-target` 提示重新构建：让 `release.py stackchan` 继续跑，它会追加板级 `sdkconfig` 后重新配置；不要只跑裸 `idf.py build`。
- Windows 报路径过长：把仓库移到短 ASCII 路径重新打开 ESP-IDF PowerShell。
- 报固件大于 `0x3F0000`：精简调试/附加资源；不要通过删分区表或改 OTA 槽上限硬塞。
- 已升级但屏幕/工具没变化：先核对 OTA 返回的 `after.elf_sha256` 是否真的变成上面的新 ELF；版本号仍是 `2.2.6` 是正常的。再核对手机网关和头像包是否也已更新到 16 槽版本。

## 8. 注意与限制

- 16 表情的矩阵模式（16×3×5=240 帧）超出 PSRAM 预算，不支持；请使用 layered 模式。
- 头像图片和生成素材包含个人创作，不要提交到公开仓库；本仓库只放脚本、格式和示例名。
- 新固件兼容旧的 6 表情 14 帧包；但**旧固件不认识 24 帧包**，升级时先刷固件，再换 24 帧头像包。
- 角色主动换表情只是可选的表达能力，不是必须；不要让角色为了换表情打断说话/刷屏。
