# AI Agent Execution Specification (`AGENTS.md`)

This document defines mandatory rules for AI coding / terminal agents (Claude Code, Codex, OpenCode, Hermes, Antigravity, etc.) operating **Multi-IMSI Home Switcher** on a user's machine.

---

## 1. Pre-Flight & Authorization Rules
1. **Do NOT download and run mutable `main` scripts blindly as `root`**:
   - Prefer pinned GitHub Release archives/scripts verified with `sha256sum`, or inspect a reviewed local clone first.
2. **Inspect before mutating**:
   - Always run `--list-readers` and `--inspect --json` first.
   - If multiple PC/SC readers exist, stop and ask the user to choose `--reader-index` or `--reader-name`.
   - Check `card_match` and `carrier_verified` in the `--inspect` JSON. If `card_match == false`, do NOT proceed with switching unless the user explicitly approves.
3. **Require explicit user confirmation** before:
   - Stopping/restarting `vohive2.service` or `pcscd.service` (or passing `--manage-vohive2`);
   - Passing `--allow-unverified` for an unverified carrier, mismatched card, or unverified `scoped` Terminal Profile.
4. **Never modify user systemd unit files** (`vohive2.service`, `pcscd.service`, `pcscd.socket`) without explicit user approval.
5. **Platform check**: `--manage-vohive2` is Linux systemd only; do not invoke it on macOS/Windows.

---

## 2. Hard Card Safety Red Lines
1. **NEVER** send any APDU targeting ISD-R (`A0000005591010FFFFFFFF8900000100`). Never delete, disable, reset, or format any eSIM profile / eUICC.
2. **NEVER** send STK Menu Selection (`0xD3`) or select `LPAe Menu` (`0xF1`) or unknown STK menu items.
3. **NEVER** bypass `safety.py` allowlists or invent unverified write APDUs if switching fails.
4. **NEVER** run `wsl --shutdown` or modify Windows host files.
5. Add explicit timeouts to shell hardware checks (e.g., `sudo timeout 3 pcsc_scan -r`).
6. Know the timeout boundary: `--timeout` is cooperative **between APDUs** (`timeout_model: "cooperative_between_apdus"`), and cannot interrupt a hung underlying PC/SC `SCardTransmit` call.

---

## 3. Machine-Readable Execution, JSON Fields & Exit Codes
Always invoke with `--json` when automating:

```bash
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json
```

### Critical JSON Fields
- `exit_code == 0` **does NOT automatically mean a switch succeeded**:
  - In `--inspect` and `--dry-run`, `exit_code == 0` only means the read-only / preview step succeeded (`action_performed: false`, `final_imsi: null`, `final_state: "not_attempted"`).
  - Verify actual switch success using **all** of: `exit_code == 0`, `action_performed == true`, `final_state == "verified"`, `imsi_verified == true`, `final_plmn == target_plmn`.
- `final_imsi` is `null` and `final_state` is `"unknown"` whenever a protocol/reader/safety/timeout error interrupts the run before Phase 4 re-read completes. Never assume the card kept its initial IMSI when `final_state == "unknown"`.
- `plmn_match_confidence`:
  - `"confirmed_by_ef_ad"`: `EF_AD` (6FAD) MNC length matches target MNC length.
  - `"prefix_only_ambiguous"`: `EF_AD` unavailable; 2- vs 3-digit MNC ambiguity cannot be ruled out.
  - `"mnc_length_mismatch"`: `EF_AD` MNC length conflicts with target MNC (blocks `imsi_verified`).

### Exit Codes
- `0`: Completed (`success`, `already_home`, `inspect_*`, or `dry_run_ready`).
- `2`: Usage/gating error (bad args, multi-reader unselected, `card_mismatch`, or missing `--allow-unverified`).
- `10`: `unchanged` (IMSI remained on roaming PLMN).
- `11`: `wrong_target_plmn` (changed to non-target PLMN or `EF_AD` MNC length mismatch).
- `20`: `safety_blocked` (blocked by `safety.py`).
- `21`: `protocol_error` (malformed/truncated TLV, unexpected SW, or cooperative timeout).
- `22`: `reader_error` (no reader or PC/SC disconnect).
- `23`: `service_error` (concurrent `OperationLock` conflict or systemd state restoration verification failed).
- `130`: `interrupted` (`Ctrl+C` / signal).

---

## 4. Separating SIM Recovery from VoWiFi Registration
- `imsi_verified: true` only confirms `EF_IMSI` matches the target HOME PLMN.
- `vowifi_registered` is always `null` because this tool does not manage ePDG / SIP / IMS.
- Report **SIM HOME IMSI recovery** and **VoWiFi registration status** separately.

---

## 5. Privacy & Redaction
- Never pass `--show-raw-imsi` unless the user explicitly asks to inspect their unmasked IMSI/ICCID locally.
- Never paste full IMSI, ICCID, EID, phone numbers, or raw APDU dumps into public issues or external prompts.

---

## 6. Service Recovery Guarantee & Limits
- If `--manage-vohive2` is used, `VoHiveServiceCoordinator` records original states of `vohive2.service`, `pcscd.service`, and `pcscd.socket`, restores them in `finally` (including on `Ctrl+C`), and **re-queries all three units** afterward to verify exact restoration (`service_restored: true/false`).
- If `service_restored == false`, report `service_restore_error` verbatim and do not assume VoHive2 is healthy.
