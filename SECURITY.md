# Security Policy

## Scope & Safety Model
`multi-imsi-home-switcher` interacts with physical SIM/eSIM smartcards over PC/SC. Improper APDUs on eUICC cards can lock or permanently damage profiles, and unredacted card logs can leak subscriber identities (IMSI, ICCID, EID).

To mitigate these risks:
- All outbound APDUs pass through a default-deny structural validator (`src/multi_imsi_switcher/safety.py`).
- ISD-R AID (`A0000005591010...`) and STK Menu Selection (`0xD3`) are strictly blocked.
- IMSI outputs and `EF_IMSI` raw bytes are redacted by default.

## Supported Versions
| Version | Security Updates |
| :--- | :--- |
| `0.2.x` | Supported |
| `0.1.x` | End of life (upgrade to `0.2.x`) |

## Reporting a Vulnerability
If you discover an APDU safety bypass, privilege/service-handling flaw, or unintended identity exposure:
1. **Do not** open a public GitHub Issue with exploit details or unredacted SIM logs.
2. Report privately via GitHub Security Advisories ("Report a vulnerability" in the Security tab of this repository).
3. Include affected version, reproduction steps using Mock PC/SC or redacted traces, and expected vs. actual behavior.
