# Multi-IMSI Home Switcher（中文主页）

*面向 Multi-IMSI SIM/eSIM 卡及 PC/SC VoWiFi 网关的安全诊断与 HOME 身份恢复工具。*

**语言**：[English](./README.md) | 简体中文 | [完整原理与实操教程](./DITO_Multi_IMSI_切回HOME身份教程.md)  
**关联主程序（VoHive2）**：[`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release)（[Releases 下载页](https://github.com/iniwex5/vohive-release/releases)）

---

## 适用范围、安全边界与已知限制

- **平台支持与并发锁**：面向 **Linux / WSL2**（`pcscd` + `python3-pyscard`）。`--manage-vohive2` **仅支持 Linux systemd**；非 Linux 平台可正常查看 `--help` / `--version` 并拒绝 `--manage-vohive2`。在 Linux/WSL2 下，`OperationLock`（POSIX `fcntl.flock`）覆盖 `--inspect`、`--dry-run`、`switch` 与 `--manage-vohive2` 的同权限域互斥（root 使用 `/run/lock/...`，普通用户使用 `$XDG_RUNTIME_DIR` 或按 UID 隔离的临时锁文件，不支持 root 与普通用户跨权限共用同一锁）。
- **工具行为（有限 USAT/STK 终端模拟器）**：仅执行只读 USIM 文件操作（`3F00`、`2F00`、`2FE2` `EF_ICCID`、`6F07` `EF_IMSI`、`6FAD` `EF_AD`、USIM AID）以及有限子集的 **3GPP TS 31.111 / ETSI TS 102 223** USAT/STK 指令（`TERMINAL PROFILE`、`ENVELOPE 0xD6 Location Status`、`STATUS`、`FETCH`、`TERMINAL RESPONSE`）。本工具**不实现完整手机终端标准能力**：`POLL INTERVAL (0x03)` 仅回执记录而不动态调度底层轮询时钟；`REFRESH` 仅以 USIM 重选+重读 `EF_IMSI`/`EF_AD` 响应 `0x00`–`0x03`（其中仅 `0x03` 经真卡实测，`0x04`–`0x06` 均以 `0x30` 拒绝）；`PROVIDE LOCAL INFORMATION` 拒绝 IMEI 等非 `0x00` 查询（`0x30`）；未知指令一律回 `0x30`。**不直接写入 `EF_IMSI`，也不执行任何 eSIM Profile 管理操作**。
- **安全边界（不做过度承诺）**：
  - 所有出站 APDU 经默认拒绝校验器（`src/multi_imsi_switcher/safety.py`）过滤，拦截 ISD-R（`A0000005591010...`）、`0xD3` 菜单选择、`0xD7` 定时器事件及未授权 FID/CLA-INS。
  - SIM 卡内 Applet 为厂商私有实现，任何软件工具都无法保证对未知卡片“绝对零风险”；工具在切换前会核对 `EF_ICCID` 与 `EF_IMSI`，非目标已验证卡片或未验证运营商/Profile 默认只读，需显式 `--allow-unverified` 才允许执行切换。
- **超时模型说明**：`--timeout` 属于**APDU 之间的协作式超时**（`timeout_model: "cooperative_between_apdus"`），超过截止时间后会中止后续步骤，但**无法强行打断已在底层阻塞的 PC/SC `SCardTransmit` 调用**。
- **Terminal Profile 验证状态**：
  - `compat`（默认）：已在实体 DITO 卡完成 `204-04 -> 515-66` 端到端切卡硬件验证。
  - `scoped`：严格按 **ETSI TS 102 223 §5.2** 编码（Byte 1 `0x01`、Byte 2 `0x01`、Byte 3 `0xE8`、Byte 4 `0x40`、Byte 5 `0x11`、Bytes 6–20 `0x00`），仅通过 Mock PC/SC 测试，**尚未完成漫游到归属地的端到端真卡切换验证**（需 `--allow-unverified`）。
- **SIM 恢复与 VoWiFi 注册分离**：`imsi_verified: true` 仅代表 `EF_IMSI` 已匹配目标 PLMN（且在可读出 `EF_AD` 时 MNC 位数一致）。`vowifi_registered` 恒为 `null`，VoWiFi 能否上线仍取决于 VoHive2、网络、ePDG 与运营商鉴权。

---

## 🤖 AI Agent 执行提示词

执行前请先阅读 [`AGENTS.md`](./AGENTS.md)。请优先使用固定 Release 版本（校验 `sha256sum`）或本地审核过的仓库副本，不要直接将变动中的 `main` 脚本盲目管道给 `sudo python3`。

```text
请严格遵循 https://github.com/billzai/multi-imsi-home-switcher 仓库中的 AGENTS.md（配套主程序 VoHive2: https://github.com/iniwex5/vohive-release），检测并恢复我当前 Linux / WSL2 USB CCID 读卡器内 Multi-IMSI 卡的 HOME IMSI（默认菲律宾 DITO：MCC=515, MNC=66；如我另有指定以我为准）。

### ⚠️ 绝对安全红线
1. 绝对禁止删除、禁用、格式化或重置任何 eSIM Profile / eUICC（严禁向 ISD-R `A0000005591010FFFFFFFF8900000100` 发送任何指令）。
2. 绝对禁止触发 STK Menu Selection (`0xD3`) 或 `LPAe Menu` (`0xF1`)；如切卡失败，严禁尝试未验证的写卡指令。
3. 禁止直接从 `main` 盲目拉取脚本以 root 运行；请使用固定 Release 版本或本地已检出/校验过 SHA256 的仓库代码。
4. 禁止执行 `wsl --shutdown`、修改 Windows 侧文件，或擅自修改用户的 systemd unit 文件；读卡器检测命令必须加超时（如 `sudo timeout 3 pcsc_scan -r`）。

### 执行步骤
1. **检查与安装依赖**：确保已安装 `pcscd`、`pcsc-tools`、`python3-pyscard`。
2. **前置只读检测（先确认服务权限）**：
   - 如 VoHive2 正在运行，必须先经我明确确认后再使用 `--manage-vohive2`（仅协调 `vohive2.service` / `pcscd.service` / `pcscd.socket` 启停与还原，绝不修改 unit 文件）。
   - 先运行 `sudo python3 switch_home_imsi.py --list-readers` 与 `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --inspect --json`（按需加 `--manage-vohive2`）。
   - 注意：`--inspect` 或 `--dry-run` 返回 `exit_code=0` 仅代表只读检查成功（`action_performed: false`、`final_imsi: null`），**不代表**已完成 HOME 身份恢复。
   - 若检测到多个读卡器或 `card_match == false`，立即停下来向我确认，不要盲目切卡。
   - 若 `status` 为 `inspect_already_home`、`already_home` 或 `prefix_matched`（`action_performed: false`）：直接停止切卡并恢复服务，不发任何 STK 指令（仅 `imsi_verified == true` 代表含 `EF_AD` 的完全校验）。
   - 若 `status == "inspect_prefix_matched"`（`imsi_verified: false`、`plmn_match_confidence: "prefix_only_ambiguous"`）：IMSI 前缀匹配但缺少 `EF_AD` 校验，**禁止盲目执行切换**，先向我报告等待决定。
   - 仅当 `status == "inspect_roaming"` 时继续：
3. **执行切换与校验结果**：
   - 运行 `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json`（如经我确认启用服务协调则加 `--manage-vohive2`；若为未验证运营商、非 DITO 卡或 `scoped` Profile，必须先经我明确确认再加 `--allow-unverified`）。
   - 必须检查 JSON 中 `exit_code == 0`、`action_performed == true`、`final_state == "verified"`、`imsi_verified == true` 且 **`final_plmn == "51566"`**（若为 `prefix_matched`、`exit_code != 0` 或 `final_state == "unknown"`，须如实报告；默认保持 IMSI/ICCID 脱敏，不要传 `--show-raw-imsi`）。
4. **恢复 VoHive2 并分别汇报状态**：
   - 若启用了 `--manage-vohive2`，必须确认 JSON 中 `service_restored == true`（内部会核对 `vohive2.service`、`pcscd.service`、`pcscd.socket` 全部回到原始状态）；如为 `false` 必须如实报告 `service_restore_error`。
   - 分别汇报「SIM HOME IMSI 恢复结果」与「VoHive2 服务 / VoWiFi 注册状态」（两者不可混为一谈）。
```

---

## 📦 关联主项目与 VoHive2 部署要点

- **[`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release)**：VoWiFi/IMS 核心网关（支持 Linux `amd64/arm64/armv7` 与 macOS Universal DMG）。官方仓库首页已声明原 Telegram 交流群已注销且群名已被抢注，请仅从官方 Releases 下载。
- **WSL2 直通**：Windows 管理员 PowerShell 执行 `usbipd list` → `usbipd bind --busid <BUSID>` → `usbipd attach --wsl --busid <BUSID>`，WSL2 内用 `lsusb` 确认。
- **systemd 避坑**：VoHive2 通过 `usbfs` 直连读卡器，与 `pcscd` 互斥；编写 `/etc/systemd/system/vohive2.service` 时**不要**添加 `Wants=pcscd.service`，避免抢占报错 `Resource busy (os error 16)`。

