# Multi-IMSI Home Identity Switcher (VoHive2 / USB CCID)

通过标准 **3GPP TS 31.111 / ETSI TS 102 223** USAT/STK 指令（`PC/SC` + `pyscard`），将锁在漫游副身份（如 `204-04`）的 Multi-IMSI SIM/eSIM 无损切回归属地 HOME 身份（如菲律宾 DITO `515-66`），彻底解决 VoHive2 卡在 **「正在观察 VoWiFi HOME 身份」/「VoWiFi 身份准备失败」** 的问题。

---

## 🤖 一键丢给 AI 自动执行的提示词

> 可直接复制下方整段提示词发给 **Claude Code / Codex / OpenCode / Hermes / Antigravity** 等终端 AI Agent，让它自动完成依赖安装、切回 HOME IMSI 与 VoHive2 恢复：

```text
请帮我使用 https://github.com/billzai/multi-imsi-home-switcher 中的方案，把插在当前 Linux / WSL2 USB CCID 读卡器里的 Multi-IMSI 卡从漫游 IMSI 切回 HOME IMSI（默认菲律宾 DITO：MCC=515, MNC=66；如我另有指定请以我指定的 MCC/MNC 为准），并恢复 VoHive2 在线。

### ⚠️ 绝对安全红线（执行全程严格遵守）
1. 绝对禁止删除、禁用、格式化或重置任何 eSIM Profile / eUICC（严禁向 ISD-R `A0000005591010FFFFFFFF8900000100` 发送任何指令）。
2. 绝对禁止触发任何未知 STK 菜单或 `LPAe Menu`（如 Item ID `0xF1`）；若脚本未捕获到预期结果也严禁盲发其他写卡指令。
3. 仅允许使用标准 USIM 读指令（`00 A4`/`00 B0`/`00 B2`/`00 C0`）与标准 USAT/STK 指令（`80 10`/`80 12`/`80 14`/`80 C2`/`80 F2`）。
4. 禁止执行 `wsl --shutdown` 或修改 Windows 侧文件；检测读卡器命令必须加超时（如 `sudo timeout 3 pcsc_scan -r`）。

### 执行步骤
1. **安装依赖**：检查并安装 `pcscd`、`pcsc-tools`、`python3-pyscard`（`sudo apt-get update && sudo apt-get install -y pcscd pcsc-tools python3-pyscard`）。
2. **释放读卡器给 PC/SC**：
   - 干净停止 VoHive2（`sudo systemctl stop vohive2.service`），启动 `pcscd`（`sudo systemctl start pcscd.service`）。
   - 运行 `sudo timeout 3 pcsc_scan -r` 确认识别到读卡器（WSL2 中普通用户可能被 polkit 拒绝 `access_pcsc`，必须加 `sudo`）。
3. **下载并运行切卡脚本**：
   - 下载 `https://raw.githubusercontent.com/billzai/multi-imsi-home-switcher/main/switch_home_imsi.py` 到 `/tmp/switch_home_imsi.py`。
   - 执行 `sudo python3 /tmp/switch_home_imsi.py --mcc 515 --mnc 66 --verbose`（如果我指定了其他运营商，替换为对应的 `--mcc` 和 `--mnc`）。
   - 确认输出中 `Initial IMSI` 已切回目标 PLMN（如 `51566...`）且显示 `SUCCESS: IMSI switched!`。
4. **安全恢复 VoHive2（重点避坑）**：
   - VoHive2 通过 `usbfs` 直连读卡器，与 `pcscd` 互斥；若 `vohive2.service` 配有 `Wants=pcscd.service`，启动 `vohive2` 时会顺带拉起 `pcscd` 导致 `Resource busy (os error 16)`。
   - 请严格按以下顺序执行：
     ```bash
     sudo systemctl stop pcscd.service
     sleep 1
     sudo systemctl start vohive2.service
     sleep 1
     sudo systemctl stop pcscd.service
     sleep 5
     ```
5. **验证恢复**：确认 `vohive2.service` 为 `active`、`pcscd.service` 为 `inactive`，并检查 VoHive2 日志中 `EF_IMSI` 已更新为归属地 IMSI、卡状态 `Ready`，最后完整汇报切换前后的 IMSI 与服务状态。
```

---

## ⚙️ 简明原理解析

许多 Multi-IMSI 漫游卡在海外驻网后，`EF_IMSI` 会停留在漫游副身份（如 `20404xxxxxxxxxx`），而 VoHive2 配置了 `vowifi_imsi: capture`，必须捕获到归属地 `51566` 身份后才允许建链。

实测表明，**仅发送 `ENVELOPE (Location Status: 515-66)` 卡片只会静默回复 `9000` 而不切号**。必须模拟手机基带完成完整的五步闭环：

1. **`TERMINAL PROFILE` (`80 10`)**：声明终端 STK 能力，处理卡片下发的 `SET UP MENU` / `SET UP EVENT LIST` / `POLL INTERVAL`。
2. **`ENVELOPE: No Service` (`80 C2`)**：上报脱离原漫游网络，使卡片进入待检查位置状态。
3. **`STATUS` 主动轮询 (`80 F2 00 0C 00`)**：关键唤醒步骤，卡片响应 `91 XX` 主动请求交互。
4. **`PROVIDE LOCAL INFORMATION` (`0x26`)**：卡片反问当前位置，脚本回传目标归属地 PLMN（如 `515-66` 编码为 `93 07 15 F5 66 00 01 00 01`）。
5. **`REFRESH` (`0x01`)**：卡片确认归属地位置后下发刷新，完成内部 `EF_IMSI` 切回。

---

## 🚀 手动快速使用

```bash
# 1. 准备环境并释放读卡器
sudo apt-get update && sudo apt-get install -y pcscd pcsc-tools python3-pyscard
sudo systemctl stop vohive2.service
sudo systemctl start pcscd.service
sudo timeout 3 pcsc_scan -r

# 2. 运行脚本（默认 515-66，可通过 --mcc / --mnc 自定义）
sudo python3 switch_home_imsi.py --verbose

# 3. 恢复 VoHive2（防止 Wants=pcscd.service 抢占接口）
sudo systemctl stop pcscd.service && sleep 1
sudo systemctl start vohive2.service && sleep 1
sudo systemctl stop pcscd.service
```

---

## 📄 仓库文件

- [`switch_home_imsi.py`](./switch_home_imsi.py) — 带安全白名单与 3GPP BCD 编码器的切回 HOME IMSI Python 脚本
- [`DITO_Multi_IMSI_切回HOME身份教程.md`](./DITO_Multi_IMSI_切回HOME身份教程.md) — 完整排查根因、原理流程图、避坑指南与实测 APDU 速查表
