# Changelog

All notable changes to this project will be documented in this file.

## [0.2.0] - 2026-12-11

### Security & Safety
- Added default-deny structural APDU validator (`src/multi_imsi_switcher/safety.py`) restricting `SELECT` to `3F00`, `2F00`, `6F07`, and USIM AID (`A0000000871002...`), and restricting `ENVELOPE` to `0xD6` (Location Status) and `0xD7` (Timer Expiration) — blocking `0xD3` menu selection and any ISD-R AID references.
- Unknown or unimplemented STK commands now receive Result `0x30` (Command beyond ME's capabilities) instead of falsely returning `0x00` (Success).
- Added default privacy redaction for IMSI values (`20404**********`) and `EF_IMSI` APDU bytes (`<REDACTED:N bytes>`), with explicit opt-in `--show-raw-imsi`.
- Added `SCOPED_TERMINAL_PROFILE` as the default Terminal Profile (with `--terminal-profile compat` preserved for legacy fallback).

### Reliability & Protocol
- Fixed success verification: now explicitly checks `final_imsi.startswith(target_plmn)` and returns distinct exit codes (`0`, `2`, `10`, `11`, `20`, `21`, `22`, `23`, `130`).
- Added idempotency check: exits safely with `already_home` (`0`) without sending STK commands when already on the target HOME PLMN.
- Hardened BER-TLV and Comprehension-TLV parsers (`tlv.py`) with bounds checking, canonical length checks, and duplicate tag preservation.
- Bounded `61XX` (`GET RESPONSE`) retries, restricted `6CXX` retries to Case-2 `Le` read commands, enforced `SELECT` status checks, and added execution `--timeout`.
- Added safe multi-reader detection (refuses silent index `0` when multiple readers exist), `--list-readers`, `--reader-name`, `--inspect`, `--dry-run`, `--json`, `--version`, and `--allow-unverified` gate for untested carriers.
- Added optional `--manage-vohive2` service coordinator (`service_coordinator.py`) with advisory locking and signal-safe state restoration.

### Engineering & Documentation
- Refactored into `src/multi_imsi_switcher/` with `pyproject.toml`, keeping `switch_home_imsi.py` as a compatibility entrypoint.
- Added 29 Mock PC/SC unit tests (`tests/`) and GitHub Actions CI (`.github/workflows/ci.yml`).
- Verified `--manage-vohive2 --inspect --json`, idempotent `already_home` exit, `SCOPED_TERMINAL_PROFILE` STK handshake (`POLL INTERVAL` + `STATUS` -> `PROVIDE LOCAL INFORMATION`), and clean VoHive2 VoWiFi recovery on live DITO hardware.
- Added MIT `LICENSE`, bilingual `README.md` / `README.zh-CN.md`, `AGENTS.md`, `COMPATIBILITY.md`, `SECURITY.md`, `CONTRIBUTING.md`, and `CHANGELOG.md`.

## [0.1.0] - 2026-12-11
- Initial verified prototype for switching DITO Multi-IMSI (`204-04` -> `515-66`) via PC/SC + USAT/STK.
