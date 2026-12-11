# Contributing

Contributions are welcome, especially carrier compatibility reports, protocol test cases, and documentation improvements.

## Guidelines
1. **Never include real subscriber data**: Redact all IMSIs, ICCIDs, EIDs, phone numbers, and personal host paths from code, tests, and PR descriptions.
2. **Protect verified behavior**: Do not alter the core DITO (`515-66`) USAT/STK switch sequence without verifying hardware compatibility or preserving a fallback mode.
3. **Never add unverified write APDUs**: All new APDUs must pass the default-deny rules in `src/multi_imsi_switcher/safety.py` with dedicated unit tests.
4. **Do not mark untested carriers as verified** in `src/multi_imsi_switcher/carriers.py` or `COMPATIBILITY.md` without an actual hardware test record.

## Development Setup
```bash
git clone https://github.com/billzai/multi-imsi-home-switcher.git
cd multi-imsi-home-switcher
python3 -m pip install pytest
pytest -v
```

Please open pull requests against `main` from a feature branch and ensure GitHub Actions CI passes.
