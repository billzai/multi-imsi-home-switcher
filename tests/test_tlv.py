"""TLV bounds, duplicate tag preservation, BCD PLMN, and EF_IMSI tests."""

import pytest

from mock_scard import encode_imsi
from multi_imsi_switcher.tlv import (
    MalformedTlvError,
    build_location_info_tlv,
    decode_imsi,
    encode_plmn_bcd,
    find_all,
    parse_bertlv,
    parse_ctlv,
)


def test_encode_plmn_bcd_2_and_3_digit_mnc():
    assert encode_plmn_bcd("515", "66") == [0x15, 0xF5, 0x66]
    assert encode_plmn_bcd("234", "10") == [0x32, 0xF4, 0x01]
    assert encode_plmn_bcd("310", "260") == [0x13, 0x00, 0x62]
    assert build_location_info_tlv("515", "66") == [0x93, 0x07, 0x15, 0xF5, 0x66, 0x00, 0x01, 0x00, 0x01]


def test_decode_imsi_roundtrip_and_invalid():
    raw = encode_imsi("515660000000001")
    assert decode_imsi(raw) == "515660000000001"
    with pytest.raises(MalformedTlvError):
        decode_imsi([0x08, 0x29])  # truncated
    with pytest.raises(MalformedTlvError):
        decode_imsi([0x01, 0xA9])  # invalid BCD nibble


def test_parse_ctlv_preserves_duplicates_and_rejects_truncation():
    # Two 0x8F menu item tags
    ctlvs = parse_ctlv([0x8F, 0x02, 0x01, 0x41, 0x8F, 0x02, 0x02, 0x42])
    assert find_all(ctlvs, 0x0F) == [[0x01, 0x41], [0x02, 0x42]]

    with pytest.raises(MalformedTlvError):
        parse_ctlv([0x81, 0x05, 0x01, 0x02])  # claims len 5, only 2 bytes
    with pytest.raises(MalformedTlvError):
        parse_bertlv([0xD0, 0x81, 0x10])  # non-canonical 0x81 length < 0x80
    with pytest.raises(MalformedTlvError):
        parse_bertlv([0xD0, 0x84, 0x01])  # unsupported length prefix
