"""Core USAT/STK protocol engine with strict error handling, timeouts, and verification."""

from dataclasses import dataclass, field
import time
from typing import Callable

from .carriers import CarrierSpec
from .exit_codes import ExitCode
from .safety import (
    SafetyViolationError,
    fmt_hex,
    fmt_hex_spaced,
    mask_imsi,
    redact_hex_for_log,
    validate_apdu,
)
from .tlv import (
    MalformedTlvError,
    build_location_info_tlv,
    decode_imsi,
    find_first,
    parse_bertlv,
    parse_ctlv,
)

# Scoped Terminal Profile (20 bytes, 3GPP TS 31.111 Section 5.2):
# Only declares capabilities actually implemented by this tool.
SCOPED_TERMINAL_PROFILE = [
    0x29,  # Byte 1: Profile download (0x01) | Menu selection (0x08) | Timer expiration (0x20)
    0x01,  # Byte 2: Command result (0x01)
    0xE8,  # Byte 3: MORE TIME (0x08) | POLL INTERVAL (0x20) | POLLING OFF (0x40) | REFRESH (0x80)
    0x01,  # Byte 4: SELECT ITEM (0x01 -> handled safely with 0x10 cancel)
    0x16,  # Byte 5: SET UP MENU (0x02) | PROVIDE LOCAL INFO (0x04) | SET UP EVENT LIST (0x10)
    0x01,  # Byte 6: Location status event (0x01)
    0x00,  # Byte 7: Card reader capabilities (none)
    0x07,  # Byte 8: TIMER MANAGEMENT start/stop/get (0x03) | PROVIDE LOCAL INFO date/time (0x04)
    0x10,  # Byte 9: PROVIDE LOCAL INFO language (0x10)
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,  # Bytes 10-16: unused
    0x03,  # Byte 17: Access Technology Change event (0x01) | PROVIDE LOCAL INFO Access Tech (0x02)
    0x00, 0x00, 0x00,  # Bytes 18-20: unused
]

# Legacy compatibility Terminal Profile verified on DITO eSIM in v0.1.
COMPAT_TERMINAL_PROFILE = [
    0xFF, 0xFF, 0xFF, 0xFF, 0x7F, 0xFF, 0x00, 0xFF, 0xFF, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00,
]

TERMINAL_PROFILES = {
    "scoped": SCOPED_TERMINAL_PROFILE,
    "compat": COMPAT_TERMINAL_PROFILE,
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

SUPPORTED_PROVIDE_LOCAL_QUALS = {0x00, 0x01, 0x03, 0x04, 0x06, 0x09}


class ProtocolError(RuntimeError):
    """Raised on USIM/STK protocol or status word failure."""


class ProtocolTimeoutError(ProtocolError):
    """Raised when overall card operation exceeds deadline."""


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
    initial_imsi: str | None = None
    final_imsi: str | None = None
    imsi_verified: bool = False
    service_restored: bool | None = None
    vowifi_registered: bool | None = None
    refresh_seen: bool = False
    unsupported_commands: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self, show_raw_imsi: bool = False) -> dict:
        init_val = self.initial_imsi if show_raw_imsi else mask_imsi(self.initial_imsi, len(self.target_plmn))
        final_val = self.final_imsi if show_raw_imsi else mask_imsi(self.final_imsi, len(self.target_plmn))
        return {
            "version": self.version,
            "reader": self.reader,
            "initial_imsi": init_val,
            "initial_plmn": self.initial_imsi[: len(self.target_plmn)] if self.initial_imsi else None,
            "target_plmn": self.target_plmn,
            "final_imsi": final_val,
            "final_plmn": self.final_imsi[: len(self.target_plmn)] if self.final_imsi else None,
            "carrier_name": self.carrier_name,
            "carrier_verified": self.carrier_verified,
            "mode": self.mode,
            "imsi_verified": self.imsi_verified,
            "refresh_seen": self.refresh_seen,
            "unsupported_commands": self.unsupported_commands,
            "service_restored": self.service_restored,
            "vowifi_registered": self.vowifi_registered,
            "status": self.status,
            "exit_code": int(self.exit_code),
            "warnings": self.warnings,
            "error": self.error,
        }


