# Multi-IMSI Home Switcher（中文主页）

*面向 Multi-IMSI SIM/eSIM 卡及 PC/SC VoWiFi 网关的安全诊断与 HOME 身份恢复工具。*

**语言**：[English](./README.md) | 简体中文 | [完整原理与实操教程](./DITO_Multi_IMSI_切回HOME身份教程.md)  
**关联主程序（VoHive2）**：[`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release)（[Releases 下载页](https://github.com/iniwex5/vohive-release/releases)）

---

## 项目简介

Multi-IMSI 漫游卡（例如菲律宾 **DITO**，HOME PLMN `515-66`）在海外驻网后，卡内 Applet 会把 `EF_IMSI` 切换到漫游副身份（如 `204-04`）。插入纯 USB CCID 读卡器配合 **VoHive2** 使用时，由于没有手机基带驱动 USAT/STK 轮询，卡片会一直停留在漫游身份，导致 VoHive2 卡在 **「正在观察 VoWiFi HOME 身份」/「VoWiFi 身份准备失败」**。

本工具通过 `PC/SC`（`pyscard`）发送标准 **3GPP TS 31.111 / ETSI TS 102 223** USAT/STK 指令（`TERMINAL PROFILE` → `ENVELOPE No Service` → `STATUS` 主动轮询 → `PROVIDE LOCAL INFORMATION` → `REFRESH`），诱导卡片自身将 `EF_IMSI` 切回归属地主身份——**不直接修改 `EF_IMSI` 文件，也不执行任何 eSIM Profile 管理操作**。

> ⚠️ **重要区分**：SIM 卡切回 HOME IMSI 成功（`imsi_verified: true`）与 VoWiFi 注册成功（`vowifi_registered: null`）是两件独立的事。IMSI 恢复后，VoWiFi 能否注册仍取决于 VoHive2 配置、网络、ePDG 连通性与运营商权限。

---

## 🤖 AI Agent 执行提示词（支持 Claude Code / Codex / OpenCode / Hermes / Antigravity）

执行前请先阅读 [`AGENTS.md`](./AGENTS.md)。**不建议**直接从变动中的 `main` 分支拉取脚本并立刻以 `root` 运行；请优先下载固定版本号的 Release 并校验 `SHA256`，或在本地检出仓库审核代码后运行。

```text
请严格遵循 https://github.com/billzai/multi-imsi-home-switcher 仓库中的 AGENTS.md（配套主程序 VoHive2: https://github.com/iniwex5/vohive-release），检测并恢复我当前 Linux / WSL2 USB CCID 读卡器内 Multi-IMSI 卡的 HOME IMSI（默认菲律宾 DITO：MCC=515, MNC=66；如我另有指定以我为准）。

### ⚠️ 绝对安全红线
1. 绝对禁止删除、禁用、格式化或重置任何 eSIM Profile / eUICC（严禁向 ISD-R `A0000005591010FFFFFFFF8900000100` 发送任何指令）。
2. 绝对禁止触发 STK Menu Selection (`0xD3`) 或 `LPAe Menu` (`0xF1`)；如切卡失败，严禁尝试未验证的写卡指令。
3. 禁止直接从 `main` 盲目拉取脚本以 root 运行；请使用固定 Release 版本或本地已检出/校验过 SHA256 的仓库代码。
4. 禁止执行 `wsl --shutdown`、修改 Windows 侧文件，或擅自修改用户的 systemd unit 文件；读卡器检测命令必须加超时（如 `sudo timeout 3 pcsc_scan -r`）。

### 执行步骤
1. **检查与安装依赖**：确保已安装 `pcscd`、`pcsc-tools`、`python3-pyscard`。
2. **前置只读检测**：
   - 若正在运行 VoHive2，先获取确认或使用 `--manage-vohive2` 自动协调服务（会在异常或 Ctrl+C 时恢复服务原状）。
   - 先运行 `sudo python3 switch_home_imsi.py --list-readers` 与 `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --inspect --json`。
   - 若检测到多个读卡器，立即停下来让我明确指定 `--reader-index` 或 `--reader-name`。
   - 若 `status == "already_home"`，直接安全退出并恢复服务，不发任何 STK 指令。
3. **执行切换与校验退出码**：
   - 运行 `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json`（若为未验证运营商，必须先经过我确认再加 `--allow-unverified`）。
   - 必须检查 JSON 中 `exit_code == 0`、`imsi_verified == true` 且 **`final_plmn == "51566"`**（切勿把 `initial_plmn` 当结果；默认保持 IMSI 脱敏，不要传 `--show-raw-imsi`）。
   - 若 `exit_code != 0`，立即如实报告失败状态与错误码，切勿假定成功并盲目重启 VoWiFi。
4. **恢复 VoHive2 并分别汇报状态**：
   - 若手动恢复，按顺序执行：`sudo systemctl stop pcscd.service` → `sleep 1` → `sudo systemctl start vohive2.service` → `sleep 1` → 若因 `Wants=pcscd.service` 再次拉起则再执行一次 `sudo systemctl stop pcscd.service`。
   - 验证 `vohive2.service` 为 `active`、`pcscd.service` 为 `inactive`；随后分别汇报「SIM HOME IMSI 恢复结果」与「VoHive2 服务状态」（注意 VoWiFi 是否注册成功需另行在 VoHive2 观察，不能混为一谈）。
```

---

## 📦 关联主项目与从零部署：VoHive2

### 1. 两个仓库的关系
- **[`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release)**（主程序）：Rust 编写的 VoWiFi/IMS 网关单二进制（支持 Linux `amd64/arm64/armv7` 与 macOS Universal DMG），管理页默认 `https://localhost:7575`。官方仓库已声明原 Telegram 群已注销且群名已被抢注，请勿点击任何冒充官方群组的链接。
- **`multi-imsi-home-switcher`**（本仓库）：仅在 Multi-IMSI 卡锁在漫游身份时临时执行一次切回 HOME 身份的工具；VoHive2 捕获到归属地 IMSI（`is_home: true`）后，日常仍由 VoHive2 独立运行。

