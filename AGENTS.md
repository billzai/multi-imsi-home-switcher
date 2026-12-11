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
- `exit_code == 0` **does NOT automatically mean a verified switch succeeded** — handle every status explicitly:
  - `--inspect` (`action_performed: false`, `final_imsi: null`, `final_state: "not_attempted"`):
    - `inspect_already_home` (`imsi_verified: true`): `EF_IMSI` + `EF_AD` confirm HOME PLMN. **STOP and do NOT execute switching.**
    - `inspect_prefix_matched` (`imsi_verified: false`, `plmn_match_confidence: "prefix_only_ambiguous"`): IMSI matches target prefix, but `EF_AD` is unavailable so 2/3-digit MNC length is unverified. Do NOT switch blindly; verify `ef_ad_mnc_length` or ask the user before proceeding.
    - `inspect_mnc_mismatch` (`imsi_verified: false`): `EF_AD` MNC length conflicts with target `--mnc`. Check `--mnc` before retrying.
    - `inspect_roaming` (`imsi_verified: false`): card is on another PLMN; eligible for switch if `card_match == true`.
  - `--dry-run`: `status == "dry_run_ready"` (`action_performed: false`, `final_imsi: null`, `final_state: "not_attempted"`), OR `already_home` / `prefix_matched` if already on target PLMN. Never treat `--dry-run` as recovery.
  - `already_home` (`exit_code: 0`, `action_performed: false`, `final_state: "already_home"`, `imsi_verified: true`): idempotent skip; no STK APDU sent. **Do NOT re-run switch.**
  - `success` (`exit_code: 0`, `action_performed: true`, `final_state: "verified"`, `imsi_verified: true`, `final_plmn == target_plmn`): full switch verified via both `EF_IMSI` and `EF_AD`.
  - `prefix_matched` (`exit_code: 0`, `final_state: "prefix_matched"`, `imsi_verified: false`): IMSI prefix matches target PLMN (either after switch when `action_performed: true`, or idempotent skip when `action_performed: false`), **but `EF_AD` was unavailable** (`prefix_only_ambiguous`). Do NOT report this as `verified` without noting the missing `EF_AD` caveat.
  - Any failure or interrupt (`exit_code != 0`, including `10` `unchanged`, `11` `wrong_target_plmn`, `20` `safety_blocked`, `21` `protocol_error`, `22` `reader_error`, `23` `service_error`, `130` `interrupted`): report failure/unknown state truthfully; preserve `action_performed` and `service_restore_error` if present.
- `final_imsi` is `null` and `final_state` is `"unknown"` whenever a protocol/reader/safety/timeout/interrupt error occurs before Phase 4 re-read completes (`action_performed` retains whether Phase 3 STK APDUs had started). Never assume the card kept its initial IMSI when `final_state == "unknown"`.
- `plmn_match_confidence`:
  - `"confirmed_by_ef_ad"`: `EF_AD` (6FAD) MNC length matches target MNC length (`imsi_verified: true` when PLMN matches).
  - `"prefix_only_ambiguous"`: `EF_AD` unavailable; 2- vs 3-digit MNC ambiguity cannot be ruled out (`imsi_verified` stays `false`, status reports `inspect_prefix_matched` or `prefix_matched`).
  - `"mnc_length_mismatch"`: `EF_AD` MNC length conflicts with target MNC (blocks `imsi_verified` and returns exit `11` after switch).

### Exit Codes
- `0`: Completed (`success`, `already_home`, `prefix_matched`, `inspect_*`, or `dry_run_ready` — always inspect `status`, `action_performed`, `final_state`, and `imsi_verified`).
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

## 6. Service Recovery Guarantee, Locking & Limits
- If `--manage-vohive2` is used (only after explicit user confirmation on Linux systemd), pre-flight `prepare_for_pcsc()` requires an unambiguous `active` (`rc=0`) or `inactive` (`rc=3`) baseline for `vohive2.service`, `pcscd.service`, and `pcscd.socket`. Unreliable pre-flight states (`failed`, `activating`, `deactivating`, `unknown`, timeouts, or query failures) abort before mutating any service.
- Once a trusted snapshot exists, `finally` defers secondary `SIGINT`/`SIGTERM` signals until service restoration and lock release complete, performs bounded recovery (`restore()` waits once on transitional states and attempts `start`/`stop` even if a unit entered `failed`), and re-queries all three units afterward (`service_restored: true/false`, or `null` if no snapshot was taken).
- Neither `restore()` exceptions nor restore failures overwrite an earlier non-zero protocol/reader error (`service_restore_error` and a warning are preserved alongside the original `status`/`exit_code`).
- On Linux/WSL2, `OperationLock` (`fcntl.flock` with `O_NOFOLLOW` + regular-file/UID verification) protects `--inspect`, `--dry-run`, `switch`, and `--manage-vohive2` within the same privilege domain (`root` `/run/lock/...` vs per-user runtime lock).
