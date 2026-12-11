# Changelog

All notable changes to this project will be documented in this file.

## [0.2.0] - 2026-12-11

### Released
- Confirmed **MIT License** by repository owner (`LICENSE`) and promoted `0.2.0rc2` to `0.2.0` after real-environment DITO eSIM acceptance (`--manage-vohive2 --inspect` -> `inspect_already_home`, `EF_ICCID` + `EF_AD` + `confirmed_by_ef_ad`, idempotent `already_home`, 3-unit systemd restoration, and confirmed live VoHive2 VoWiFi re-registration; end-to-end `compat` roaming->home switch verified on earlier prototype and deferred on `0.2.0` until next natural roaming occurrence).
- Includes all v0.2.0 safety, protocol, systemd service coordination, signal-safe cleanup, AI Agent (`AGENTS.md`), and CI packaging hardening (`41` automated Mock PC/SC & hybrid trace replay unit tests).

## [0.2.0rc2] - 2026-12-11 (Round 4 Release Finalization on `feat/v0.2.0-hardening`)

- Unified PEP 440 pre-release version string to `0.2.0rc2` across `pyproject.toml`, `__init__.py`, CLI `--version`, and `CHANGELOG.md`.
- Distinguished systemd pre-flight snapshot checks from bounded recovery: `prepare_for_pcsc()` still aborts cleanly on `failed`/transitional/unreliable states, whereas `restore()` (once a trusted snapshot exists) waits once on transitional states and attempts a bounded `start`/`stop` even from `failed`/`unknown` states before running strict 3-unit verification.
- Hardened `finally` cleanup in `cli.py` against secondary `SIGINT`/`SIGTERM` and exceptions inside `coordinator.restore()` or `op_lock.release()`, guaranteeing signal handler restoration, lock release, non-overwrite of original errors, and clean JSON output.
- Synchronized `README.md`, `README.zh-CN.md`, `AGENTS.md`, and `COMPATIBILITY.md` for `inspect_prefix_matched`, `--manage-vohive2` authorization/usage, and strict separation of historical `compat` hardware verification vs. `0.2.0rc2` CI/mock validation.

## [0.2.0-rc2-r3] - 2026-12-11 (Audit Round 3 Hardening on `feat/v0.2.0-hardening`)

### Semantics, Reliability & Validation
- Separated `EF_AD`-verified HOME (`imsi_verified=true`, `final_state="verified"` / `already_home` / `inspect_already_home`) from prefix-only fallback when `EF_AD` is unavailable (`imsi_verified=false`, `final_state="prefix_matched"`, `status="prefix_matched"` / `inspect_prefix_matched`, `plmn_match_confidence="prefix_only_ambiguous"`).
- Hardened `VoHiveServiceCoordinator._query_active`: refused `failed`, `activating`, `deactivating`, `reloading`, `unknown`, and non-`3` error codes from being treated as `inactive`; aborted `prepare_for_pcsc()` before mutating units if snapshot cannot be established; returned `(None, None)` from `restore()` when no snapshot exists; ensured restore failures append warnings rather than overwriting an earlier non-zero protocol/reader error.
- Preserved `KeyboardInterrupt` execution metadata (`action_performed`, `initial_imsi`, `iccid`, `reader`, `warnings`, `refresh_seen`) inside `execute_workflow` and `cli_main` with `final_imsi=null` and `final_state="unknown"`.
- Expanded `OperationLock` (`O_NOFOLLOW`, `fstat` regular-file + UID check) to cover `--inspect`, `--dry-run`, `switch`, and `--manage-vohive2` within the same privilege domain on Linux/WSL2.
- Clarified limited USAT/STK emulator scope (`SCOPED_TERMINAL_PROFILE` / `COMPAT_TERMINAL_PROFILE`, narrowed `SUPPORTED_REFRESH_QUALS = {0x00..0x03}`, documented bounded `POLL INTERVAL`), labeled `tests/test_hardware_trace_regression.py` accurately as a hybrid simulated regression test (redacted hardware frames + synthetic card files), and added CLI finite-float (`NaN`/`Inf`) and mutually exclusive flag checks (`39` unit tests).