### 2. VoHive2 部署要点（Linux / WSL2）
1. 从 [VoHive2 Releases](https://github.com/iniwex5/vohive-release/releases) 下载对应架构二进制并 `chmod +x`。
2. **WSL2 直通 USB CCID 读卡器**：Windows 管理员 PowerShell 执行 `usbipd list` → `usbipd bind --busid <BUSID>` → `usbipd attach --wsl --busid <BUSID>`，然后在 WSL2 执行 `lsusb` 确认。
3. **systemd 避坑**：VoHive2 通过 `usbfs` 直连读卡器，与 `pcscd` 互斥。编写 `vohive2.service` 时**不要**加 `Wants=pcscd.service`，避免启动时被 `pcscd` 抢占接口报 `Resource busy (os error 16)`。

---

## 🚀 手动常用命令

```bash
# 列出可用读卡器（多读卡器时必须显式指定）
sudo python3 switch_home_imsi.py --list-readers

# 只读检测当前 EF_IMSI，不发送 STK 指令
sudo python3 switch_home_imsi.py --inspect --json

# 预览切换计划（dry-run）
sudo python3 switch_home_imsi.py --dry-run

# 执行 DITO (515-66) HOME 身份恢复并输出结构化 JSON（默认脱敏 IMSI）
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json

# 自动管理 vohive2.service / pcscd.service 并在退出或 Ctrl+C 时安全恢复原状
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --manage-vohive2 --json

# 若默认精简 scoped Terminal Profile 未能唤醒某张卡片，可回退使用 v0.1 实测全量 compat 配置
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --terminal-profile compat --verbose
```

---

## 📄 文档与工程结构

- [`DITO_Multi_IMSI_切回HOME身份教程.md`](./DITO_Multi_IMSI_切回HOME身份教程.md) — 五步唤醒原理、3GPP BCD 编码、实测 APDU 速查表
- [`AGENTS.md`](./AGENTS.md) — AI Agent 执行规范与退出码定义
- [`COMPATIBILITY.md`](./COMPATIBILITY.md) — 运营商兼容性矩阵（仅 DITO PH `515-66` 已实测通过）
- [`SECURITY.md`](./SECURITY.md) / [`CONTRIBUTING.md`](./CONTRIBUTING.md) / [`CHANGELOG.md`](./CHANGELOG.md) / [`LICENSE`](./LICENSE)
- `src/multi_imsi_switcher/` 与 `tests/` — 模块化源码与 29 项 Mock PC/SC 自动化测试
