"""Core USAT/STK protocol engine with strict error handling, timeouts, and verification."""

from dataclasses import dataclass, field
import time
from typing import Callable

from .carriers import CarrierSpec, match_card_identity
from .exit_codes import ExitCode
from .safety import (
    SafetyViolationError,
    fmt_hex,
    fmt_hex_spaced,
    mask_iccid,
    mask_imsi,
    redact_hex_for_log,
    validate_apdu,
)
from .tlv import (
    MalformedTlvError,
    build_location_info_tlv,
    decode_ef_ad_mnc_length,
    decode_iccid,
    decode_imsi,
    find_first,
    parse_bertlv,
    parse_ctlv,
)

# Scoped Terminal Profile (20 bytes, strictly per ETSI TS 102 223 §5.2 / 3GPP TS 31.111 §5.2):
# NOTE: This tool is a LIMITED USAT/STK terminal emulator, NOT a full standard handset terminal.
# - ETSI Byte 4 0x40 shares one bit for Location Info and IMEI; we only answer qual=0x00 (Location Info)
#   and reject qual=0x01 (IMEI) honestly with Result=0x30.
# - POLL INTERVAL (0x03) and REFRESH (0x00..0x03) only implement a bounded subset (see handle_proactive).
# - Not yet end-to-end verified on roaming->home hardware switch; requires --allow-unverified.
SCOPED_TERMINAL_PROFILE = [
    0x01,  # Byte 1 (Download): b1=Profile download (0x01)
    0x01,  # Byte 2 (Other): b1=Command result (0x01)
    0xE8,  # Byte 3 (Proactive UICC): b4=MORE TIME (0x08) | b6=POLL INTERVAL (0x20) | b7=POLLING OFF (0x40) | b8=REFRESH (0x80)
    0x40,  # Byte 4 (Proactive UICC): b7=PROVIDE LOCAL INFORMATION (MCC, MNC, LAC, Cell ID & IMEI) (0x40)
    0x11,  # Byte 5 (Event driven info): b1=SET UP EVENT LIST (0x01) | b5=Event: Location status (0x10)
    0x00, 0x00, 0x00, 0x00, 0x00,  # Bytes 6-10: unused
    0x00, 0x00, 0x00, 0x00, 0x00,  # Bytes 11-15: unused
    0x00, 0x00, 0x00, 0x00, 0x00,  # Bytes 16-20: unused
]

# Legacy compatibility Terminal Profile verified end-to-end on DITO eSIM (204-04 -> 515-66).
# Kept strictly for backward compatibility with cards expecting broader legacy profile bits;
# this tool still acts only as a limited USAT/STK emulator and rejects unimplemented proactive commands (0x30).
COMPAT_TERMINAL_PROFILE = [
    0xFF, 0xFF, 0xFF, 0xFF, 0x7F, 0xFF, 0x00, 0xFF, 0xFF, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00,
]

TERMINAL_PROFILES = {
    "compat": COMPAT_TERMINAL_PROFILE,
    "scoped": SCOPED_TERMINAL_PROFILE,
}

PROFILE_VERIFICATION = {
    "compat": True,
    "scoped": False,
}

CMD_NAMES = {
    0x01: "REFRESH",
    0x02: "MORE TIME",
    0x03: "POLL INTERVAL",
    0x04: "POLLING OFF",
    0x05: "SET UP EVENT LIST",
    0x10: "SET UP CALL",
    0x11: "SEND SS",
    0x12: "SEND USSD",
    0x13: "SEND SHORT MESSAGE",
    0x21: "DISPLAY TEXT",
    0x24: "SELECT ITEM",
    0x25: "SET UP MENU",
    0x26: "PROVIDE LOCAL INFORMATION",
    0x27: "TIMER MANAGEMENT",
    0x40: "OPEN CHANNEL",
}

CASE2_LE_CLA_INS = {
    (0x00, 0xB0),  # READ BINARY
    (0x00, 0xB2),  # READ RECORD
    (0x00, 0xC0),  # GET RESPONSE
    (0x80, 0x12),  # FETCH
    (0x80, 0xF2),  # STATUS
}

# REFRESH qualifiers acknowledged by re-selecting USIM and re-reading EF_IMSI/EF_AD.
# Only 0x03 (UICC Reset / USIM IMSI change flow observed on DITO) has hardware verification;
# 0x04 (UICC Reset), 0x05 (NAA Application Reset), and 0x06 (NAA Session Reset) are rejected (0x30).
SUPPORTED_REFRESH_QUALS = {0x00, 0x01, 0x02, 0x03}


class ProtocolError(RuntimeError):
    """Raised on USIM/STK protocol or status word failure."""


