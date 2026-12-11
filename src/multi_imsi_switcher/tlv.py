"""Strict BER-TLV, Comprehension-TLV, PLMN BCD, EF_IMSI, EF_ICCID, and EF_AD parsers."""


class MalformedTlvError(ValueError):
    """Raised when BER-TLV, Comprehension-TLV, or SIM binary data is truncated or invalid."""


def _read_length(buf: list[int], idx: int) -> tuple[int, int]:
    if idx >= len(buf):
        raise MalformedTlvError("Truncated TLV length byte.")
    first = buf[idx]
    idx += 1
    if first < 0x80:
        return first, idx
    if first == 0x81:
        if idx >= len(buf):
            raise MalformedTlvError("Truncated 0x81 extended TLV length.")
        length = buf[idx]
        if length < 0x80:
            raise MalformedTlvError(f"Non-canonical 0x81 length: {length}.")
        return length, idx + 1
    if first == 0x82:
        if idx + 1 >= len(buf):
            raise MalformedTlvError("Truncated 0x82 extended TLV length.")
        length = (buf[idx] << 8) | buf[idx + 1]
        if length < 0x100:
            raise MalformedTlvError(f"Non-canonical 0x82 length: {length}.")
        return length, idx + 2
    raise MalformedTlvError(f"Unsupported or invalid TLV length prefix: 0x{first:02X}.")


def parse_bertlv(buf: list[int], allow_padding: bool = True) -> list[tuple[int, list[int]]]:
    """Parse BER-TLV stream with strict bounds checking, preserving duplicate tags."""
    items: list[tuple[int, list[int]]] = []
    i = 0
    n = len(buf)
    while i < n:
        tag = buf[i]
        if tag in (0x00, 0xFF):
            if not allow_padding:
                raise MalformedTlvError(f"Unexpected padding byte 0x{tag:02X} in BER-TLV.")
            i += 1
            continue
        i += 1
        if (tag & 0x1F) == 0x1F:
            if i >= n:
                raise MalformedTlvError("Truncated multi-byte BER-TLV tag.")
            nxt = buf[i]
            tag = (tag << 8) | nxt
            i += 1
            if nxt & 0x80:
                raise MalformedTlvError("Unsupported 3+ byte BER-TLV tag.")
        length, i = _read_length(buf, i)
        if i + length > n:
            raise MalformedTlvError(
                f"Truncated BER-TLV value for tag 0x{tag:X}: need {length}, have {n - i}."
            )
        items.append((tag, buf[i : i + length]))
        i += length
    return items


def parse_ctlv(buf: list[int]) -> list[tuple[int, list[int]]]:
    """Parse ETSI TS 102 223 Comprehension-TLV list with strict bounds checking."""
    items: list[tuple[int, list[int]]] = []
    i = 0
    n = len(buf)
    while i < n:
        tag = buf[i]
        i += 1
        if tag == 0x7F:
            if i + 1 >= n:
                raise MalformedTlvError("Truncated 3-byte Comprehension-TLV tag.")
            tag = (tag << 16) | (buf[i] << 8) | buf[i + 1]
            i += 2
        length, i = _read_length(buf, i)
        if i + length > n:
            raise MalformedTlvError(
                f"Truncated Comprehension-TLV value for tag 0x{tag:X}: need {length}, have {n - i}."
            )
        items.append((tag, buf[i : i + length]))
        i += length
    return items


def find_first(tlvs: list[tuple[int, list[int]]], base_tag: int) -> list[int] | None:
    """Return value of first Comprehension-TLV matching base_tag (ignoring bit 7)."""
    for tag, val in tlvs:
        if tag <= 0xFF and (tag & 0x7F) == base_tag:
            return val
    return None


def find_all(tlvs: list[tuple[int, list[int]]], base_tag: int) -> list[list[int]]:
    """Return values of all Comprehension-TLVs matching base_tag (preserving duplicates)."""
    return [val for tag, val in tlvs if tag <= 0xFF and (tag & 0x7F) == base_tag]


