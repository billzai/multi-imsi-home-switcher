# Carrier Compatibility Matrix (`COMPATIBILITY.md`)

> ⚠️ **Important**: Listing a carrier as "Untested" means **no hardware test has been performed**—it does **not** imply the carrier uses Multi-IMSI or that this tool is required/supported for it.
>
> For unverified carriers, `switch_home_imsi.py` allows read-only `--inspect` and `--dry-run` by default, and requires `--allow-unverified` to attempt a switch.

| Carrier | Country / Region | HOME PLMN | Observed Roaming PLMN | Status | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **DITO** | Philippines (PH) | `515-66` | `204-04` (Vodafone NL) | **Verified (Hardware Tested)** | Switched `20404***` -> `51566***` via `No Service` + `STATUS` (`80 F2 00 0C 00`) -> `PROVIDE LOCAL INFORMATION` (`515-66`) -> `REFRESH` (`01 03`). |
| Smart | Philippines (PH) | `515-03` | — | Untested | Candidate only; requires `--allow-unverified` if testing. |
| Globe | Philippines (PH) | `515-02` | — | Untested | Candidate only; requires `--allow-unverified` if testing. |
| CTExcel | United Kingdom (GB) | TBD | — | Untested | Candidate only; Multi-IMSI behavior unconfirmed. |
| yesss! | Austria (AT) | TBD | — | Untested | Candidate only; Multi-IMSI behavior unconfirmed. |
| Other Multi-IMSI SIM/eSIM | Global | TBD | — | Community Verification Needed | Submit redacted `--inspect` + `--verbose` traces via PR. |

---

## Verified Test Environment Record (DITO PH)
- **Host OS**: WSL2 (Ubuntu 24.04)
- **Reader**: Generic EMV Smartcard Reader (`Alcor Link AK9563`) via `usbipd`
- **Card / Profile**: DITO Multi-IMSI eSIM (`ICCID` prefix `896366`)
- **Gateway**: VoHive2 `v2.1.0` (Linux amd64 musl)
- **Hardware Verification Details**:
  - Full roaming-to-home switch (`204-04 -> 515-66` via `REFRESH`) was verified live under `COMPAT_TERMINAL_PROFILE` (`--terminal-profile compat`).
  - `SCOPED_TERMINAL_PROFILE` (`--terminal-profile scoped`) was verified live on the DITO SIM (woke `POLL INTERVAL (0x03)` and `STATUS` -> `PROVIDE LOCAL INFORMATION (0x26, qual=0x00)` with 0 unsupported commands; card was already on `515-66` HOME so `REFRESH` was not needed/triggered).
  - `--manage-vohive2 --inspect --json` and idempotent `--manage-vohive2 --mcc 515 --mnc 66 --json` (`already_home`) were verified live, cleanly restoring `vohive2.service` (`active`) and DITO VoWiFi registration.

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
- **Result (`status` / `exit_code` / `refresh_seen`)**:
- **Redacted `--verbose` Log**:
```
