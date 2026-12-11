# Multi-IMSI Home Switcher

*A safety-focused diagnostic and HOME IMSI recovery tool for Multi-IMSI SIM/eSIM cards and PC/SC-based VoWiFi gateways.*

**Language**: English | [简体中文](./README.zh-CN.md) | [Full Guide (中文)](./DITO_Multi_IMSI_切回HOME身份教程.md)  
**Companion Gateway (VoHive2)**: [`iniwex5/vohive-release`](https://github.com/iniwex5/vohive-release) ([Releases](https://github.com/iniwex5/vohive-release/releases))

---

## Scope, Guarantees & Limitations

- **Supported Platforms & Locking**: Designed for **Linux / WSL2** (`pcscd` + `python3-pyscard`). `--manage-vohive2` is strictly **Linux systemd only**. Non-Linux platforms can run `--help` / `--version` cleanly and reject `--manage-vohive2`. On Linux/WSL2, `OperationLock` (`fcntl.flock`) protects `--inspect`, `--dry-run`, `switch`, and `--manage-vohive2` within the same privilege domain (root `/run/lock/...` vs per-user `$XDG_RUNTIME_DIR`/per-UID lock; root vs non-root do not share one lock file).
- **What It Does (Limited USAT/STK Terminal Emulator)**: Sends read-only USIM file selects/reads (`3F00`, `2F00`, `2FE2` `EF_ICCID`, `6F07` `EF_IMSI`, `6FAD` `EF_AD`, USIM AID) and a bounded subset of **3GPP TS 31.111 / ETSI TS 102 223** USAT/STK APDUs (`TERMINAL PROFILE`, `ENVELOPE 0xD6 Location Status`, `STATUS`, `FETCH`, `TERMINAL RESPONSE`). It is **not** a full standard handset terminal: `POLL INTERVAL (0x03)` is acknowledged/recorded without dynamic timer rescheduling, `REFRESH` only acknowledges `0x00`–`0x03` via USIM re-select/`EF_IMSI` re-read (only `0x03` is hardware-verified; `0x04`–`0x06` are rejected with `0x30`), `PROVIDE LOCAL INFORMATION` rejects IMEI/non-`0x00` qualifiers with `0x30`, and unimplemented commands reject with `0x30`. It **does not** directly write `EF_IMSI` or perform any eSIM profile management.
- **Safety Boundaries (and What We Do Not Overclaim)**:
  - Outbound APDUs pass through a default-deny structural/semantic validator (`src/multi_imsi_switcher/safety.py`) that blocks ISD-R (`A0000005591010...`), `0xD3` menu selection, `0xD7` timer expiration, and non-allowlisted FIDs/CLA-INS.
  - Because smartcards execute proprietary applets internally, no software tool can promise "zero hardware risk across all cards"; read `--inspect` first, and unverified carriers or card mismatches are blocked from switching unless `--allow-unverified` is explicitly passed.
- **Cooperative Timeout Model**: `--timeout` is a **cooperative inter-APDU deadline** (`timeout_model: "cooperative_between_apdus"`). It stops further APDU steps after the deadline, but **cannot preempt a blocking PC/SC `SCardTransmit` C-library call** in progress.
- **Terminal Profile Verification Status**:
  - `compat` (default): **End-to-end hardware-verified** on DITO Philippines (`204-04 -> 515-66`).
  - `scoped`: Strictly follows **ETSI TS 102 223 §5.2** (Byte 1 `0x01`, Byte 2 `0x01`, Byte 3 `0xE8`, Byte 4 `0x40`, Byte 5 `0x11`, Bytes 6–20 `0x00`), verified in Mock PC/SC tests only and **not yet end-to-end verified on roaming->home hardware** (requires `--allow-unverified`).
- **SIM Recovery vs. VoWiFi Registration**: `imsi_verified: true` only confirms `EF_IMSI` matches the target HOME PLMN (and `EF_AD` MNC length when readable). `vowifi_registered` is always `null` because VoWiFi registration depends separately on VoHive2, network, ePDG, and carrier entitlement.

---

## 🤖 AI Agent Quickstart

Read [`AGENTS.md`](./AGENTS.md) before automating. Prefer a pinned Release archive with `sha256sum` verification or a reviewed local clone; do not blindly pipe mutable `main` scripts into `sudo python3`.

```text
Please follow AGENTS.md in https://github.com/billzai/multi-imsi-home-switcher (companion gateway: VoHive2 at https://github.com/iniwex5/vohive-release) to inspect and recover the HOME IMSI of the Multi-IMSI SIM/eSIM in my Linux/WSL2 USB CCID reader.

Mandatory rules:
1. NEVER target ISD-R (A0000005591010FFFFFFFF8900000100) or delete/disable/reset any eSIM profile.
2. NEVER trigger STK Menu Selection (0xD3) or LPAe Menu (0xF1).
3. Run from a pinned release or reviewed local clone; NEVER blindly run mutable main scripts as root.
4. Always run `--list-readers` and `--inspect --json` first. Stop and ask if multiple readers exist or `card_match` is false.
5. Do NOT run `wsl --shutdown` or modify Windows host files or systemd unit files.

Steps:
1. Ensure `pcscd`, `pcsc-tools`, and `python3-pyscard` are installed.
2. Run `sudo timeout 3 pcsc_scan -r` (if VoHive2 is active, obtain explicit user authorization first and pass `--manage-vohive2`, which coordinates `vohive2.service` / `pcscd.service` / `pcscd.socket` without modifying unit files).
3. Run read-only inspection first:
   `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --inspect --json`
   Note: `exit_code=0` on `--inspect` or `--dry-run` only means read-only execution succeeded (`action_performed: false`, `final_imsi: null`); it does NOT mean HOME recovery occurred.
4. Check `status`:
   - If `status == "inspect_already_home"`, `already_home`, or `prefix_matched` (`action_performed: false`): **stop without switching** (`already_home`/`inspect_already_home` are `EF_AD`-confirmed HOME).
   - If `status == "inspect_prefix_matched"`: IMSI prefix matches target PLMN, **but `EF_AD` is unavailable** (`imsi_verified: false`, `plmn_match_confidence: "prefix_only_ambiguous"`). **Do NOT switch blindly**; verify `ef_ad_mnc_length` or ask the user before proceeding.
   - Only proceed when `status == "inspect_roaming"` (after user confirmation if `card_match == false` or testing an unverified carrier/`scoped` profile with `--allow-unverified`):
   `sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json`
5. Verify JSON output has `exit_code == 0`, `action_performed == true`, `final_state == "verified"`, `imsi_verified == true`, and `final_plmn == "51566"` (or report `prefix_matched` / failure / `unknown` accurately). Keep `final_imsi` masked.
6. If `--manage-vohive2` stopped/restarted services, verify `service_restored == true` (all 3 units restored to original state) and report SIM recovery status and VoHive2/VoWiFi status separately.
```

---

## 🚀 Manual Usage

```bash
# 1. Install dependencies (Ubuntu / Debian)
sudo apt-get update && sudo apt-get install -y pcscd pcsc-tools python3-pyscard

# 2. List readers and inspect read-only
sudo python3 switch_home_imsi.py --list-readers
sudo python3 switch_home_imsi.py --inspect --json

# 3. Preview plan without STK state changes
sudo python3 switch_home_imsi.py --dry-run --json

# 4. Switch verified DITO (515-66) back to HOME IMSI (default compat profile)
#    Add --manage-vohive2 on Linux systemd to coordinate and verify full service restoration
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json

# 5. Test ETSI TS 102 223 scoped profile (experimental; requires explicit flag)
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --terminal-profile scoped --allow-unverified --json
```

### Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Execution completed (`success` / `already_home` / read-only `inspect` or `dry-run`; check `action_performed` & `final_state`) |
| `2` | Usage / validation error (bad args, multiple readers unselected, `card_mismatch`, or unverified carrier/profile without `--allow-unverified`) |
| `10` | IMSI unchanged after switch attempt (`final_state: "unchanged"`) |
| `11` | IMSI changed to non-target PLMN or `EF_AD` MNC length mismatch |
| `20` | APDU blocked by `safety.py` (`final_imsi: null`, `final_state: "unknown"`) |
| `21` | Protocol error, malformed/truncated TLV, or cooperative timeout (`final_imsi: null`, `final_state: "unknown"`) |
| `22` | PC/SC reader missing or disconnected (`final_imsi: null`, `final_state: "unknown"`) |
| `23` | Operation lock conflict or service coordination/restoration failure |
| `130` | Interrupted by signal (`Ctrl+C`) |

---

## 📚 Documentation & Tests

- [`README.zh-CN.md`](./README.zh-CN.md) — 简体中文主页
- [`DITO_Multi_IMSI_切回HOME身份教程.md`](./DITO_Multi_IMSI_切回HOME身份教程.md) — 深度原理解析与 APDU 速查表
- [`AGENTS.md`](./AGENTS.md) — AI Agent 执行规范与 JSON/退出码说明
- [`COMPATIBILITY.md`](./COMPATIBILITY.md) — 运营商及 Terminal Profile 实测兼容性矩阵
- [`SECURITY.md`](./SECURITY.md) / [`CONTRIBUTING.md`](./CONTRIBUTING.md) / [`CHANGELOG.md`](./CHANGELOG.md)
- [`LICENSE`](./LICENSE) — MIT License (awaiting final owner review before `v0.2.0` release merge)
- `tests/` — 41 Mock PC/SC & hybrid simulated hardware-frame replay tests (`pytest -v`; CI passes against mocks, not physical SIMs)