def encode_plmn_bcd(mcc: str, mnc: str) -> list[int]:
    """Encode 3-digit MCC and 2- or 3-digit MNC into 3GPP TS 24.008 3-byte BCD PLMN."""
    if not (mcc.isdigit() and len(mcc) == 3):
        raise ValueError(f"MCC must be 3 digits, got: {mcc!r}")
    if not (mnc.isdigit() and len(mnc) in (2, 3)):
        raise ValueError(f"MNC must be 2 or 3 digits, got: {mnc!r}")

    mcc1, mcc2, mcc3 = int(mcc[0]), int(mcc[1]), int(mcc[2])
    mnc1, mnc2 = int(mnc[0]), int(mnc[1])
    mnc3 = int(mnc[2]) if len(mnc) == 3 else 0x0F

    return [
        (mcc2 << 4) | mcc1,
        (mnc3 << 4) | mcc3,
        (mnc2 << 4) | mnc1,
    ]


def build_location_info_tlv(mcc: str, mnc: str) -> list[int]:
    """Build Comprehension-TLV 0x93 (Location Information) with LAC=0001 and CellID=0001."""
    return [0x93, 0x07] + encode_plmn_bcd(mcc, mnc) + [0x00, 0x01, 0x00, 0x01]


def decode_imsi(raw: list[int]) -> str:
    """Decode EF_IMSI binary content per 3GPP TS 31.102."""
    if len(raw) < 2:
        raise MalformedTlvError(f"Invalid EF_IMSI length: {len(raw)}")
    length = raw[0]
    if length < 1 or 1 + length > len(raw):
        raise MalformedTlvError(f"EF_IMSI length byte {length} exceeds buffer size {len(raw)}.")
    b = raw[1 : 1 + length]
    first_digit = (b[0] >> 4) & 0x0F
    if first_digit > 9:
        raise MalformedTlvError(f"Invalid first IMSI digit nibble: 0x{first_digit:X}")
    digits = [str(first_digit)]
    for idx, x in enumerate(b[1:], start=1):
        lo = x & 0x0F
        hi = (x >> 4) & 0x0F
        if lo != 0x0F:
            if lo > 9:
                raise MalformedTlvError(f"Invalid IMSI BCD low nibble at byte {idx}: 0x{lo:X}")
            digits.append(str(lo))
        if hi != 0x0F:
            if hi > 9:
                raise MalformedTlvError(f"Invalid IMSI BCD high nibble at byte {idx}: 0x{hi:X}")
            digits.append(str(hi))
    imsi = "".join(digits)
    if len(imsi) < 6 or len(imsi) > 15:
        raise MalformedTlvError(f"Decoded IMSI length out of 3GPP bounds (6..15): {len(imsi)}")
    return imsi


def decode_iccid(raw: list[int]) -> str:
    """Decode EF_ICCID (2FE2) swapped-nibble BCD content per 3GPP TS 31.102."""
    if len(raw) < 9 or len(raw) > 10:
        raise MalformedTlvError(f"Invalid EF_ICCID length: {len(raw)}")
    digits: list[str] = []
    seen_filler = False
    for idx, x in enumerate(raw):
        lo = x & 0x0F
        hi = (x >> 4) & 0x0F
        for nib in (lo, hi):
            if nib == 0x0F:
                seen_filler = True
                continue
            if seen_filler:
                raise MalformedTlvError(f"Non-trailing digit after 0xF filler in EF_ICCID at byte {idx}.")
            if nib > 9:
                raise MalformedTlvError(f"Invalid ICCID BCD nibble at byte {idx}: 0x{nib:X}")
            digits.append(str(nib))
    iccid = "".join(digits)
    if len(iccid) < 18 or len(iccid) > 20:
        raise MalformedTlvError(f"Decoded ICCID length out of bounds (18..20): {len(iccid)}")
    return iccid


def decode_ef_ad_mnc_length(raw: list[int]) -> int | None:
    """Decode MNC length (2 or 3 digits) from EF_AD (6FAD) byte 4 per 3GPP TS 31.102 §4.2.18."""
    if len(raw) < 4:
        return None
    mnc_len = raw[3] & 0x0F
    if mnc_len in (2, 3):
        return mnc_len
    return None
