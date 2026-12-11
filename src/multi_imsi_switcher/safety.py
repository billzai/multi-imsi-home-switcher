"""Default-deny APDU safety policy and privacy redaction helpers."""

from .tlv import MalformedTlvError, find_all, parse_bertlv, parse_ctlv

ISDR_AID_PREFIX = [0xA0, 0x00, 0x00, 0x05, 0x59, 0x10, 0x10]
USIM_AID_PREFIX = [0xA0, 0x00, 0x00, 0x00, 0x87, 0x10, 0x02]
ALLOWED_SELECT_FIDS = {
    (0x3F, 0x00),  # MF
    (0x2F, 0x00),  # EF_DIR
    (0x2F, 0xE2),  # EF_ICCID
    (0x6F, 0x07),  # EF_IMSI
    (0x6F, 0xAD),  # EF_AD
}
# Only Location Status Event Download (0xD6) is allowed; 0xD3 (Menu) and unused 0xD7 (Timer) are blocked.
ALLOWED_ENVELOPE_TAGS = {0xD6}
ALLOWED_LOCATION_STATUS_VALUES = {(0x00,), (0x01,), (0x02,)}


class SafetyViolationError(RuntimeError):
    """Raised when an APDU violates the default-deny safety policy."""


def fmt_hex(data: list[int]) -> str:
    return "".join(f"{b:02X}" for b in data)


def fmt_hex_spaced(data: list[int]) -> str:
    return " ".join(f"{b:02X}" for b in data)


def mask_imsi(imsi: str | None, visible_prefix_len: int = 5) -> str | None:
    """Mask subscriber digits while preserving PLMN prefix for diagnostics."""
    if imsi is None:
        return None
    if len(imsi) <= visible_prefix_len:
        return "*" * len(imsi)
    return imsi[:visible_prefix_len] + "*" * (len(imsi) - visible_prefix_len)


def mask_iccid(iccid: str | None, visible_prefix_len: int = 6) -> str | None:
    """Mask subscriber ICCID while preserving issuer/carrier prefix."""
    if iccid is None:
        return None
    if len(iccid) <= visible_prefix_len:
        return "*" * len(iccid)
    return iccid[:visible_prefix_len] + "*" * (len(iccid) - visible_prefix_len)


def redact_hex_for_log(label: str, data: list[int], reveal_sensitive: bool = False) -> str:
    """Redact sensitive card data (EF_IMSI / EF_ICCID raw bytes) unless explicitly enabled."""
    if not data:
        return "<empty>"
    upper = label.upper()
    if not reveal_sensitive and ("EF_IMSI" in upper or "EF_ICCID" in upper):
        return f"<REDACTED:{len(data)} bytes>"
    return fmt_hex(data)


