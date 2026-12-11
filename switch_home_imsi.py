#!/usr/bin/env python3
"""Switch a Multi-IMSI roaming SIM/eSIM back to its HOME IMSI via PC/SC + standard USAT/STK APDUs.

Implements 3GPP TS 31.111 / ETSI TS 102 223:
1. Locate USIM AID via EF_DIR (2F00) and read initial EF_IMSI (6F07).
2. Send TERMINAL PROFILE (80 10) and handle initial proactive FETCH commands.
3. Send ENVELOPE Location Status = No Service (80 C2).
4. Poll STATUS (80 F2 00 0C 00) to wake up the Multi-IMSI applet.
5. Reply to PROVIDE LOCAL INFORMATION (0x26) with target HOME PLMN TLV and acknowledge REFRESH (0x01).
6. Re-read EF_IMSI to verify the switch.

Safety guards:
- Strict CLA/INS allowlist (read-only USIM + standard USAT/STK APDUs only).
- Explicitly blocks any APDU referencing ISD-R (A0000005591010...).
- Explicitly blocks Menu Selection of 0xF1 (LPAe Menu).
- Safely terminates any SELECT ITEM (0x24) with Result 0x10 without selecting sub-items.
"""

import argparse
import sys
import time

ALLOWED_CLA_INS = {
    (0x00, 0xA4),  # SELECT
    (0x00, 0xB0),  # READ BINARY
    (0x00, 0xB2),  # READ RECORD
    (0x00, 0xC0),  # GET RESPONSE
    (0x80, 0x10),  # TERMINAL PROFILE
    (0x80, 0x12),  # FETCH
    (0x80, 0x14),  # TERMINAL RESPONSE
    (0x80, 0xC2),  # ENVELOPE
    (0x80, 0xF2),  # STATUS
}
ISDR_PREFIX = [0xA0, 0x00, 0x00, 0x05, 0x59, 0x10, 0x10]

CMD_NAMES = {
    0x01: "REFRESH",
    0x02: "MORE TIME",
    0x03: "POLL INTERVAL",
    0x04: "POLLING OFF",
    0x05: "SET UP EVENT LIST",
    0x21: "DISPLAY TEXT",
    0x24: "SELECT ITEM",
    0x25: "SET UP MENU",
    0x26: "PROVIDE LOCAL INFORMATION",
    0x27: "TIMER MANAGEMENT",
    0x28: "SET UP IDLE MODE TEXT",
}


def fmt(data):
    return "".join(f"{b:02X}" for b in data)


def fmt_sp(data):
    return " ".join(f"{b:02X}" for b in data)


def encode_plmn_bcd(mcc: str, mnc: str) -> list[int]:
    """Encode 3-digit MCC and 2- or 3-digit MNC into 3GPP TS 24.008 3-byte BCD PLMN."""
    if not (mcc.isdigit() and len(mcc) == 3):
        raise ValueError(f"MCC must be 3 digits, got: {mcc!r}")
    if not (mnc.isdigit() and len(mnc) in (2, 3)):
        raise ValueError(f"MNC must be 2 or 3 digits, got: {mnc!r}")

    mcc1, mcc2, mcc3 = int(mcc[0]), int(mcc[1]), int(mcc[2])
    mnc1, mnc2 = int(mnc[0]), int(mnc[1])
    mnc3 = int(mnc[2]) if len(mnc) == 3 else 0x0F

    b1 = (mcc2 << 4) | mcc1
    b2 = (mnc3 << 4) | mcc3
    b3 = (mnc2 << 4) | mnc1
    return [b1, b2, b3]


def build_location_info_tlv(mcc: str, mnc: str) -> list[int]:
    """Build Comprehension-TLV 0x93 (Location Information) with LAC=0001 and CellID=0001."""
    plmn = encode_plmn_bcd(mcc, mnc)
    return [0x93, 0x07] + plmn + [0x00, 0x01, 0x00, 0x01]


