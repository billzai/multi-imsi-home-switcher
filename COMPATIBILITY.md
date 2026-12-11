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

## Verified Hardware Record (DITO PH)
- **Host OS**: WSL2 (Ubuntu 24.04)
- **Reader**: Generic EMV Smartcard Reader (`Alcor Link AK9563`) via `usbipd`
- **Card / Profile**: DITO Multi-IMSI eSIM (`ICCID` prefix `896366`, 2-digit MNC)
- **Gateway**: VoHive2 `v2.1.0` (Linux amd64 musl)
- **Pending Manual Hardware Verification (`v0.2.0`)**:
  1. End-to-end roaming->home (`204-04 -> 515-66`) switch using the corrected **ETSI TS 102 223 §5.2** `SCOPED_TERMINAL_PROFILE` (`01 01 E8 40 11 00...`).
  2. Live test of `EF_ICCID` (`2FE2`) + `EF_AD` (`6FAD`) reading during `--inspect` / `--switch` on physical DITO card.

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