def _check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise ProtocolTimeoutError("Operation exceeded configured execution timeout.")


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
    """Validate and transmit APDU with bounded 61XX/6CXX handling and timeout enforcement."""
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


def read_imsi(
    conn,
    usim_aid: list[int],
    verbose: bool = False,
    reveal_sensitive: bool = False,
    deadline: float | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> str:
    """Select USIM AID and EF_IMSI (6F07), then decode IMSI."""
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
    return decode_imsi(raw)


def handle_proactive(
    conn,
    sw1: int,
    sw2: int,
    loc_tlv: list[int],
    verbose: bool = False,
    reveal_sensitive: bool = False,
    deadline: float | None = None,
    max_loops: int = 15,
    log_fn: Callable[[str], None] | None = None,
) -> tuple[bool, list[str]]:
    """Fetch and respond to proactive SIM commands; reject unimplemented commands with 0x30."""
    refresh_seen = False
    unsupported_commands: list[str] = []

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
            refresh_seen = True
        elif cmd_type in (0x02, 0x04, 0x05, 0x25):  # MORE TIME, POLLING OFF, SET UP EVENT LIST, SET UP MENU
            result_code = 0x00
        elif cmd_type == 0x03:  # POLL INTERVAL
            dur = find_first(ctlvs, 0x04)
            if dur is not None:
                extra = [0x84, len(dur)] + dur
        elif cmd_type == 0x24:  # SELECT ITEM
            result_code = 0x10  # User terminated proactive session safely
        elif cmd_type == 0x26:  # PROVIDE LOCAL INFORMATION
            if cmd_qual == 0x00:
                if log_fn:
                    log_fn(f"  -> Replying Location Info TLV: {fmt_hex(loc_tlv)}")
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
                unsupported_commands.append(f"0x26:qual=0x{cmd_qual:02X}")
        elif cmd_type == 0x27:  # TIMER MANAGEMENT
            tid = find_first(ctlvs, 0x24)
            if tid:
                extra = [0xA4, 0x01, tid[0]]
        else:
            # Never reply success (0x00) for unimplemented STK commands
            result_code = 0x30
            unsupported_commands.append(f"0x{cmd_type:02X}({cmd_name})")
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

    return refresh_seen, unsupported_commands


def execute_workflow(
    conn,
    reader_name: str,
    carrier: CarrierSpec,
    version: str,
    mode: str = "switch",
    polls: int = 3,
    terminal_profile_mode: str = "scoped",
    timeout_seconds: float = 30.0,
    settle_seconds: float = 2.0,
    verbose: bool = False,
    show_raw_imsi: bool = False,
    log_fn: Callable[[str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SwitchResult:
    """Execute 5-phase workflow: inspect -> confirm -> execute -> verify -> cleanup."""
    target_plmn = carrier.plmn
    warnings: list[str] = []
    if not carrier.verified:
        warnings.append(f"Carrier {carrier.plmn_dashed} is experimental/unverified on hardware.")

    result = SwitchResult(
        version=version,
        reader=reader_name,
        target_plmn=target_plmn,
        carrier_name=carrier.name,
        carrier_verified=carrier.verified,
        mode=mode,
        status="pending",
        exit_code=ExitCode.PROTOCOL_ERROR,
        warnings=warnings,
    )

    deadline = time.monotonic() + timeout_seconds if timeout_seconds > 0 else None
    loc_tlv = build_location_info_tlv(carrier.mcc, carrier.mnc)
    tp_payload = TERMINAL_PROFILES[terminal_profile_mode]

    try:
        # Phase 1: Inspect (read-only)
        usim_aid = find_usim_aid(conn, verbose=verbose, deadline=deadline, log_fn=log_fn)
        initial_imsi = read_imsi(
            conn, usim_aid, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        result.initial_imsi = initial_imsi
        result.final_imsi = initial_imsi

        if log_fn:
            shown = initial_imsi if show_raw_imsi else mask_imsi(initial_imsi, len(target_plmn))
            log_fn(f"Initial IMSI: {shown} (PLMN={initial_imsi[:len(target_plmn)]})")

        is_already_home = initial_imsi.startswith(target_plmn)

        # Phase 2: Confirm mode & idempotency
        if mode == "inspect":
            result.imsi_verified = is_already_home
            result.status = "already_home" if is_already_home else "inspect_roaming"
            result.exit_code = ExitCode.SUCCESS
            return result

        if is_already_home:
            result.imsi_verified = True
            result.status = "already_home"
            result.exit_code = ExitCode.SUCCESS
            if log_fn:
                log_fn("Already on target HOME PLMN; skipping STK state transitions.")
            return result

        if mode == "dry-run":
            result.imsi_verified = False
            result.status = "dry_run_ready"
            result.exit_code = ExitCode.SUCCESS
            if log_fn:
                log_fn(
                    f"Dry-run: would switch {initial_imsi[:len(target_plmn)]} -> {target_plmn} "
                    f"using {terminal_profile_mode} terminal profile and {polls} STATUS polls."
                )
            return result

        # Phase 3: Execute USAT/STK switch sequence
        if log_fn:
            log_fn(f"1) Initializing STK session ({terminal_profile_mode} TERMINAL PROFILE)...")
        tp_apdu = [0x80, 0x10, 0x00, 0x00, len(tp_payload)] + tp_payload
        _, sw1, sw2 = transmit_apdu(
            conn, tp_apdu, "TERMINAL PROFILE", verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        _require_sw_ok(sw1, sw2, "TERMINAL PROFILE")
        ref, unsup = handle_proactive(
            conn, sw1, sw2, loc_tlv, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        result.refresh_seen = result.refresh_seen or ref
        result.unsupported_commands.extend(unsup)

        if log_fn:
            log_fn("2) Sending ENVELOPE (Location Status = No Service)...")
        env_nosvc = [0x80, 0xC2, 0x00, 0x00, 0x0C, 0xD6, 0x0A, 0x99, 0x01, 0x03, 0x82, 0x02, 0x82, 0x81, 0x9B, 0x01, 0x02]
        _, sw1, sw2 = transmit_apdu(
            conn, env_nosvc, "ENVELOPE No Service", verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        _require_sw_ok(sw1, sw2, "ENVELOPE No Service")
        ref, unsup = handle_proactive(
            conn, sw1, sw2, loc_tlv, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        result.refresh_seen = result.refresh_seen or ref
        result.unsupported_commands.extend(unsup)

        if log_fn:
            log_fn(f"3) Sending {polls}x STATUS polls (80 F2 00 0C 00)...")
        for idx in range(1, polls + 1):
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
                ref, unsup = handle_proactive(
                    conn, sw1, sw2, loc_tlv, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
                )
                result.refresh_seen = result.refresh_seen or ref
                result.unsupported_commands.extend(unsup)

        if settle_seconds > 0:
            _check_deadline(deadline)
            sleep_fn(settle_seconds)

        # Phase 4: Verify final IMSI matches target HOME PLMN
        after_imsi = read_imsi(
            conn, usim_aid, verbose=verbose, reveal_sensitive=show_raw_imsi, deadline=deadline, log_fn=log_fn
        )
        result.final_imsi = after_imsi
        if log_fn:
            shown_after = after_imsi if show_raw_imsi else mask_imsi(after_imsi, len(target_plmn))
            log_fn(f"Final IMSI  : {shown_after} (PLMN={after_imsi[:len(target_plmn)]})")

        if after_imsi.startswith(target_plmn):
            result.imsi_verified = True
            result.status = "success"
            result.exit_code = ExitCode.SUCCESS
        elif after_imsi == initial_imsi:
            result.imsi_verified = False
            result.status = "unchanged"
            result.exit_code = ExitCode.IMSI_UNCHANGED
        else:
            result.imsi_verified = False
            result.status = "wrong_target_plmn"
            result.exit_code = ExitCode.WRONG_TARGET_PLMN
            result.error = f"IMSI changed to unexpected PLMN {after_imsi[:len(target_plmn)]}, expected {target_plmn}."
        return result

    except SafetyViolationError as exc:
        result.status = "safety_blocked"
        result.exit_code = ExitCode.SAFETY_BLOCKED
        result.error = str(exc)
        return result
    except (ProtocolError, MalformedTlvError, ValueError) as exc:
        result.status = "protocol_error"
        result.exit_code = ExitCode.PROTOCOL_ERROR
        result.error = str(exc)
        return result
    except ReaderCommunicationError as exc:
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