def assert_safe_apdu(apdu):
    if len(apdu) < 4:
        raise ValueError(f"APDU too short: {fmt_sp(apdu)}")
    cla, ins = apdu[0], apdu[1]
    if (cla, ins) not in ALLOWED_CLA_INS:
        raise RuntimeError(f"Blocked disallowed APDU CLA/INS: {cla:02X} {ins:02X}")
    for i in range(len(apdu) - len(ISDR_PREFIX) + 1):
        if list(apdu[i : i + len(ISDR_PREFIX)]) == ISDR_PREFIX:
            raise RuntimeError("Blocked APDU referencing ISD-R AID!")
    if cla == 0x80 and ins == 0xC2 and len(apdu) > 6 and apdu[5] == 0xD3:
        if len(apdu) >= 14 and apdu[-2] in (0x90, 0x10) and apdu[-1] == 0xF1:
            raise RuntimeError("Blocked Menu Selection for 0xF1 (LPAe Menu)!")


def tx(conn, apdu, label="", verbose=False, retry_6c=True):
    assert_safe_apdu(apdu)
    if verbose:
        print(f"  TX [{label}]: {fmt_sp(apdu)}")
    data, sw1, sw2 = conn.transmit(list(apdu))
    if verbose:
        print(f"  RX [{label}]: data={fmt(data) if data else '<empty>'} SW={sw1:02X}{sw2:02X}")

    if sw1 == 0x6C and retry_6c:
        fixed = list(apdu)
        fixed[-1] = sw2
        return tx(conn, fixed, label=f"{label} (6C->{sw2:02X})", verbose=verbose, retry_6c=False)

    out = list(data)
    while sw1 == 0x61:
        get_resp = [0x00, 0xC0, 0x00, 0x00, sw2]
        assert_safe_apdu(get_resp)
        if verbose:
            print(f"  TX [{label} GET RESPONSE]: {fmt_sp(get_resp)}")
        chunk, sw1, sw2 = conn.transmit(get_resp)
        if verbose:
            print(f"  RX [{label} GET RESPONSE]: data={fmt(chunk) if chunk else '<empty>'} SW={sw1:02X}{sw2:02X}")
        out.extend(chunk)

    return out, sw1, sw2


def decode_imsi(raw):
    if len(raw) < 2:
        raise ValueError(f"Invalid EF_IMSI length: {len(raw)}")
    length = raw[0]
    b = raw[1 : 1 + length]
    if not b:
        raise ValueError("Empty EF_IMSI body")
    digits = [str((b[0] >> 4) & 0x0F)]
    for x in b[1:]:
        lo = x & 0x0F
        hi = (x >> 4) & 0x0F
        if lo != 0x0F:
            digits.append(str(lo))
        if hi != 0x0F:
            digits.append(str(hi))
    return "".join(digits)


def parse_ctlv(buf):
    i, items = 0, []
    while i < len(buf):
        t = buf[i]
        i += 1
        if t == 0x7F and i + 1 < len(buf):
            t = (t << 16) | (buf[i] << 8) | buf[i + 1]
            i += 2
        if i >= len(buf):
            break
        l = buf[i]
        i += 1
        if l == 0x81 and i < len(buf):
            l = buf[i]
            i += 1
        elif l == 0x82 and i + 1 < len(buf):
            l = (buf[i] << 8) | buf[i + 1]
            i += 2
        items.append((t & 0x7F, buf[i : i + l]))
        i += l
    return items