class ProtocolTimeoutError(ProtocolError):
    """Raised when cooperative inter-APDU deadline is exceeded."""


class ReaderCommunicationError(RuntimeError):
    """Raised when the PC/SC reader disconnects or fails during transmission."""


@dataclass
class SwitchResult:
    version: str
    reader: str
    target_plmn: str
    carrier_name: str
    carrier_verified: bool
    mode: str
    status: str
    exit_code: ExitCode
    terminal_profile_mode: str = "compat"
    terminal_profile_verified: bool = True
    iccid: str | None = None
    card_match: bool | None = None
    card_match_reason: str | None = None
    ef_ad_mnc_length: int | None = None
    plmn_match_confidence: str | None = None
    action_performed: bool = False
    final_state: str = "unknown"
    initial_imsi: str | None = None
    final_imsi: str | None = None
    imsi_verified: bool = False
    service_restored: bool | None = None
    service_restore_error: str | None = None
    vowifi_registered: bool | None = None
    refresh_seen: bool = False
    polling_disabled: bool = False
    poll_interval_raw: list[int] | None = None
    unsupported_commands: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self, show_raw_imsi: bool = False) -> dict:
        plmn_len = len(self.target_plmn)
        init_val = self.initial_imsi if show_raw_imsi else mask_imsi(self.initial_imsi, plmn_len)
        final_val = self.final_imsi if show_raw_imsi else mask_imsi(self.final_imsi, plmn_len)
        iccid_val = self.iccid if show_raw_imsi else mask_iccid(self.iccid)
        return {
            "version": self.version,
            "reader": self.reader,
            "iccid": iccid_val,
            "initial_imsi": init_val,
            "initial_plmn": self.initial_imsi[:plmn_len] if self.initial_imsi else None,
            "target_plmn": self.target_plmn,
            "final_imsi": final_val,
            "final_plmn": self.final_imsi[:plmn_len] if self.final_imsi else None,
            "final_state": self.final_state,
            "action_performed": self.action_performed,
            "ef_ad_mnc_length": self.ef_ad_mnc_length,
            "plmn_match_confidence": self.plmn_match_confidence,
            "carrier_name": self.carrier_name,
            "carrier_verified": self.carrier_verified,
            "card_match": self.card_match,
            "card_match_reason": self.card_match_reason,
            "terminal_profile_mode": self.terminal_profile_mode,
            "terminal_profile_verified": self.terminal_profile_verified,
            "mode": self.mode,
            "imsi_verified": self.imsi_verified,
            "refresh_seen": self.refresh_seen,
            "polling_disabled": self.polling_disabled,
            "unsupported_commands": self.unsupported_commands,
            "service_restored": self.service_restored,
            "service_restore_error": self.service_restore_error,
            "vowifi_registered": self.vowifi_registered,
            "timeout_model": "cooperative_between_apdus",
            "status": self.status,
            "exit_code": int(self.exit_code),
            "warnings": self.warnings,
            "error": self.error,
        }


def _check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise ProtocolTimeoutError("Operation exceeded cooperative inter-APDU execution timeout.")


def transmit_apdu(
    conn,
    apdu: list[int],
    label: str = "",
    verbose: bool = False,
    reveal_sensitive: bool = False,
    deadline: float | None = None,
    max_get_response: int = 8,
    retry_6c: bool = True,
    log_fn: Callable[[str], None] | None = None,
) -> tuple[list[int], int, int]:
    """Validate and transmit APDU with bounded 61XX/6CXX handling and cooperative deadline."""
    _check_deadline(deadline)
    validate_apdu(apdu)

    if verbose and log_fn:
        log_fn(f"  TX [{label}]: {fmt_hex_spaced(apdu)}")
    try:
        data, sw1, sw2 = conn.transmit(list(apdu))
    except Exception as exc:
        raise ReaderCommunicationError(f"PC/SC transmit failed during {label}: {exc}") from exc

    if verbose and log_fn:
        log_fn(
            f"  RX [{label}]: data={redact_hex_for_log(label, list(data), reveal_sensitive)} SW={sw1:02X}{sw2:02X}"
        )

    if sw1 == 0x6C:
        if not retry_6c:
            raise ProtocolError(f"Repeated 6C{sw2:02X} on {label}.")
        cla_ins = (apdu[0], apdu[1])
        if cla_ins not in CASE2_LE_CLA_INS or len(apdu) != 5:
            raise ProtocolError(f"Received unexpected 6C{sw2:02X} on non-Case-2 APDU ({label}).")
        fixed = list(apdu)
        fixed[4] = sw2
        return transmit_apdu(
            conn,
            fixed,
            label=f"{label} (6C->{sw2:02X})",
            verbose=verbose,
            reveal_sensitive=reveal_sensitive,
            deadline=deadline,
            max_get_response=max_get_response,
            retry_6c=False,
            log_fn=log_fn,
        )

    full_data = list(data)
    loops = 0
    while sw1 == 0x61:
        loops += 1
        if loops > max_get_response:
            raise ProtocolError(f"Exceeded max GET RESPONSE iterations ({max_get_response}) on {label}.")
        _check_deadline(deadline)
        get_resp = [0x00, 0xC0, 0x00, 0x00, sw2]
        validate_apdu(get_resp)
        if verbose and log_fn:
            log_fn(f"  TX [{label} GET RESPONSE]: {fmt_hex_spaced(get_resp)}")
        try:
            chunk, sw1, sw2 = conn.transmit(get_resp)
        except Exception as exc:
            raise ReaderCommunicationError(f"PC/SC GET RESPONSE failed during {label}: {exc}") from exc
        if verbose and log_fn:
            log_fn(
                f"  RX [{label} GET RESPONSE]: data={redact_hex_for_log(label, list(chunk), reveal_sensitive)} SW={sw1:02X}{sw2:02X}"
            )
        full_data.extend(chunk)

    return full_data, sw1, sw2


