# Carrier & Profile Compatibility Matrix (`COMPATIBILITY.md`)

> ⚠️ **Important**:
> - Listing a carrier as "Untested" means **no hardware test has been performed**—it does **not** imply the carrier uses Multi-IMSI or that this tool supports it.
> - `compat` (`--terminal-profile compat`) is currently the **only** Terminal Profile mode with end-to-end roaming->home (`204-04 -> 515-66`) hardware switch verification.
> - `scoped` (`--terminal-profile scoped`) strictly follows **ETSI TS 102 223 §5.2** and passed Mock PC/SC tests, but has **not yet been verified end-to-end on a roaming->home hardware switch**.
> - Physical cards that do not match a verified carrier's `iccid_prefixes` and `plmn`/`known_roaming_plmns` are blocked from switching unless `--allow-unverified` is explicitly passed.

| Carrier | Country / Region | HOME PLMN | Known Roaming PLMN | ICCID Prefix | Hardware Switch Status | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **DITO** | Philippines (PH) | `515-66` | `204-04` | `896366` | **Verified (`compat` profile)** | End-to-end `204-04 -> 515-66` via `No Service` + `STATUS` -> `PROVIDE LOCAL INFORMATION` -> `REFRESH (01 03)` verified under `compat`. `--inspect`, `already_home` idempotency, and `--manage-vohive2` also hardware-verified. `scoped` profile pending live roaming->home retest. |
| Smart | Philippines (PH) | `515-03` | — | — | Untested | Candidate only; `--inspect`/`--dry-run` allowed, switch requires `--allow-unverified`. |
| Globe | Philippines (PH) | `515-02` | — | — | Untested | Candidate only; `--inspect`/`--dry-run` allowed, switch requires `--allow-unverified`. |
| CTExcel | United Kingdom (GB) | TBD | — | — | Untested | Candidate only; Multi-IMSI behavior unconfirmed. |
| yesss! | Austria (AT) | TBD | — | — | Untested | Candidate only; Multi-IMSI behavior unconfirmed. |
| Other SIM/eSIM | Global | TBD | — | — | Community Verification Needed | Submit redacted `--inspect` + `--verbose` traces via PR. |

---

## Hardware Verification History vs. `v0.2.0`

- **Hardware Verification Baseline (`0.2.0rc2` / commit `4366c8b` on `2026-12-11` + earlier `compat` switch baseline)**:
  - **Host OS**: WSL2 (Ubuntu 24.04, Linux systemd)
  - **Reader**: Generic EMV Smartcard Reader (`Alcor Link AK9563 00 00`, USB `2ce3:9563`) via `usbipd`
  - **Card / Profile**: DITO Multi-IMSI eSIM (`ICCID` prefix `896366`, 2-digit MNC)
  - **Gateway**: VoHive2 `v2.1.0` (`v2.1.0+gdf7d9ad0`, Linux amd64 musl)
  - **Verified on `0.2.0rc2` (`4366c8b`) Physical DITO Card**:
    - `--manage-vohive2 --inspect --json`: verified `EF_ICCID` (`2FE2`), `EF_IMSI` (`6F07`), `EF_AD` (`6FAD` = `2`), `card_match: true`, `plmn_match_confidence: "confirmed_by_ef_ad"`, `status: "inspect_already_home"`, `service_restored: true`, and live VoHive2 VoWiFi re-registration (`REGISTER 200` in `1867ms`).
    - `--manage-vohive2 --mcc 515 --mnc 66 --json`: verified idempotent `already_home` skip (`action_performed: false`, no STK APDUs sent), `service_restored: true`, and live VoHive2 VoWiFi re-registration (`REGISTER 200` in `1716ms`).
  - **Historical `compat` End-to-End Roaming->Home Baseline**:
    - Earlier prototype verified end-to-end DITO `204-04 -> 515-66` switch via `compat` profile + `No Service` + `STATUS` -> `PROVIDE LOCAL INFORMATION` -> `REFRESH (01 03)`.
- **Deferred / Unverified on Hardware (`v0.2.0`)**:
  - Mock PC/SC + hybrid simulated tests (`tests/`) and GitHub Actions CI run against **simulated connections only**, NOT physical SIM cards.
  1. End-to-end `compat` roaming (`204-04`) -> HOME (`515-66`) regression on `v0.2.0` is deferred until a natural roaming occurrence (card remained HOME; roaming was intentionally not induced).
  2. `scoped` Terminal Profile (`--terminal-profile scoped --allow-unverified`) and all non-DITO carriers remain unverified on hardware.

---

## Community Report Template
When submitting a new compatibility report, **redact all full IMSIs, ICCIDs, EIDs, and phone numbers**:

```markdown
- **Carrier & Country**:
- **HOME PLMN (`--mcc` / `--mnc`)**:
- **Observed Roaming PLMN**:
- **OS / Reader Model**:
- **VoHive2 Version**:
- **Command Run**:
- **Result (`status` / `final_state` / `exit_code` / `plmn_match_confidence` / `refresh_seen`)**:
- **Redacted `--verbose` Log**:
```