def handle_proactive(conn, sw1, sw2, loc_tlv, verbose=False, max_loops=15):
    loops = 0
    refresh_seen = False
    while sw1 == 0x91 and loops < max_loops:
        loops += 1
        data, fsw1, fsw2 = tx(conn, [0x80, 0x12, 0x00, 0x00, sw2], f"FETCH #{loops}", verbose=verbose)
        if (fsw1, fsw2) != (0x90, 0x00) and fsw1 != 0x91:
            break
        if len(data) < 3 or data[0] != 0xD0:
            break

        body = data[3:] if data[1] == 0x81 else data[2:]
        tlvs = dict(parse_ctlv(body))
        if 0x01 not in tlvs or len(tlvs[0x01]) < 3:
            break
        cmd_num, cmd_type, cmd_qual = tlvs[0x01][:3]
        cmd_name = CMD_NAMES.get(cmd_type, f"0x{cmd_type:02X}")
        print(f"  [FETCH] cmd=0x{cmd_type:02X} ({cmd_name}) qual=0x{cmd_qual:02X}")

        extra = []
        result_code = 0x00

        if cmd_type == 0x26:  # PROVIDE LOCAL INFORMATION
            if cmd_qual == 0x00:
                print(f"  -> Replying Location Info TLV: {fmt(loc_tlv)}")
                extra = loc_tlv
            elif cmd_qual == 0x01:
                extra = [0x94, 0x08, 0x3A, 0x51, 0x74, 0x00, 0x12, 0x34, 0x56, 0x78]
            elif cmd_qual == 0x03:
                extra = [0xA6, 0x07, 0x62, 0x21, 0x11, 0x21, 0x00, 0x00, 0x23]
            elif cmd_qual == 0x04:
                extra = [0xAD, 0x02, 0x65, 0x6E]
            elif cmd_qual == 0x06:
                extra = [0xBF, 0x01, 0x08]
            elif cmd_qual == 0x09:
                extra = [0xE5, 0x01, 0x00]
            else:
                result_code = 0x30
        elif cmd_type == 0x24:  # SELECT ITEM
            print("  -> SELECT ITEM received; terminating safely (Result=0x10)")
            result_code = 0x10
        elif cmd_type == 0x27 and 0x24 in tlvs and tlvs[0x24]:  # TIMER MANAGEMENT
            extra = [0xA4, 0x01, tlvs[0x24][0]]
        elif cmd_type == 0x03 and 0x04 in tlvs:  # POLL INTERVAL
            extra = [0x84, len(tlvs[0x04])] + tlvs[0x04]
        elif cmd_type == 0x01:  # REFRESH
            refresh_seen = True

        tr = [
            0x81, 0x03, cmd_num, cmd_type, cmd_qual,
            0x82, 0x02, 0x82, 0x81,
            0x83, 0x01, result_code,
        ] + extra
        _, sw1, sw2 = tx(
            conn,
            [0x80, 0x14, 0x00, 0x00, len(tr)] + tr,
            f"TERMINAL RESPONSE ({cmd_name})",
            verbose=verbose,
        )
    return refresh_seen


def find_usim_aid(conn, verbose=False):
    tx(conn, [0x00, 0xA4, 0x00, 0x04, 0x02, 0x3F, 0x00], "SELECT MF", verbose=verbose)
    tx(conn, [0x00, 0xA4, 0x00, 0x04, 0x02, 0x2F, 0x00], "SELECT EF_DIR", verbose=verbose)
    for rec in range(1, 11):
        d, sw1, sw2 = tx(conn, [0x00, 0xB2, rec, 0x04, 0x00], f"READ RECORD EF_DIR #{rec}", verbose=verbose)
        if (sw1, sw2) == (0x6A, 0x83):
            break
        if (sw1, sw2) != (0x90, 0x00):
            continue
        idx = bytes(d).find(b"\xA0\x00\x00\x00\x87\x10\x02")
        if idx != -1 and idx >= 1:
            aid_len = d[idx - 1]
            return d[idx : idx + aid_len]
    raise RuntimeError("USIM AID not found in EF_DIR")


def read_imsi(conn, usim_aid, verbose=False):
    tx(conn, [0x00, 0xA4, 0x04, 0x04, len(usim_aid)] + usim_aid, "SELECT USIM", verbose=verbose)
    tx(conn, [0x00, 0xA4, 0x00, 0x04, 0x02, 0x6F, 0x07], "SELECT EF_IMSI", verbose=verbose)
    raw, sw1, sw2 = tx(conn, [0x00, 0xB0, 0x00, 0x00, 0x09], "READ BINARY EF_IMSI", verbose=verbose)
    if (sw1, sw2) != (0x90, 0x00):
        raise RuntimeError(f"Failed to read EF_IMSI: SW={sw1:02X}{sw2:02X}")
    return decode_imsi(raw)