def _require_sw_ok(sw1: int, sw2: int, label: str, allow_91: bool = True) -> None:
    if (sw1, sw2) == (0x90, 0x00):
        return
    if allow_91 and sw1 == 0x91:
        return
    raise ProtocolError(f"{label} failed with unexpected status word SW={sw1:02X}{sw2:02X}.")


def read_iccid(
    conn,
    verbose: bool = False,
    reveal_sensitive: bool = False,
    deadline: float | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> str | None:
    """Best-effort read of EF_ICCID (2FE2) under MF (3F00); returns None if absent/unreadable."""
    _, sw1, sw2 = transmit_apdu(
        conn,
        [0x00, 0xA4, 0x00, 0x04, 0x02, 0x3F, 0x00],
        "SELECT MF",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    _require_sw_ok(sw1, sw2, "SELECT MF")

    _, sw1, sw2 = transmit_apdu(
        conn,
        [0x00, 0xA4, 0x00, 0x04, 0x02, 0x2F, 0xE2],
        "SELECT EF_ICCID",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    if (sw1, sw2) != (0x90, 0x00) and sw1 != 0x91:
        return None

    raw, sw1, sw2 = transmit_apdu(
        conn,
        [0x00, 0xB0, 0x00, 0x00, 0x0A],
        "READ BINARY EF_ICCID",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    if (sw1, sw2) != (0x90, 0x00):
        return None
    try:
        return decode_iccid(raw)
    except MalformedTlvError:
        return None


def find_usim_aid(
    conn,
    verbose: bool = False,
    deadline: float | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> list[int]:
    """Select MF and EF_DIR (2F00) and locate the USIM AID."""
    _, sw1, sw2 = transmit_apdu(
        conn, [0x00, 0xA4, 0x00, 0x04, 0x02, 0x3F, 0x00], "SELECT MF", verbose=verbose, deadline=deadline, log_fn=log_fn
    )
    _require_sw_ok(sw1, sw2, "SELECT MF")

    _, sw1, sw2 = transmit_apdu(
        conn, [0x00, 0xA4, 0x00, 0x04, 0x02, 0x2F, 0x00], "SELECT EF_DIR", verbose=verbose, deadline=deadline, log_fn=log_fn
    )
    _require_sw_ok(sw1, sw2, "SELECT EF_DIR")

    for rec in range(1, 21):
        d, sw1, sw2 = transmit_apdu(
            conn, [0x00, 0xB2, rec, 0x04, 0x00], f"READ RECORD EF_DIR #{rec}", verbose=verbose, deadline=deadline, log_fn=log_fn
        )
        if (sw1, sw2) == (0x6A, 0x83):
            break
        if (sw1, sw2) != (0x90, 0x00):
            continue
        if all(b == 0xFF for b in d):
            continue
        for tag, val in parse_bertlv(d, allow_padding=True):
            if tag == 0x61:
                for sub_t, sub_v in parse_bertlv(val, allow_padding=True):
                    if sub_t == 0x4F and len(sub_v) >= 7 and sub_v[:7] == [0xA0, 0x00, 0x00, 0x00, 0x87, 0x10, 0x02]:
                        return sub_v
    raise ProtocolError("USIM AID not found in EF_DIR (2F00).")


def read_imsi_and_ad(
    conn,
    usim_aid: list[int],
    verbose: bool = False,
    reveal_sensitive: bool = False,
    deadline: float | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> tuple[str, int | None]:
    """Select USIM AID, read EF_IMSI (6F07), and best-effort read EF_AD (6FAD) MNC length."""
    _, sw1, sw2 = transmit_apdu(
        conn,
        [0x00, 0xA4, 0x04, 0x04, len(usim_aid)] + usim_aid,
        "SELECT USIM",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    _require_sw_ok(sw1, sw2, "SELECT USIM")

    _, sw1, sw2 = transmit_apdu(
        conn,
        [0x00, 0xA4, 0x00, 0x04, 0x02, 0x6F, 0x07],
        "SELECT EF_IMSI",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    _require_sw_ok(sw1, sw2, "SELECT EF_IMSI")

    raw, sw1, sw2 = transmit_apdu(
        conn,
        [0x00, 0xB0, 0x00, 0x00, 0x09],
        "READ BINARY EF_IMSI",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    _require_sw_ok(sw1, sw2, "READ BINARY EF_IMSI", allow_91=False)
    imsi = decode_imsi(raw)

    # Best-effort read of EF_AD (6FAD) for authoritative MNC length (2 or 3 digits)
    mnc_len: int | None = None
    _, ad_sw1, ad_sw2 = transmit_apdu(
        conn,
        [0x00, 0xA4, 0x00, 0x04, 0x02, 0x6F, 0xAD],
        "SELECT EF_AD",
        verbose=verbose,
        reveal_sensitive=reveal_sensitive,
        deadline=deadline,
        log_fn=log_fn,
    )
    if (ad_sw1, ad_sw2) == (0x90, 0x00) or ad_sw1 == 0x91:
        ad_raw, r_sw1, r_sw2 = transmit_apdu(
            conn,
            [0x00, 0xB0, 0x00, 0x00, 0x04],
            "READ BINARY EF_AD",
            verbose=verbose,
            reveal_sensitive=reveal_sensitive,
            deadline=deadline,
            log_fn=log_fn,
        )
        if (r_sw1, r_sw2) == (0x90, 0x00):
            mnc_len = decode_ef_ad_mnc_length(ad_raw)

    return imsi, mnc_len


def _evaluate_plmn_confidence(imsi: str, target_mcc: str, target_mnc: str, mnc_len: int | None) -> tuple[str, str | None]:
    target_plmn = f"{target_mcc}{target_mnc}"
    if not imsi.startswith(target_plmn):
        if mnc_len is None:
            return "prefix_only_ambiguous", None
        return "confirmed_by_ef_ad", None

    if mnc_len is None:
        return (
            "prefix_only_ambiguous",
            f"EF_AD MNC length unavailable; matching {target_plmn} by prefix only (2/3-digit MNC ambiguity possible).",
        )
    if mnc_len != len(target_mnc):
        return (
            "mnc_length_mismatch",
            f"EF_AD specifies {mnc_len}-digit MNC, which conflicts with target {len(target_mnc)}-digit MNC ({target_mcc}-{target_mnc}).",
        )
    return "confirmed_by_ef_ad", None


@dataclass
class ProactiveOutcome:
    refresh_seen: bool = False
    polling_disabled: bool = False
    poll_interval_raw: list[int] | None = None
    unsupported_commands: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def handle_proactive(
    conn,
    sw1: int,
    sw2: int,
    loc_tlv: list[int],
    terminal_profile_mode: str = "compat",
    verbose: bool = False,
    reveal_sensitive: bool = False,
    deadline: float | None = None,
    max_loops: int = 15,
    log_fn: Callable[[str], None] | None = None,
) -> ProactiveOutcome:
    """Fetch and respond to proactive SIM commands honestly; never fake success for unimplemented commands."""
    outcome = ProactiveOutcome()

    for loop_idx in range(1, max_loops + 1):
        if sw1 != 0x91:
            break
        if sw2 < 1:
            raise ProtocolError("Card returned 9100 (invalid FETCH length).")

        fetch_data, fsw1, fsw2 = transmit_apdu(
            conn,
            [0x80, 0x12, 0x00, 0x00, sw2],
            f"FETCH #{loop_idx}",
            verbose=verbose,
            reveal_sensitive=reveal_sensitive,
            deadline=deadline,
            log_fn=log_fn,
        )
        _require_sw_ok(fsw1, fsw2, f"FETCH #{loop_idx}")

        outer = parse_bertlv(fetch_data, allow_padding=False)
        if len(outer) != 1 or outer[0][0] != 0xD0:
            raise MalformedTlvError("FETCH response missing single 0xD0 proactive command template.")

        ctlvs = parse_ctlv(outer[0][1])
        cmd_details = find_first(ctlvs, 0x01)
        if cmd_details is None or len(cmd_details) < 3:
            raise MalformedTlvError("Proactive command missing valid Command Details (0x01) TLV.")

        cmd_num, cmd_type, cmd_qual = cmd_details[0], cmd_details[1], cmd_details[2]
        cmd_name = CMD_NAMES.get(cmd_type, f"0x{cmd_type:02X}")
        if log_fn:
            log_fn(f"  [FETCH] cmd=0x{cmd_type:02X} ({cmd_name}) qual=0x{cmd_qual:02X}")

        extra: list[int] = []
        result_code = 0x00

        if cmd_type == 0x01:  # REFRESH
            if cmd_qual in SUPPORTED_REFRESH_QUALS:
                outcome.refresh_seen = True
                if cmd_qual != 0x03:
                    outcome.warnings.append(
                        f"REFRESH qual=0x{cmd_qual:02X} acknowledged via USIM re-select and EF_IMSI/EF_AD re-read only "
                        "(full file cache invalidation is not implemented; only qual=0x03 is hardware-verified)."
                    )
                result_code = 0x00
            else:
                result_code = 0x30
                outcome.unsupported_commands.append(f"0x01:qual=0x{cmd_qual:02X}")
        elif cmd_type == 0x02:  # MORE TIME
            result_code = 0x00
        elif cmd_type == 0x03:  # POLL INTERVAL
            dur = find_first(ctlvs, 0x04)
            if dur is not None:
                outcome.poll_interval_raw = list(dur)
                outcome.warnings.append(
                    "POLL INTERVAL (0x03) acknowledged and recorded; STATUS polling cadence uses fixed --polls/--settle-seconds rather than dynamic baseband timer scheduling."
                )
                extra = [0x84, len(dur)] + dur
                result_code = 0x00
            else:
                result_code = 0x30
                outcome.unsupported_commands.append("0x03:missing_duration")
        elif cmd_type == 0x04:  # POLLING OFF
            outcome.polling_disabled = True
            result_code = 0x00
        elif cmd_type == 0x05:  # SET UP EVENT LIST
            ev_list = find_first(ctlvs, 0x19)
            if ev_list is None or len(ev_list) == 0:
                result_code = 0x00
            elif 0x03 in ev_list:
                extra_events = [e for e in ev_list if e != 0x03]
                if extra_events:
                    outcome.warnings.append(
                        "SET UP EVENT LIST included unimplemented auxiliary events "
                        + ",".join(f"0x{e:02X}" for e in extra_events)
                        + "; only Location status (0x03) is actively driven."
                    )
                result_code = 0x00
            else:
                result_code = 0x30
                outcome.unsupported_commands.append("0x05:no_location_status")
        elif cmd_type == 0x25:  # SET UP MENU
            if terminal_profile_mode == "compat":
                outcome.warnings.append("SET UP MENU (0x25) acknowledged in compat mode without UI menu rendering.")
                result_code = 0x00
            else:
                result_code = 0x30
                outcome.unsupported_commands.append("0x25(SET UP MENU)")
        elif cmd_type == 0x26:  # PROVIDE LOCAL INFORMATION
            if cmd_qual == 0x00:
                if log_fn:
                    log_fn(f"  -> Replying Location Info TLV: {fmt_hex(loc_tlv)}")
                extra = loc_tlv
                result_code = 0x00
            else:
                # Reject IMEI/DateTime/Language/RAT/NMR queries honestly instead of fabricating values
                result_code = 0x30
                outcome.unsupported_commands.append(f"0x26:qual=0x{cmd_qual:02X}")
                if log_fn:
                    log_fn(f"  -> Rejecting unsupported PROVIDE LOCAL INFO qual=0x{cmd_qual:02X} with Result=0x30")
        else:
            # Never reply 0x00 for TIMER MANAGEMENT (0x27), SELECT ITEM (0x24), or any unknown STK command
            result_code = 0x30
            outcome.unsupported_commands.append(f"0x{cmd_type:02X}({cmd_name})")
            if log_fn:
                log_fn(f"  -> Rejecting unimplemented STK command {cmd_name} with Result=0x30")

        tr_body = [
            0x81, 0x03, cmd_num, cmd_type, cmd_qual,
            0x82, 0x02, 0x82, 0x81,
            0x83, 0x01, result_code,
        ] + extra
        _, sw1, sw2 = transmit_apdu(
            conn,
            [0x80, 0x14, 0x00, 0x00, len(tr_body)] + tr_body,
            f"TERMINAL RESPONSE ({cmd_name})",
            verbose=verbose,
            reveal_sensitive=reveal_sensitive,
            deadline=deadline,
            log_fn=log_fn,
        )
        _require_sw_ok(sw1, sw2, f"TERMINAL RESPONSE ({cmd_name})")
    else:
        if sw1 == 0x91:
            raise ProtocolError(f"Exceeded max proactive FETCH loops ({max_loops}).")

    return outcome


def execute_workflow(
    conn,
    reader_name: str,
    carrier: CarrierSpec,
    version: str,
    mode: str = "switch",
    allow_unverified: bool = False,
    polls: int = 3,
    terminal_profile_mode: str = "compat",
    timeout_seconds: float = 30.0,
    settle_seconds: float = 2.0,
    verbose: bool = False,
    show_raw_imsi: bool = False,
    log_fn: Callable[[str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SwitchResult:
    """Execute 5-phase workflow: inspect -> confirm -> execute -> verify -> cleanup."""
    target_plmn = carrier.plmn
    tp_verified = PROFILE_VERIFICATION[terminal_profile_mode]
    warnings: list[str] = []
    if not carrier.verified:
        warnings.append(f"Carrier {carrier.plmn_dashed} is unverified on hardware.")
    if not tp_verified:
        warnings.append(f"Terminal Profile mode {terminal_profile_mode!r} is not end-to-end verified on hardware.")

    result = SwitchResult(
        version=version,
        reader=reader_name,
        target_plmn=target_plmn,
        carrier_name=carrier.name,
        carrier_verified=carrier.verified,
        terminal_profile_mode=terminal_profile_mode,
        terminal_profile_verified=tp_verified,
        mode=mode,
        status="pending",
        exit_code=ExitCode.PROTOCOL_ERROR,
        final_state="unknown",
        warnings=warnings,
    )

    deadline = time.monotonic() + timeout_seconds if timeout_seconds > 0 else None
    loc_tlv = build_location_info_tlv(carrier.mcc, carrier.mnc)
    tp_payload = TERMINAL_PROFILES[terminal_profile_mode]

    try:
        # Phase 1: Inspect (read-only MF/EF_ICCID + EF_DIR/USIM/EF_IMSI/EF_AD)
        iccid = read_iccid(conn, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn)
        result.iccid = iccid
        if iccid is None:
            result.warnings.append("EF_ICCID (2FE2) could not be read; card identity matching is degraded.")

        usim_aid = find_usim_aid(conn, verbose=verbose, deadline=deadline, log_fn=log_fn)
        initial_imsi, initial_mnc_len = read_imsi_and_ad(
            conn, usim_aid, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        result.initial_imsi = initial_imsi
        result.ef_ad_mnc_length = initial_mnc_len

        card_match, card_reason = match_card_identity(carrier, initial_imsi, iccid)
        result.card_match = card_match
        result.card_match_reason = card_reason

        conf, conf_warn = _evaluate_plmn_confidence(initial_imsi, carrier.mcc, carrier.mnc, initial_mnc_len)
        result.plmn_match_confidence = conf
        if conf_warn:
            result.warnings.append(conf_warn)

        if log_fn:
            shown = initial_imsi if show_raw_imsi else mask_imsi(initial_imsi, len(target_plmn))
            log_fn(f"Initial IMSI: {shown} (PLMN={initial_imsi[:len(target_plmn)]})")

        is_prefix_home = initial_imsi.startswith(target_plmn)
        is_verified_home = is_prefix_home and conf == "confirmed_by_ef_ad"
        is_prefix_only_home = is_prefix_home and conf == "prefix_only_ambiguous"

        # Phase 2: Confirm mode, authorization, card match & idempotency
        if mode == "inspect":
            result.final_imsi = None
            result.final_state = "not_attempted"
            result.action_performed = False
            result.imsi_verified = is_verified_home
            if is_verified_home:
                result.status = "inspect_already_home"
            elif is_prefix_only_home:
                result.status = "inspect_prefix_matched"
            elif conf == "mnc_length_mismatch" and is_prefix_home:
                result.status = "inspect_mnc_mismatch"
            else:
                result.status = "inspect_roaming"
            result.exit_code = ExitCode.SUCCESS
            return result

        if is_verified_home and (card_match or allow_unverified):
            result.final_imsi = None
            result.final_state = "already_home"
            result.action_performed = False
            result.imsi_verified = True
            result.status = "already_home"
            result.exit_code = ExitCode.SUCCESS
            if log_fn:
                log_fn("Already on verified HOME PLMN; skipping STK state transitions.")
            return result

        if is_prefix_only_home and (card_match or allow_unverified):
            result.final_imsi = None
            result.final_state = "prefix_matched"
            result.action_performed = False
            result.imsi_verified = False
            result.status = "prefix_matched"
            result.exit_code = ExitCode.SUCCESS
            if log_fn:
                log_fn(
                    "IMSI prefix matches target HOME PLMN, but EF_AD is unavailable to verify MNC length; "
                    "skipping STK state transitions to avoid blind duplicate switching."
                )
            return result

        if mode == "dry-run":
            result.final_imsi = None
            result.final_state = "not_attempted"
            result.action_performed = False
            result.imsi_verified = False
            result.status = "dry_run_ready"
            result.exit_code = ExitCode.SUCCESS
            if not card_match and carrier.verified:
                result.warnings.append(f"Card mismatch ({card_reason}); switch would be blocked without --allow-unverified.")
            if log_fn:
                log_fn(
                    f"Dry-run: would switch {initial_imsi[:len(target_plmn)]} -> {target_plmn} "
                    f"using {terminal_profile_mode} terminal profile and {polls} STATUS polls."
                )
            return result

        # Gate actual switch execution on card identity, carrier verification, and profile verification
        if not allow_unverified:
            if not carrier.verified:
                result.final_imsi = None
                result.final_state = "not_attempted"
                result.status = "unverified_carrier_blocked"
                result.exit_code = ExitCode.USAGE_ERROR
                result.error = f"Carrier {carrier.plmn_dashed} is unverified. Pass --allow-unverified to attempt switching."
                return result
            if not card_match:
                result.final_imsi = None
                result.final_state = "not_attempted"
                result.status = "card_mismatch"
                result.exit_code = ExitCode.USAGE_ERROR
                result.error = (
                    f"Inserted card does not match verified {carrier.name} profile ({card_reason}). "
                    "Use --inspect first or pass --allow-unverified explicitly."
                )
                return result
            if not tp_verified:
                result.final_imsi = None
                result.final_state = "not_attempted"
                result.status = "unverified_profile_blocked"
                result.exit_code = ExitCode.USAGE_ERROR
                result.error = (
                    f"Terminal Profile {terminal_profile_mode!r} is not end-to-end verified on hardware. "
                    "Use default --terminal-profile compat or pass --allow-unverified."
                )
                return result

        # Phase 3: Execute USAT/STK switch sequence
        result.action_performed = True
        if log_fn:
            log_fn(f"1) Initializing STK session ({terminal_profile_mode} TERMINAL PROFILE)...")
        tp_apdu = [0x80, 0x10, 0x00, 0x00, len(tp_payload)] + tp_payload
        _, sw1, sw2 = transmit_apdu(
            conn, tp_apdu, "TERMINAL PROFILE", verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        _require_sw_ok(sw1, sw2, "TERMINAL PROFILE")
        out1 = handle_proactive(
            conn,
            sw1,
            sw2,
            loc_tlv,
            terminal_profile_mode=terminal_profile_mode,
            verbose=verbose,
            reveal_sensitive=show_raw_imsi,
            deadline=deadline,
            log_fn=log_fn,
        )
        _merge_proactive_outcome(result, out1)

        if log_fn:
            log_fn("2) Sending ENVELOPE (Location Status = No Service)...")
        env_nosvc = [0x80, 0xC2, 0x00, 0x00, 0x0C, 0xD6, 0x0A, 0x99, 0x01, 0x03, 0x82, 0x02, 0x82, 0x81, 0x9B, 0x01, 0x02]
        _, sw1, sw2 = transmit_apdu(
            conn, env_nosvc, "ENVELOPE No Service", verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        _require_sw_ok(sw1, sw2, "ENVELOPE No Service")
        out2 = handle_proactive(
            conn,
            sw1,
            sw2,
            loc_tlv,
            terminal_profile_mode=terminal_profile_mode,
            verbose=verbose,
            reveal_sensitive=show_raw_imsi,
            deadline=deadline,
            log_fn=log_fn,
        )
        _merge_proactive_outcome(result, out2)

        if result.polling_disabled:
            result.warnings.append("Card issued POLLING OFF (0x04); skipped STATUS polling loop.")
        else:
            if log_fn:
                log_fn(f"3) Sending {polls}x STATUS polls (80 F2 00 0C 00)...")
            for idx in range(1, polls + 1):
                if result.polling_disabled:
                    break
                _check_deadline(deadline)
                if settle_seconds > 0:
                    sleep_fn(min(1.0, settle_seconds))
                _, sw1, sw2 = transmit_apdu(
                    conn,
                    [0x80, 0xF2, 0x00, 0x0C, 0x00],
                    f"STATUS #{idx}",
                    verbose=verbose,
                    reveal_sensitive=show_raw_imsi,
                    deadline=deadline,
                    log_fn=log_fn,
                )
                _require_sw_ok(sw1, sw2, f"STATUS #{idx}")
                if sw1 == 0x91:
                    out3 = handle_proactive(
                        conn,
                        sw1,
                        sw2,
                        loc_tlv,
                        terminal_profile_mode=terminal_profile_mode,
                        verbose=verbose,
                        reveal_sensitive=show_raw_imsi,
                        deadline=deadline,
                        log_fn=log_fn,
                    )
                    _merge_proactive_outcome(result, out3)

        if settle_seconds > 0:
            _check_deadline(deadline)
            sleep_fn(settle_seconds)

        # Phase 4: Re-read EF_IMSI & EF_AD and verify target HOME PLMN
        after_imsi, after_mnc_len = read_imsi_and_ad(
            conn, usim_aid, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        result.final_imsi = after_imsi
        result.ef_ad_mnc_length = after_mnc_len
        final_conf, final_conf_warn = _evaluate_plmn_confidence(after_imsi, carrier.mcc, carrier.mnc, after_mnc_len)
        result.plmn_match_confidence = final_conf
        if final_conf_warn and final_conf_warn not in result.warnings:
            result.warnings.append(final_conf_warn)

        if log_fn:
            shown_after = after_imsi if show_raw_imsi else mask_imsi(after_imsi, len(target_plmn))
            log_fn(f"Final IMSI  : {shown_after} (PLMN={after_imsi[:len(target_plmn)]})")

        if final_conf == "mnc_length_mismatch" and after_imsi.startswith(target_plmn):
            result.imsi_verified = False
            result.final_state = "mnc_length_mismatch"
            result.status = "wrong_target_plmn"
            result.exit_code = ExitCode.WRONG_TARGET_PLMN
            result.error = final_conf_warn
        elif after_imsi.startswith(target_plmn) and final_conf == "confirmed_by_ef_ad":
            result.imsi_verified = True
            result.final_state = "verified"
            result.status = "success"
            result.exit_code = ExitCode.SUCCESS
        elif after_imsi.startswith(target_plmn) and final_conf == "prefix_only_ambiguous":
            result.imsi_verified = False
            result.final_state = "prefix_matched"
            result.status = "prefix_matched"
            result.exit_code = ExitCode.SUCCESS
        elif after_imsi == initial_imsi:
            result.imsi_verified = False
            result.final_state = "unchanged"
            result.status = "unchanged"
            result.exit_code = ExitCode.IMSI_UNCHANGED
        else:
            result.imsi_verified = False
            result.final_state = "wrong_target_plmn"
            result.status = "wrong_target_plmn"
            result.exit_code = ExitCode.WRONG_TARGET_PLMN
            result.error = f"IMSI changed to unexpected PLMN {after_imsi[:len(target_plmn)]}, expected {target_plmn}."
        return result

    except KeyboardInterrupt as exc:
        result.final_imsi = None
        result.final_state = "unknown"
        result.imsi_verified = False
        result.status = "interrupted"
        result.exit_code = ExitCode.INTERRUPTED
        result.error = str(exc) or "Interrupted by user."
        return result
    except SafetyViolationError as exc:
        result.final_imsi = None
        result.final_state = "unknown"
        result.imsi_verified = False
        result.status = "safety_blocked"
        result.exit_code = ExitCode.SAFETY_BLOCKED
        result.error = str(exc)
        return result
    except (ProtocolError, MalformedTlvError, ValueError) as exc:
        result.final_imsi = None
        result.final_state = "unknown"
        result.imsi_verified = False
        result.status = "protocol_error"
        result.exit_code = ExitCode.PROTOCOL_ERROR
        result.error = str(exc)
        return result
    except ReaderCommunicationError as exc:
        result.final_imsi = None
        result.final_state = "unknown"
        result.imsi_verified = False
        result.status = "reader_error"
        result.exit_code = ExitCode.READER_ERROR
        result.error = str(exc)
        return result
    finally:
        # Phase 5: Always disconnect cleanly
        try:
            conn.disconnect()
        except Exception:
            pass


def _merge_proactive_outcome(result: SwitchResult, outcome: ProactiveOutcome) -> None:
    if outcome.refresh_seen:
        result.refresh_seen = True
    if outcome.polling_disabled:
        result.polling_disabled = True
    if outcome.poll_interval_raw is not None:
        result.poll_interval_raw = outcome.poll_interval_raw
    result.unsupported_commands.extend(outcome.unsupported_commands)
    for w in outcome.warnings:
        if w not in result.warnings:
            result.warnings.append(w)
