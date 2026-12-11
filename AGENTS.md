# AI Agent Execution Specification (`AGENTS.md`)

This document defines mandatory rules for AI coding / terminal agents (Claude Code, Codex, OpenCode, Hermes, Antigravity, etc.) operating **Multi-IMSI Home Switcher** on a user's machine.

---

## 1. Pre-Flight & Authorization Rules
1. **Do NOT download and run mutable `main` scripts blindly as `root`**:
   - Prefer pinned GitHub Release archives/scripts verified with `sha256sum`, or inspect the local repository checkout before executing.
2. **Inspect before mutating**:
   - Always start with `--list-readers` and `--inspect --json` (read-only) before running a switch.
   - If multiple PC/SC readers are present, ask or explicitly pass `--reader-index` or `--reader-name`.
3. **Require explicit confirmation** before:
   - Stopping/restarting `vohive2.service` or `pcscd.service`;
   - Passing `--allow-unverified` for any carrier not marked `verified` in `COMPATIBILITY.md`.
4. **Never modify user systemd unit files** (`vohive2.service`, `pcscd.service`, `pcscd.socket`) without explicit user approval.

---

## 2. Hard Card Safety Red Lines
1. **NEVER** send any APDU targeting ISD-R (`A0000005591010FFFFFFFF8900000100`). Never delete, disable, reset, or format any eSIM profile / eUICC.
2. **NEVER** send STK Menu Selection (`0xD3`) or select `LPAe Menu` (`0xF1`) or unknown STK menu items.
3. **NEVER** bypass `safety.py` allowlists or invent unverified write APDUs (`UPDATE BINARY`, `MANAGE CHANNEL`, etc.) if switching fails.
4. **NEVER** run `wsl --shutdown` or modify Windows host files.
5. Add timeouts to hardware detection commands (e.g., `sudo timeout 3 pcsc_scan -r`).

---

## 3. Machine-Readable Execution & Exit Codes
Always invoke with `--json` when automating:

```bash
sudo python3 switch_home_imsi.py --mcc 515 --mnc 66 --json
```

Interpret the JSON `exit_code` and `status` strictly:
- `0` (`success` or `already_home`): `final_plmn == target_plmn` and `imsi_verified == true`.
- `2` (`usage_error`): Invalid arguments, multiple readers without explicit selection, or unverified carrier without `--allow-unverified`.
- `10` (`unchanged`): Card remained on roaming IMSI. **Report failure; do not pretend it succeeded.**
- `11` (`wrong_target_plmn`): IMSI changed to a non-target PLMN. **Report failure immediately.**
- `20` (`safety_blocked`): APDU blocked by `safety.py`.
- `21` (`protocol_error`): Malformed/truncated TLV, unexpected SW, or timeout.
- `22` (`reader_error`): No reader or reader disconnected.
- `23` (`service_error`): Service coordination failed.
- `130` (`interrupted`): Interrupted by user/signal.

---

## 4. Separating SIM Recovery from VoWiFi Registration
- `imsi_verified: true` **only** means `EF_IMSI` matches the target HOME PLMN.
- `vowifi_registered` is `null` because this tool does not manage ePDG / SIP / IMS.
- Agents must report **SIM HOME IMSI recovery** and **VoWiFi registration status** separately.

---

## 5. Privacy & Redaction
- Never pass `--show-raw-imsi` unless the user explicitly asks to see their unmasked IMSI locally.
- Never paste full IMSI, ICCID, EID, phone numbers, or raw APDU dumps into public issues or external prompts.

---

## 6. Service Recovery Guarantee
- If `--manage-vohive2` is used, the tool records original states of `vohive2.service`, `pcscd.service`, and `pcscd.socket` and restores them in `finally` (including on `Ctrl+C` or errors).
- If restoring manually after stopping VoHive2:
  ```bash
  sudo systemctl stop pcscd.service
  sleep 1
  sudo systemctl start vohive2.service
  sleep 1
  # Stop pcscd once more if vohive2.service has Wants=pcscd.service
  sudo systemctl stop pcscd.service
  ```
- Verify `systemctl is-active vohive2.service` is `active` and check VoHive2 logs for `EF_IMSI` and `Ready` status.