def main():
    parser = argparse.ArgumentParser(description="Switch Multi-IMSI SIM/eSIM back to HOME IMSI via USAT/STK.")
    parser.add_argument("--mcc", default="515", help="Target HOME MCC (3 digits, default: 515 for PH DITO)")
    parser.add_argument("--mnc", default="66", help="Target HOME MNC (2 or 3 digits, default: 66 for PH DITO)")
    parser.add_argument("--reader-index", type=int, default=0, help="PC/SC reader index (default: 0)")
    parser.add_argument("--polls", type=int, default=3, help="Number of STATUS polls (1-10, default: 3)")
    parser.add_argument("--verbose", action="store_true", help="Print raw TX/RX APDUs")
    args = parser.parse_args()

    if not (1 <= args.polls <= 10):
        parser.error("--polls must be between 1 and 10")

    loc_tlv = build_location_info_tlv(args.mcc, args.mnc)

    from smartcard.System import readers
    from smartcard.CardConnection import CardConnection

    rlist = readers()
    if not rlist:
        print("ERROR: No PC/SC smartcard readers found.")
        return 1
    if args.reader_index >= len(rlist):
        print(f"ERROR: Reader index {args.reader_index} out of range (found {len(rlist)} readers).")
        return 1

    print(f"Using reader [{args.reader_index}]: {rlist[args.reader_index]}")
    conn = rlist[args.reader_index].createConnection()
    conn.connect(CardConnection.T0_protocol | CardConnection.T1_protocol)

    try:
        usim_aid = find_usim_aid(conn, verbose=args.verbose)
        before_imsi = read_imsi(conn, usim_aid, verbose=args.verbose)
        print(f"Initial IMSI: {before_imsi} (PLMN={before_imsi[:5]})")

        print(f"1) Initializing STK session (TERMINAL PROFILE) for target {args.mcc}-{args.mnc}...")
        tp = [
            0x80, 0x10, 0x00, 0x00, 0x14,
            0xFF, 0xFF, 0xFF, 0xFF, 0x7F, 0xFF, 0x00, 0xFF, 0xFF, 0x00,
            0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00,
        ]
        _, sw1, sw2 = tx(conn, tp, "TERMINAL PROFILE", verbose=args.verbose)
        handle_proactive(conn, sw1, sw2, loc_tlv, verbose=args.verbose)

        print("2) Sending ENVELOPE (Location Status = No Service)...")
        env_nosvc = [0x80, 0xC2, 0x00, 0x00, 0x0C, 0xD6, 0x0A, 0x99, 0x01, 0x03, 0x82, 0x02, 0x82, 0x81, 0x9B, 0x01, 0x02]
        _, sw1, sw2 = tx(conn, env_nosvc, "ENVELOPE No Service", verbose=args.verbose)
        handle_proactive(conn, sw1, sw2, loc_tlv, verbose=args.verbose)

        print(f"3) Sending {args.polls}x STATUS polls (80 F2 00 0C 00)...")
        for i in range(1, args.polls + 1):
            time.sleep(1)
            _, sw1, sw2 = tx(conn, [0x80, 0xF2, 0x00, 0x0C, 0x00], f"STATUS #{i}", verbose=args.verbose)
            if sw1 == 0x91:
                handle_proactive(conn, sw1, sw2, loc_tlv, verbose=args.verbose)

        time.sleep(2)
        after_imsi = read_imsi(conn, usim_aid, verbose=args.verbose)
        print(f"Final IMSI  : {after_imsi} (PLMN={after_imsi[:5]})")
        if after_imsi != before_imsi:
            print("SUCCESS: IMSI switched!")
        else:
            print("NOTE: IMSI unchanged; try --verbose to inspect card responses.")
    finally:
        conn.disconnect()

    return 0


if __name__ == "__main__":
    sys.exit(main())
