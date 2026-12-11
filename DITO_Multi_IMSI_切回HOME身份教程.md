# 通过 PC/SC + 标准 USAT/STK 指令将 Multi-IMSI 漫游卡切回 HOME 身份（以菲律宾 DITO + VoHive2 为例）

> **关联主项目（VoHive2）**：[`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release)（[Releases 下载页](https://github.com/iniwex5/vohive-release/releases)）  
> **适用场景**：将支持 Multi-IMSI（多号切换）的海外 eSIM / SIM 卡插入 USB CCID 读卡器配合 VoHive2 使用时，卡片因此前在海外漫游而锁在漫游副 IMSI（例如 Vodafone NL `204-04`），导致 VoHive2 持续卡在 **「正在观察 VoWiFi HOME 身份」 / 「VoWiFi 身份准备失败」**。
>
> **核心思路**：不依赖实体手机基带，直接在 Linux / WSL2 中通过 `pcscd` + `pyscard` 发送标准 **3GPP TS 31.111 / ETSI TS 102 223** USAT/STK 指令，唤醒卡内 Applet 使其自行切换身份——**不直接修改 `EF_IMSI` 文件，也不执行任何 eSIM Profile 管理操作**。

---

## 〇、前置部署清单（还没装 VoHive2 的看这里）

1. **下载 VoHive2**：从 [`iniwex5/vohive-release/releases`](https://github.com/iniwex5/vohive-release/releases) 下载对应架构的二进制（如 `vohive2-linux-amd64-musl-*-upx`），解压/放到 `~/vohive2/` 并 `chmod +x`。（注意官方首页提示：原 Telegram 群已注销且群名已被抢注，切勿轻信假群链接。）
2. **直通读卡器（WSL2）**：在 Windows 管理员 PowerShell 中运行 `usbipd list` → `usbipd bind --busid <BUSID>` → `usbipd attach --wsl --busid <BUSID>`，然后在 WSL2 用 `lsusb` 确认读卡器已识别。
3. **配置 `systemd`（避坑）**：VoHive2 通过 `usbfs` 直连读卡器，与 `pcscd` 互斥。编写 `/etc/systemd/system/vohive2.service` 时**不要**加入 `Wants=pcscd.service`，否则启动 VoHive2 会拉起 `pcscd` 抢占 USB 接口并报 `Resource busy (os error 16)`。
4. **打开控制台**：启动 `vohive2.service` 后访问 `https://localhost:7575`。若发现 DITO 卡停在「正在观察 VoWiFi HOME 身份」，继续按下面教程操作即可。

---

## 一、问题背景与根因

1. **Multi-IMSI 卡在纯读卡器上“失忆”**
   - DITO（归属 PLMN `515-66`，ICCID 前缀 `896366`）属于 Multi-IMSI 漫游卡。离开菲律宾并在海外网络驻网后，卡内 STK Applet 会自动将 `EF_IMSI` (`6F07`) 切换为漫游副身份（如 `20404xxxxxxxxxx`）。
   - 正常手机基带会持续与 SIM 卡进行 USAT/STK 交互（下发 `TERMINAL PROFILE`、上报 `Location Status`、按卡片要求定时轮询 `STATUS`）；而纯 USB CCID 读卡器只读取文件与跑鉴权，不会主动驱动 STK 状态机，导致卡片一直停留在漫游 IMSI。
2. **VoHive2 的 `vowifi_imsi: capture` 拦截机制**
   - 在 VoHive2 的运营商选择器配置（`carrier-profiles/selectors/20404.yaml`）中，DITO 配置了 `vowifi_imsi: capture`。
   - VoHive2 必须先从卡上观测并捕获到一次 `51566` 的 HOME IMSI（并在数据库中标记 `is_home: true`），才会放行后续 ePDG IKE/EAP-AKA 建链；否则会一直停留在观察阶段重试。

---

## 二、核心原理：为什么单发 `Location Status` 不生效？

实测发现，仅向卡片发送 `ENVELOPE (Location Status: 515-66 Normal Service)` 时，卡片只会静默返回 `SW=9000`，并不会切回 IMSI。

真正唤醒该类 Multi-IMSI Applet 的**关键机制**是完整走通 **「握手 → 脱网事件 → `STATUS` 主动轮询 → 回传归属地位置 → `REFRESH`」** 五步闭环：

```text
终端 (PC/SC)                                       SIM 卡 (USIM + STK Applet)
   |                                                          |
   |--- 1. TERMINAL PROFILE (80 10 ...) -------------------->|
   |<-- SW=91 34 ---------------------------------------------|
   |--- FETCH / TR: SET UP MENU (0x25) -------------------->|
   |--- FETCH / TR: SET UP EVENT LIST (0x05: 03,09,0A) ----->|
   |--- FETCH / TR: POLL INTERVAL (0x03: 16s) -------------->|  (卡片要求定期 STATUS 轮询)
   |                                                          |
   |--- 2. ENVELOPE: Location Status = No Service (80 C2) -->|
   |<-- SW=90 00 (仅记录状态，暂不触发主动指令) --------------|
   |                                                          |
   |--- 3. STATUS 主动轮询 (80 F2 00 0C 00) ----------------->|  ★ 关键唤醒步骤
   |<-- SW=91 0B ---------------------------------------------|
   |--- 4. FETCH (80 12 00 00 0B) -------------------------->|
   |<-- PROVIDE LOCAL INFORMATION (0x26, qual=0x00) ---------|  (卡片反问当前基站 MCC/MNC)
   |--- TERMINAL RESPONSE: 回传 515-66 位置 TLV (80 14) ----->|  (93 07 15 F5 66 00 01 00 01)
   |<-- SW=91 0B ---------------------------------------------|
   |--- 5. FETCH (80 12 00 00 0B) -------------------------->|
   |<-- REFRESH (0x01, qual=0x03) ---------------------------|  ★ 卡片完成内部 IMSI 切换
   |--- TERMINAL RESPONSE: Result=00 (80 14) --------------->|
   |<-- SW=90 00 ---------------------------------------------|
```

### 归属地 PLMN 的 3GPP BCD 编码规则（可举一反三）

在 `PROVIDE LOCAL INFORMATION` 的 `TERMINAL RESPONSE` 中，Location Information TLV 格式为：

```text
93 07 [PLMN 3字节] [LAC 2字节] [CellID 2字节]
```

以菲律宾 DITO（MCC=`515`, MNC=`66`）为例，编码为 **`93 07 15 F5 66 00 01 00 01`**：
- **第 1 字节 `15`**：`(MCC第2位 << 4) | MCC第1位` = `(1 << 4) | 5` = `0x15`
- **第 2 字节 `F5`**：`(MNC第3位 << 4) | MCC第3位` = `(F << 4) | 5` = `0xF5`（2 位 MNC 补 `F`）
- **第 3 字节 `66`**：`(MNC第2位 << 4) | MNC第1位` = `(6 << 4) | 6` = `0x66`
- **LAC / Cell ID**：填合法非零占位值 `00 01` / `00 01` 即可。

> 本仓库脚本 [`switch_home_imsi.py`](./switch_home_imsi.py) 已内置上述 BCD 自动编码，可直接通过 `--mcc` 和 `--mnc` 适配其他运营商（例如 `--mcc 234 --mnc 10` 或 `--mcc 310 --mnc 260`）。

---

## 三、⚠️ 安全红线（操作前必读）

1. **严禁触碰 ISD-R（`A0000005591010FFFFFFFF8900000100`）**：切勿向 eUICC 管理应用发送删除、禁用或重置指令，防止有换机次数上限的 eSIM 报废。
2. **严禁触碰未知 STK 菜单**：`v0.2.0` 的默认拒绝安全策略已在底层直接拦截所有 `0xD3`（Menu Selection，含 `LPAe Menu` `0xF1`）与 `0xD7`（Timer Expiration）。
3. **默认拒绝与真实身份校验**：本仓库脚本只允许访问 `3F00`/`2F00`/`2FE2`/`6F07`/`6FAD` 和 USIM AID 的只读操作，以及标准 USAT/STK `0xD6`（仅 Location Status）和轮询指令；不直接修改 `EF_IMSI`，不执行 eSIM Profile 管理操作，未知/未实现 STK 指令（含 `TIMER MANAGEMENT` 与非 `0x00` 位置查询）默认回复 `0x30`（超出终端能力）。
4. **局限说明**：`--timeout` 为 APDU 之间的协作式超时（无法强行中断已在底层阻塞的 `SCardTransmit`）；`--manage-vohive2` 仅限 Linux systemd。

---

## 四、实操步骤

### 第 1 步：安装依赖并切换读卡器占用

VoHive2 通过 `usbfs` 直连读卡器，与 `pcscd` 互斥，必须先停止 `vohive2` 再启动 `pcscd`：

```bash
# 1. 安装 PC/SC 工具与 pyscard（Ubuntu / Debian）
sudo apt-get update && sudo apt-get install -y pcscd pcsc-tools python3-pyscard

# 2. 停止 VoHive2，启动 pcscd
sudo systemctl stop vohive2.service
sudo systemctl start pcscd.service

# 3. 验证读卡器在线（务必加 timeout 防阻塞；WSL2 需加 sudo 通过 polkit 鉴权）
sudo timeout 3 pcsc_scan -r
# 正常输出示例：0: Alcor Link AK9563 00 00
```

### 第 2 步：运行切号脚本（`v0.2.0`）

请使用本仓库 [`switch_home_imsi.py`](./switch_home_imsi.py)（内含 `src/multi_imsi_switcher/` 安全校验、默认 IMSI 脱敏、幂等检测、严格退出码与结构化 JSON 输出）：

```bash
# 1. 先只读检查当前 ICCID / IMSI / EF_AD（不触发任何 STK 操作；exit_code=0 仅表示检查成功）
sudo python3 switch_home_imsi.py --inspect --json

# 2. 执行 DITO (515-66) 切换（默认使用已实测通过的 compat 配置；输出脱敏 IMSI/ICCID）
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json

# 3. 如需查看详细 APDU 交互：
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --verbose

# 4. 试用严格按 ETSI TS 102 223 §5.2 编写的 scoped Profile 或其他未验证运营商，需显式加 --allow-unverified：
# sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --terminal-profile scoped --allow-unverified --json
# sudo python3 switch_home_imsi.py --mcc 234 --mnc 10 --allow-unverified --json
```

预期输出中会看到（默认脱敏保护）：
- `Initial IMSI: 20404********** (PLMN=20404)`
- `[FETCH] cmd=0x26 (PROVIDE LOCAL INFORMATION) qual=0x00` → 回传 `930715F56600010001`
- `[FETCH] cmd=0x01 (REFRESH) qual=0x03` → 收到 `REFRESH` 指令
- `Final IMSI  : 51566********** (PLMN=51566)`
- `Final State: verified`、`Target Verified: YES`、`action_performed: true`、`exit_code=0`（若中途异常则 `final_imsi: null` 且 `final_state: "unknown"`）

> 如希望一步完成停/启 VoHive2 并保证在 `Ctrl+C` 时恢复服务原状，也可直接加上 `--manage-vohive2`。

### 第 3 步：释放 PC/SC 并恢复 VoHive2（避坑指南）

> **常见坑**：如果 `vohive2.service` 单元中配置了 `Wants=pcscd.service`，执行 `systemctl start vohive2` 时 systemd 会顺带把 `pcscd` 重新拉起，导致 VoHive2 报 `Resource busy (os error 16)`。

按以下顺序恢复即可确保 VoHive2 顺利接管 USB 读卡器：

```bash
sudo systemctl stop pcscd.service
sleep 1
sudo systemctl start vohive2.service
sleep 1
# 若 vohive2.service 带有 Wants=pcscd.service，启动后需再停一次 pcscd 释放 USB 接口
sudo systemctl stop pcscd.service
```

### 第 4 步：验证 VoHive2 捕获成功

查看 VoHive2 日志，确认 `EF_IMSI` 已变为 `51566xxxxxxxxxx` 且状态就绪：

```bash
tail -n 30 ~/vohive2/config/logs/app.log | grep -E 'EF_IMSI|组合设备运行时已启动|IMS 初始运营商策略'
```

此时 VoHive2 已将 `51566...` 记录为 `is_home: true`，进入 Web 管理面板（`https://localhost:7575`）开启该卡 VoWiFi 开关即可跳过「正在观察 VoWiFi HOME 身份」直接拉起注册。

---

## 五、实测关键 APDU 速查表

| 阶段 | 指令 | APDU (Hex) | 响应与作用 |
| :--- | :--- | :--- | :--- |
| 1 | `TERMINAL PROFILE` | `80 10 00 00 14 FF FF FF FF 7F FF 00 FF FF 00 00 00 00 00 00 00 03 00 00 00` | `91 34` → 依次下发菜单、`SET UP EVENT LIST`、`POLL INTERVAL` |
| 2 | `ENVELOPE (No Service)` | `80 C2 00 00 0C D6 0A 99 01 03 82 02 82 81 9B 01 02` | `90 00`（卡片进入待位置确认状态） |
| 3 | `STATUS` 主动轮询 | `80 F2 00 0C 00` | **`91 0B`**（唤醒卡片 STK 状态机） |
| 4 | `FETCH` #1 | `80 12 00 00 0B` | `D009810301260082028182`（`PROVIDE LOCAL INFORMATION`） |
| 5 | `TERMINAL RESPONSE` #1 | `80 14 00 00 15 81 03 01 26 00 82 02 82 81 83 01 00 93 07 15 F5 66 00 01 00 01` | **`91 0B`**（回传 `515-66` 位置信息） |
| 6 | `FETCH` #2 | `80 12 00 00 0B` | `D009810301010382028182`（下发 `REFRESH` `0x01`） |
| 7 | `TERMINAL RESPONSE` #2 | `80 14 00 00 0C 81 03 01 01 03 82 02 82 81 83 01 00` | `90 00`（`EF_IMSI` 已切换为 `51566xxxxxxxxxx`） |