---

## 🚀 手动常用命令

```bash
# 列出可用读卡器（多读卡器时必须显式指定）
sudo python3 switch_home_imsi.py --list-readers

# 只读检测 EF_ICCID / EF_IMSI / EF_AD（不发送 STK 指令）
sudo python3 switch_home_imsi.py --inspect --json

# 预览切换计划（dry-run）
sudo python3 switch_home_imsi.py --dry-run --json

# 执行 DITO (515-66) HOME 身份恢复（默认使用已实测的 compat 配置）
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json

# Linux systemd 下自动协调 vohive2.service / pcscd.service / pcscd.socket 状态
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --manage-vohive2 --json

# 试用符合 ETSI TS 102 223 §5.2 的 scoped Profile（实验性，需显式授权）
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --terminal-profile scoped --allow-unverified --json
```

---

## 📄 文档与工程结构

- [`DITO_Multi_IMSI_切回HOME身份教程.md`](./DITO_Multi_IMSI_切回HOME身份教程.md) — 五步唤醒原理、3GPP BCD 编码、实测 APDU 速查表
- [`AGENTS.md`](./AGENTS.md) — AI Agent 执行规范与退出码/JSON 字段定义
- [`COMPATIBILITY.md`](./COMPATIBILITY.md) — 运营商与 Terminal Profile 兼容性矩阵
- [`SECURITY.md`](./SECURITY.md) / [`CONTRIBUTING.md`](./CONTRIBUTING.md) / [`CHANGELOG.md`](./CHANGELOG.md)
- [`LICENSE`](./LICENSE) — MIT 许可证（待仓库所有者在合入 `main` 发布 `v0.2.0` 前最终确认）
- `tests/` — 41 项 Mock PC/SC 与混合模拟硬件帧回归测试（`pytest -v`；CI 仅验证模拟环境，不代表实体 SIM 卡测试）