def validate_apdu(apdu: list[int]) -> None:
    """Validate an APDU against the strict default-deny structural and semantic allowlist."""
    if not isinstance(apdu, list) or len(apdu) < 4:
        raise SafetyViolationError("Blocked malformed or too-short APDU.")

    for b in apdu:
        if not isinstance(b, int) or b < 0 or b > 0xFF:
            raise SafetyViolationError("Blocked APDU with out-of-range byte.")

    # Hard block ISD-R AID anywhere in the APDU
    for i in range(len(apdu) - len(ISDR_AID_PREFIX) + 1):
        if apdu[i : i + len(ISDR_AID_PREFIX)] == ISDR_AID_PREFIX:
            raise SafetyViolationError("Blocked APDU referencing ISD-R AID.")

    cla, ins, p1, p2 = apdu[0], apdu[1], apdu[2], apdu[3]

    if (cla, ins) == (0x00, 0xA4):  # SELECT
        if p1 == 0x00 and p2 == 0x04:
            if len(apdu) != 7 or apdu[4] != 0x02:
                raise SafetyViolationError("Blocked SELECT by FID with invalid length.")
            fid = (apdu[5], apdu[6])
            if fid not in ALLOWED_SELECT_FIDS:
                raise SafetyViolationError(f"Blocked SELECT for disallowed FID {apdu[5]:02X}{apdu[6]:02X}.")
            return
        if p1 == 0x04 and p2 == 0x04:
            if len(apdu) < 5:
                raise SafetyViolationError("Blocked SELECT by AID missing Lc.")
            lc = apdu[4]
            if len(apdu) != 5 + lc or not (7 <= lc <= 16):
                raise SafetyViolationError("Blocked SELECT by AID with invalid Lc.")
            aid = apdu[5:]
            if aid[: len(USIM_AID_PREFIX)] != USIM_AID_PREFIX:
                raise SafetyViolationError("Blocked SELECT for non-USIM AID.")
            return
        raise SafetyViolationError(f"Blocked SELECT with disallowed P1/P2={p1:02X}/{p2:02X}.")

    if (cla, ins) == (0x00, 0xB0):  # READ BINARY
        if len(apdu) != 5 or p1 != 0x00 or p2 != 0x00 or not (1 <= apdu[4] <= 32):
            raise SafetyViolationError("Blocked READ BINARY with disallowed parameters.")
        return

    if (cla, ins) == (0x00, 0xB2):  # READ RECORD
        if len(apdu) != 5 or not (1 <= p1 <= 20) or p2 != 0x04:
            raise SafetyViolationError("Blocked READ RECORD with disallowed parameters.")
        return

    if (cla, ins) == (0x00, 0xC0):  # GET RESPONSE
        if len(apdu) != 5 or p1 != 0x00 or p2 != 0x00:
            raise SafetyViolationError("Blocked GET RESPONSE with disallowed parameters.")
        return

    if (cla, ins) == (0x80, 0x10):  # TERMINAL PROFILE
        if len(apdu) < 6 or p1 != 0x00 or p2 != 0x00:
            raise SafetyViolationError("Blocked TERMINAL PROFILE with invalid header.")
        lc = apdu[4]
        if not (1 <= lc <= 32) or len(apdu) != 5 + lc:
            raise SafetyViolationError("Blocked TERMINAL PROFILE with invalid Lc.")
        return

    if (cla, ins) == (0x80, 0x12):  # FETCH
        if len(apdu) != 5 or p1 != 0x00 or p2 != 0x00 or apdu[4] < 1:
            raise SafetyViolationError("Blocked FETCH with disallowed parameters.")
        return

    if (cla, ins) == (0x80, 0x14):  # TERMINAL RESPONSE
        if len(apdu) < 5 or p1 != 0x00 or p2 != 0x00:
            raise SafetyViolationError("Blocked TERMINAL RESPONSE with invalid header.")
        lc = apdu[4]
        if lc < 12 or len(apdu) != 5 + lc:
            raise SafetyViolationError("Blocked TERMINAL RESPONSE with invalid Lc.")
        try:
            ctlvs = parse_ctlv(apdu[5:])
        except MalformedTlvError as exc:
            raise SafetyViolationError(f"Blocked malformed TERMINAL RESPONSE C-TLV: {exc}") from exc
        cmd_details = find_all(ctlvs, 0x01)
        dev_ids = find_all(ctlvs, 0x02)
        results = find_all(ctlvs, 0x03)
        if len(cmd_details) != 1 or len(cmd_details[0]) != 3:
            raise SafetyViolationError("Blocked TERMINAL RESPONSE missing valid Command Details (0x01).")
        if len(dev_ids) != 1 or dev_ids[0] != [0x82, 0x81]:
            raise SafetyViolationError("Blocked TERMINAL RESPONSE with disallowed Device Identities (0x02).")
        if len(results) != 1 or len(results[0]) < 1:
            raise SafetyViolationError("Blocked TERMINAL RESPONSE missing Result (0x03).")
        return

    if (cla, ins) == (0x80, 0xC2):  # ENVELOPE
        if len(apdu) < 7 or p1 != 0x00 or p2 != 0x00:
            raise SafetyViolationError("Blocked ENVELOPE with invalid header.")
        lc = apdu[4]
        if lc < 2 or len(apdu) != 5 + lc:
            raise SafetyViolationError("Blocked ENVELOPE with invalid Lc.")
        payload = apdu[5:]
        try:
            outer = parse_bertlv(payload, allow_padding=False)
        except MalformedTlvError as exc:
            raise SafetyViolationError(f"Blocked malformed ENVELOPE TLV: {exc}") from exc
        if len(outer) != 1:
            raise SafetyViolationError("Blocked ENVELOPE with multiple outer TLVs.")
        outer_tag, outer_val = outer[0]
        if outer_tag not in ALLOWED_ENVELOPE_TAGS:
            raise SafetyViolationError(
                f"Blocked ENVELOPE tag 0x{outer_tag:02X} (only 0xD6 Event Download allowed)."
            )
        try:
            inner = parse_ctlv(outer_val)
        except MalformedTlvError as exc:
            raise SafetyViolationError(f"Blocked malformed ENVELOPE D6 body: {exc}") from exc
        events = find_all(inner, 0x19)
        dev_ids = find_all(inner, 0x02)
        loc_statuses = find_all(inner, 0x1B)
        if len(events) != 1 or events[0] != [0x03]:
            raise SafetyViolationError("Blocked ENVELOPE Event Download for non-Location-Status event.")
        if len(dev_ids) != 1 or dev_ids[0] != [0x82, 0x81]:
            raise SafetyViolationError("Blocked ENVELOPE Event Download with disallowed Device Identities.")
        if len(loc_statuses) != 1 or tuple(loc_statuses[0]) not in ALLOWED_LOCATION_STATUS_VALUES:
            raise SafetyViolationError("Blocked ENVELOPE Event Download missing valid Location Status (0x1B).")
        return

    if (cla, ins) == (0x80, 0xF2):  # STATUS
        if len(apdu) != 5 or p1 != 0x00 or p2 != 0x0C or apdu[4] != 0x00:
            raise SafetyViolationError("Blocked STATUS with disallowed parameters.")
        return

    raise SafetyViolationError(f"Blocked disallowed APDU CLA/INS: {cla:02X} {ins:02X}")
