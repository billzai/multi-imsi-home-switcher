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

## Hardware Verification History vs. Current Release Candidate (`0.2.0rc2`)

- **Historical Hardware Baseline (earlier prototype & Round 1 commit `75b6ef1` on `feat/v0.2.0-hardening`)**:
  - **Host OS**: WSL2 (Ubuntu 24.04)
  - **Reader**: Generic EMV Smartcard Reader (`Alcor Link AK9563`) via `usbipd`
  - **Card / Profile**: DITO Multi-IMSI eSIM (`ICCID` prefix `896366`, 2-digit MNC)
  - **Gateway**: VoHive2 `v2.1.0` (Linux amd64 musl)
  - **Verified Behavior on Historical Commits (NOT re-run on `0.2.0rc2` yet)**:
    - Earlier prototype switched DITO `204-04 -> 515-66` via `compat` profile + `No Service` + `STATUS` -> `PROVIDE LOCAL INFORMATION` -> `REFRESH (01 03)` and restored VoHive2.
    - Round 1 commit `75b6ef1` verified `--manage-vohive2 --inspect --json` and `already_home` idempotency on an already-HOME card (`VoWiFi #1` online in `2043ms`).
- **Pending Manual Hardware Verification on Current `0.2.0rc2` (`feat/v0.2.0-hardening`)**:
  - Mock PC/SC + hybrid simulated tests (`tests/`) and GitHub Actions CI pass against **simulated connections only**, NOT physical SIM cards.
  1. Re-run `sudo python3 switch_home_imsi.py --manage-vohive2 --inspect --json` on physical DITO card to verify `EF_ICCID` (`2FE2`), `EF_AD` (`6FAD`), `inspect_already_home` / `confirmed_by_ef_ad`, and 3-unit systemd restore checks on `0.2.0rc2`.
  2. When a card naturally enters roaming (`204-04`), verify end-to-end `compat` regression on `0.2.0rc2` and optionally test `--terminal-profile scoped --allow-unverified` separately.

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
