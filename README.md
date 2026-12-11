# Multi-IMSI Home Switcher

*A safety-focused diagnostic and HOME IMSI recovery tool for Multi-IMSI SIM/eSIM cards and PC/SC-based VoWiFi gateways.*

**Language**: English | [简体中文](./README.zh-CN.md) | [完整实操教程 (中文)](./DITO_Multi_IMSI_切回HOME身份教程.md)  
**Companion Gateway (VoHive2)**: [`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release) ([Releases](https://github.com/iniwex5/vohive-release/releases))

---

## Why This Tool Exists

Multi-IMSI SIM/eSIM cards (such as **DITO Philippines**, home PLMN `515-66`) automatically switch `EF_IMSI` to a roaming sponsor IMSI (e.g., Vodafone NL `204-04`) when used overseas. When inserted into a USB CCID smartcard reader for **VoHive2**, there is no cellular modem to drive USAT/STK polling, so the card stays stuck on the roaming IMSI and VoHive2 blocks at *"Observing VoWiFi HOME identity"* (`vowifi_imsi: capture`).

This tool uses **PC/SC** (`pyscard`) and standard **3GPP TS 31.111 / ETSI TS 102 223** USAT/STK APDUs (`TERMINAL PROFILE` -> `ENVELOPE No Service` -> `STATUS` polling -> `PROVIDE LOCAL INFORMATION` -> `REFRESH`) to instruct the card's own applet to switch `EF_IMSI` back to its HOME PLMN—**without directly writing `EF_IMSI` or performing any eSIM profile management operations**.

> ⚠️ **Important Note**: Recovering the SIM's HOME IMSI (`imsi_verified: true`) is distinct from VoWiFi registration (`vowifi_registered: null`). Even after `EF_IMSI` returns to `515-66`, VoWiFi registration still depends on VoHive2 configuration, network connectivity, ePDG reachability, and carrier entitlement.

---

## 🤖 AI Agent Quickstart

Read [`AGENTS.md`](./AGENTS.md) before automating. **Never** pipe an unverified mutable `main` script straight into `sudo python3`; prefer a pinned release archive/checksum or inspect a local clone first.

```text
Please follow AGENTS.md in https://github.com/billzai/multi-imsi-home-switcher (companion gateway: VoHive2 at https://github.com/iniwex5/vohive-release) to inspect and recover the HOME IMSI of the Multi-IMSI SIM/eSIM in my Linux/WSL2 USB CCID reader.

Mandatory safety rules:
1. NEVER target ISD-R (A0000005591010FFFFFFFF8900000100) or delete/disable/reset any eSIM profile.
2. NEVER trigger STK Menu Selection (0xD3) or LPAe Menu (0xF1).
3. Only run from a pinned release or reviewed local clone; do NOT run mutable main scripts directly as root without verification.
4. Always run `--list-readers` and `--inspect --json` before switching. If multiple readers exist, stop and ask which one to use.
5. Do NOT run `wsl --shutdown` or modify Windows host files or systemd unit files.

Steps:
1. Ensure `pcscd`, `pcsc-tools`, and `python3-pyscard` are installed.
2. If VoHive2 is running, stop `vohive2.service` and start `pcscd.service` (or pass `--manage-vohive2` so service state is recorded and restored automatically on exit/Ctrl+C).
3. Run `sudo timeout 3 pcsc_scan -r` to verify reader visibility, then run:
   `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --inspect --json`
4. If `status == "already_home"`, stop immediately and restore services. Otherwise run:
   `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json`
   (Only add `--allow-unverified` if I explicitly requested testing an unverified carrier.)
5. Verify JSON output shows `exit_code == 0`, `imsi_verified == true`, and `final_plmn == "51566"` (report masked `final_imsi`, never raw IMSI).
6. Restore VoHive2 cleanly (`stop pcscd` -> `start vohive2` -> wait 1s -> `stop pcscd` if `Wants=pcscd.service` re-triggered it), then report SIM HOME IMSI status and VoHive2 status separately.
```

---

## 📦 Companion Gateway: VoHive2 Deployment Notes

- **[`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release)**: Core Rust VoWiFi/IMS gateway (`https://localhost:7575`). Only download binaries from official GitHub Releases (official README warns that the old Telegram group was deleted and its handle squatted).
- **`multi-imsi-home-switcher`** (this repository): One-shot diagnostic & HOME IMSI recovery utility. Once `EF_IMSI` is restored and captured by VoHive2 (`is_home: true`), VoHive2 runs standalone.
- **Systemd `Resource busy` pitfall**: VoHive2 claims USB CCID readers directly via `usbfs`, which conflicts with `pcscd`. Avoid putting `Wants=pcscd.service` in `/etc/systemd/system/vohive2.service`.

---

## 🚀 Manual Usage

```bash
# 1. Install dependencies (Ubuntu / Debian)
sudo apt-get update && sudo apt-get install -y pcscd pcsc-tools python3-pyscard

# 2. List readers and inspect read-only (with VoHive2 stopped and pcscd running)
sudo python3 switch_home_imsi.py --list-readers
sudo python3 switch_home_imsi.py --inspect --json

# 3. Preview plan without STK state changes
sudo python3 switch_home_imsi.py --dry-run

# 4. Switch verified DITO (515-66) back to HOME IMSI
#    Add --manage-vohive2 to automatically stop/restore vohive2.service & pcscd.service
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json

# 5. If scoped Terminal Profile does not wake a card, fallback to legacy v0.1 profile:
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --terminal-profile compat --verbose
```

### Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Success (`success`, `already_home`, `inspect_*`, or `dry_run_ready`) |
| `2` | Usage error (invalid args, multiple readers unselected, or unverified carrier without `--allow-unverified`) |
| `10` | IMSI unchanged after switch attempt |
| `11` | IMSI changed to a non-target PLMN |
| `20` | APDU blocked by safety validator |
| `21` | Protocol error, malformed/truncated TLV, or timeout |
| `22` | PC/SC reader missing or disconnected |
| `23` | Service coordination/restoration error |
| `130` | Interrupted by signal (`Ctrl+C`) |

---

## 📚 Documentation & Repository Layout

- [`README.zh-CN.md`](./README.zh-CN.md) — 简体中文首页与 AI 提示词
- [`DITO_Multi_IMSI_切回HOME身份教程.md`](./DITO_Multi_IMSI_切回HOME身份教程.md) — 深度原理解析与 APDU 速查表
- [`AGENTS.md`](./AGENTS.md) — AI Agent 执行规范与退出码约束
- [`COMPATIBILITY.md`](./COMPATIBILITY.md) — 运营商实测兼容性矩阵
- [`SECURITY.md`](./SECURITY.md) — 安全边界与漏洞报告指南
- [`CONTRIBUTING.md`](./CONTRIBUTING.md) & [`CHANGELOG.md`](./CHANGELOG.md)
- `src/multi_imsi_switcher/` — 模块化核心包（`safety.py`, `tlv.py`, `protocol.py`, `carriers.py`, `service_coordinator.py`, `cli.py`）
- `tests/` — 29 项 Mock PC/SC 自动化测试（`pytest -v`）