## [0.2.0-rc] - 2026-12-11 (Audit Round 2 Hardening on `feat/v0.2.0-hardening`)

### Security & Standards Compliance
- Corrected `SCOPED_TERMINAL_PROFILE` byte/bit definitions directly against **ETSI TS 102 223 §5.2 / 3GPP TS 31.111 §5.2** (`01 01 E8 40 11 00...`) and documented that only `compat` has end-to-end roaming->home hardware verification (`compat` restored as default; `scoped` requires `--allow-unverified`).
- Tightened `safety.py`: removed unused `0xD7` ENVELOPE permission, enforced semantic C-TLV validation on `TERMINAL RESPONSE` (`0x01`, `0x02`, `0x03`) and `ENVELOPE 0xD6` (`0x19=[0x03]`, `0x02=[0x82,0x81]`, `0x1B in {0,1,2}`), bounded `READ BINARY` `Le` (`1..32`), and added `EF_ICCID` (`2FE2`) + `EF_AD` (`6FAD`) read-only allowlist entries with default ICCID/IMSI redaction.
- Implemented honest proactive command semantics: `TIMER MANAGEMENT (0x27)`, `SELECT ITEM (0x24)`, `REFRESH (0x04 UICC Reset)`, and all `PROVIDE LOCAL INFORMATION` qualifiers other than `0x00` return `0x30` (Command beyond ME's capabilities) instead of fabricating IMEI/time/language/RAT or faking success; `POLLING OFF (0x04)` stops subsequent `STATUS` polls; `SET UP MENU (0x25)` is only acknowledged in `compat` mode with an explicit warning.

### Card Verification, Reliability & Cross-Platform Support
- Added physical card identity verification (`EF_ICCID` prefix + `EF_IMSI` PLMN matching against `CarrierSpec.iccid_prefixes` / `known_roaming_plmns`) blocking mismatched cards (`card_mismatch`) unless `--allow-unverified` is passed.
- Added `EF_AD` (`6FAD`) MNC length reading (`2` or `3` digits) to detect 2/3-digit MNC ambiguity (`plmn_match_confidence`: `confirmed_by_ef_ad` / `prefix_only_ambiguous` / `mnc_length_mismatch`).
- Fixed `final_imsi` / `final_state` semantics: `final_imsi` is now `None` (`null` in JSON) and `final_state` is `"unknown"` or `"not_attempted"` whenever Phase 4 re-read is not executed or fails.
- Hardened `VoHiveServiceCoordinator` and `OperationLock`: added `subprocess.run(..., timeout=...)` and error classification, symlink-safe `O_NOFOLLOW` advisory locking across all state-changing `switch` runs, post-restore verification of all three systemd units (`vohive2.service`, `pcscd.service`, `pcscd.socket`), and Linux-only gating for `--manage-vohive2` with clean cross-platform imports.
- Updated `README.md`, `README.zh-CN.md`, `AGENTS.md`, `COMPATIBILITY.md`, and `DITO_Multi_IMSI_切回HOME身份教程.md` to accurately describe cooperative inter-APDU timeouts, inspect/dry-run exit codes, and unverified status.

### Testing & CI
- Upgraded `tests/mock_scard.py` to check ETSI TS 102 223 §5.2 bits independently and simulate `EF_ICCID` / `EF_AD`.
- Expanded Mock PC/SC unit tests to 32 cases including wrong-card rejection, MNC length mismatch/ambiguity, `TIMER MANAGEMENT` / `POLLING OFF` / `REFRESH 0x04` handling, service restore mismatch/timeout, lock conflicts, non-Linux platform gating, and redacted DITO hardware-trace replay regression (`tests/test_hardware_trace_regression.py`).
- Updated `.github/workflows/ci.yml` to install the package (`pip install --no-deps .`) and verify the `multi-imsi-home-switcher` console entrypoint.

## [0.1.0] - 2026-12-11
- Initial hardware-verified prototype for switching DITO Multi-IMSI (`204-04` -> `515-66`) via PC/SC + USAT/STK.
