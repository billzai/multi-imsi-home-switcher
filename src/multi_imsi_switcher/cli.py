"""Command-line interface for multi-imsi-home-switcher."""

import argparse
import gc
import json
import math
import signal
import sys
from typing import Callable

from . import __version__
from .carriers import lookup_carrier
from .exit_codes import ExitCode
from .protocol import PROFILE_VERIFICATION, TERMINAL_PROFILES, SwitchResult, execute_workflow
from .service_coordinator import OperationLock, ServiceCoordinationError, VoHiveServiceCoordinator


def _default_get_readers():
    from smartcard.System import readers

    return readers()


def _default_connect(reader):
    from smartcard.CardConnection import CardConnection

    conn = reader.createConnection()
    conn.connect(CardConnection.T0_protocol | CardConnection.T1_protocol)
    return conn


def select_reader(reader_list: list, reader_index: int | None, reader_name: str | None):
    """Safely select target PC/SC reader; require explicit choice when multiple readers exist."""
    if not reader_list:
        return None, "No PC/SC smartcard readers found."

    if reader_name is not None:
        needle = reader_name.lower()
        matches = [r for r in reader_list if needle in str(r).lower()]
        if not matches:
            return None, f"No PC/SC reader matching {reader_name!r}."
        if len(matches) > 1:
            return None, f"Multiple PC/SC readers match {reader_name!r}; refine --reader-name or use --reader-index."
        return matches[0], None

    if reader_index is not None:
        if reader_index < 0 or reader_index >= len(reader_list):
            return None, f"Reader index {reader_index} out of range (found {len(reader_list)})."
        return reader_list[reader_index], None

    if len(reader_list) > 1:
        names = ", ".join(f"[{i}] {r}" for i, r in enumerate(reader_list))
        return None, (
            f"Multiple PC/SC readers detected ({names}). "
            "Specify --reader-index or --reader-name explicitly to avoid touching the wrong SIM."
        )

    return reader_list[0], None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="switch_home_imsi.py",
        description="Safely inspect or switch a Multi-IMSI SIM/eSIM back to its HOME IMSI via PC/SC + USAT/STK.",
    )
    parser.add_argument("--mcc", default="515", help="Target HOME MCC (3 digits, default: 515)")
    parser.add_argument("--mnc", default="66", help="Target HOME MNC (2 or 3 digits, default: 66)")

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--list-readers", action="store_true", help="List available PC/SC readers and exit")
    mode_group.add_argument(
        "--inspect", action="store_true", help="Read-only check of EF_ICCID/EF_IMSI/EF_AD without STK commands"
    )
    mode_group.add_argument("--dry-run", action="store_true", help="Preview switch plan without sending STK state changes")

    reader_group = parser.add_mutually_exclusive_group()
    reader_group.add_argument("--reader-index", type=int, default=None, help="Explicit PC/SC reader index (>= 0)")
    reader_group.add_argument("--reader-name", default=None, help="Select PC/SC reader by case-insensitive substring")

    parser.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Allow switching on unverified carriers, mismatched cards, or unverified Terminal Profile modes",
    )
    parser.add_argument(
        "--terminal-profile",
        choices=sorted(TERMINAL_PROFILES.keys()),
        default="compat",
        help="Terminal Profile mode (default: compat [hardware-verified]; scoped requires --allow-unverified)",
    )
    parser.add_argument("--polls", type=int, default=3, help="Number of STATUS polls (1-10, default: 3)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Cooperative inter-APDU deadline in seconds (does not interrupt a blocking SCardTransmit call; default: 30)",
    )
    parser.add_argument("--settle-seconds", type=float, default=2.0, help="Wait seconds before re-reading EF_IMSI (default: 2)")
    parser.add_argument(
        "--manage-vohive2",
        action="store_true",
        help="Linux systemd only: stop VoHive2 / start pcscd before running and restore original service state afterwards",
    )
    parser.add_argument("--json", action="store_true", dest="json_output", help="Emit machine-readable JSON output")
    parser.add_argument("--verbose", action="store_true", help="Print TX/RX APDU traces (IMSI/ICCID bytes redacted by default)")
    parser.add_argument("--show-raw-imsi", action="store_true", help="Display unmasked IMSI/ICCID (opt-in; disabled by default)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(
    argv: list[str] | None = None,
    get_readers_fn: Callable[[], list] | None = None,
    connect_fn: Callable | None = None,
    coordinator_factory: Callable[[], VoHiveServiceCoordinator] | None = None,
    lock_factory: Callable[[], OperationLock] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    platform_name: str | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not (args.mcc.isdigit() and len(args.mcc) == 3):
        parser.error("--mcc must be 3 digits")
    if not (args.mnc.isdigit() and len(args.mnc) in (2, 3)):
        parser.error("--mnc must be 2 or 3 digits")
    if args.reader_index is not None and args.reader_index < 0:
        parser.error("--reader-index must be >= 0")
    if not (1 <= args.polls <= 10):
        parser.error("--polls must be between 1 and 10")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a finite number > 0")
    if not math.isfinite(args.settle_seconds) or args.settle_seconds < 0:
        parser.error("--settle-seconds must be a finite number >= 0")
    if args.list_readers and (
        args.manage_vohive2
        or args.reader_index is not None
        or args.reader_name is not None
        or args.allow_unverified
    ):
        parser.error(
            "--list-readers cannot be combined with --manage-vohive2, --reader-index, --reader-name, or --allow-unverified"
        )

    active_platform = platform_name or sys.platform
    get_readers = get_readers_fn or _default_get_readers
    connect = connect_fn or _default_connect

    def log(msg: str) -> None:
        stream = sys.stderr if args.json_output else sys.stdout
        print(msg, file=stream)

    def emit_json(payload: dict) -> None:
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    carrier = lookup_carrier(args.mcc, args.mnc)
    mode = "inspect" if args.inspect else ("dry-run" if args.dry_run else "switch")
    tp_verified = PROFILE_VERIFICATION[args.terminal_profile]

    if args.manage_vohive2 and not active_platform.startswith("linux"):
        msg = f"--manage-vohive2 is only supported on Linux systemd (current platform: {active_platform})."
        res = SwitchResult(
            version=__version__,
            reader="",
            target_plmn=carrier.plmn,
            carrier_name=carrier.name,
            carrier_verified=carrier.verified,
            terminal_profile_mode=args.terminal_profile,
            terminal_profile_verified=tp_verified,
            mode=mode,
            status="usage_error",
            exit_code=ExitCode.USAGE_ERROR,
            final_state="not_attempted",
            error=msg,
        )
        if args.json_output:
            emit_json(res.to_dict(show_raw_imsi=args.show_raw_imsi))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return int(ExitCode.USAGE_ERROR)

    if mode == "switch" and not args.allow_unverified:
        if not carrier.verified:
            msg = (
                f"Carrier {carrier.plmn_dashed} is unverified. "
                "Use --inspect or --dry-run first, or pass --allow-unverified to proceed."
            )
            res = SwitchResult(
                version=__version__,
                reader="",
                target_plmn=carrier.plmn,
                carrier_name=carrier.name,
                carrier_verified=carrier.verified,
                terminal_profile_mode=args.terminal_profile,
                terminal_profile_verified=tp_verified,
                mode=mode,
                status="unverified_carrier_blocked",
                exit_code=ExitCode.USAGE_ERROR,
                final_state="not_attempted",
                error=msg,
            )
            if args.json_output:
                emit_json(res.to_dict(show_raw_imsi=args.show_raw_imsi))
            else:
                print(f"ERROR: {msg}", file=sys.stderr)
            return int(ExitCode.USAGE_ERROR)
        if not tp_verified:
            msg = (
                f"Terminal Profile {args.terminal_profile!r} is not end-to-end verified on hardware. "
                "Use default --terminal-profile compat or pass --allow-unverified."
            )
            res = SwitchResult(
                version=__version__,
                reader="",
                target_plmn=carrier.plmn,
                carrier_name=carrier.name,
                carrier_verified=carrier.verified,
                terminal_profile_mode=args.terminal_profile,
                terminal_profile_verified=tp_verified,
                mode=mode,
                status="unverified_profile_blocked",
                exit_code=ExitCode.USAGE_ERROR,
                final_state="not_attempted",
                error=msg,
            )
            if args.json_output:
                emit_json(res.to_dict(show_raw_imsi=args.show_raw_imsi))
            else:
                print(f"ERROR: {msg}", file=sys.stderr)
            return int(ExitCode.USAGE_ERROR)

    need_lock = not args.list_readers
    op_lock = None
    coordinator = None
    prev_sigint = None
    prev_sigterm = None

    if need_lock:
        op_lock = lock_factory() if lock_factory else OperationLock()

    if args.manage_vohive2 and not args.list_readers:
        coordinator = coordinator_factory() if coordinator_factory else VoHiveServiceCoordinator(use_sudo=False)

    if need_lock:
        def _handle_signal(signum, _frame):
            raise KeyboardInterrupt(f"Signal {signum} received")

        prev_sigint = signal.getsignal(signal.SIGINT)
        prev_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

    exit_code = int(ExitCode.SUCCESS)
    result: SwitchResult | None = None
    reader_list = None
    chosen = None
    conn = None
    kwargs = None

    try:
        if op_lock is not None:
            try:
                op_lock.acquire()
            except ServiceCoordinationError as exc:
                result = SwitchResult(
                    version=__version__,
                    reader="",
                    target_plmn=carrier.plmn,
                    carrier_name=carrier.name,
                    carrier_verified=carrier.verified,
                    terminal_profile_mode=args.terminal_profile,
                    terminal_profile_verified=tp_verified,
                    mode=mode,
                    status="lock_conflict",
                    exit_code=ExitCode.SERVICE_ERROR,
                    final_state="not_attempted",
                    error=str(exc),
                )
                exit_code = int(ExitCode.SERVICE_ERROR)

        if result is None and coordinator is not None:
            try:
                coordinator.prepare_for_pcsc()
            except ServiceCoordinationError as exc:
                result = SwitchResult(
                    version=__version__,
                    reader="",
                    target_plmn=carrier.plmn,
                    carrier_name=carrier.name,
                    carrier_verified=carrier.verified,
                    terminal_profile_mode=args.terminal_profile,
                    terminal_profile_verified=tp_verified,
                    mode=mode,
                    status="service_error",
                    exit_code=ExitCode.SERVICE_ERROR,
                    final_state="not_attempted",
                    error=str(exc),
                )
                exit_code = int(ExitCode.SERVICE_ERROR)

        if result is None:
            try:
                reader_list = get_readers()
            except Exception as exc:
                result = SwitchResult(
                    version=__version__,
                    reader="",
                    target_plmn=carrier.plmn,
                    carrier_name=carrier.name,
                    carrier_verified=carrier.verified,
                    terminal_profile_mode=args.terminal_profile,
                    terminal_profile_verified=tp_verified,
                    mode=mode,
                    status="reader_error",
                    exit_code=ExitCode.READER_ERROR,
                    final_state="not_attempted",
                    error=f"Failed to enumerate PC/SC readers: {exc}",
                )
                exit_code = int(ExitCode.READER_ERROR)
            else:
                if args.list_readers:
                    names = [str(r) for r in reader_list]
                    if args.json_output:
                        emit_json({"version": __version__, "readers": names, "exit_code": 0})
                    else:
                        if not names:
                            print("No PC/SC smartcard readers found.")
                        for idx, name in enumerate(names):
                            print(f"[{idx}] {name}")
                    return int(ExitCode.SUCCESS)

                chosen, sel_err = select_reader(reader_list, args.reader_index, args.reader_name)
                if chosen is None:
                    code = ExitCode.READER_ERROR if not reader_list else ExitCode.USAGE_ERROR
                    result = SwitchResult(
                        version=__version__,
                        reader="",
                        target_plmn=carrier.plmn,
                        carrier_name=carrier.name,
                        carrier_verified=carrier.verified,
                        terminal_profile_mode=args.terminal_profile,
                        terminal_profile_verified=tp_verified,
                        mode=mode,
                        status="reader_error" if code == ExitCode.READER_ERROR else "usage_error",
                        exit_code=code,
                        final_state="not_attempted",
                        error=sel_err,
                    )
                    exit_code = int(code)
                else:
                    reader_str = str(chosen)
                    log(f"Reader: {reader_str}")
                    try:
                        conn = connect(chosen)
                    except Exception as exc:
                        result = SwitchResult(
                            version=__version__,
                            reader=reader_str,
                            target_plmn=carrier.plmn,
                            carrier_name=carrier.name,
                            carrier_verified=carrier.verified,
                            terminal_profile_mode=args.terminal_profile,
                            terminal_profile_verified=tp_verified,
                            mode=mode,
                            status="reader_error",
                            exit_code=ExitCode.READER_ERROR,
                            final_state="not_attempted",
                            error=f"Failed to connect to reader {reader_str}: {exc}",
                        )
                        exit_code = int(ExitCode.READER_ERROR)
                    else:
                        kwargs = dict(
                            conn=conn,
                            reader_name=reader_str,
                            carrier=carrier,
                            version=__version__,
                            mode=mode,
                            allow_unverified=args.allow_unverified,
                            polls=args.polls,
                            terminal_profile_mode=args.terminal_profile,
                            timeout_seconds=args.timeout,
                            settle_seconds=args.settle_seconds,
                            verbose=args.verbose,
                            show_raw_imsi=args.show_raw_imsi,
                            log_fn=log,
                        )
                        if sleep_fn is not None:
                            kwargs["sleep_fn"] = sleep_fn
                        result = execute_workflow(**kwargs)
                        exit_code = int(result.exit_code)

    except KeyboardInterrupt as exc:
        if result is not None:
            result.final_imsi = None
            result.final_state = "unknown"
            result.imsi_verified = False
            result.status = "interrupted"
            result.exit_code = ExitCode.INTERRUPTED
            result.error = str(exc) or "Interrupted by user."
        else:
            result = SwitchResult(
                version=__version__,
                reader=str(chosen) if chosen is not None else "",
                target_plmn=carrier.plmn,
                carrier_name=carrier.name,
                carrier_verified=carrier.verified,
                terminal_profile_mode=args.terminal_profile,
                terminal_profile_verified=tp_verified,
                mode=mode,
                status="interrupted",
                exit_code=ExitCode.INTERRUPTED,
                final_state="unknown",
                error=str(exc) or "Interrupted by user.",
            )
        exit_code = int(ExitCode.INTERRUPTED)
    finally:
        cleanup_signals: list[int] = []

        def _defer_cleanup_signal(signum, _frame):
            cleanup_signals.append(signum)

        if prev_sigint is not None:
            signal.signal(signal.SIGINT, _defer_cleanup_signal)
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, _defer_cleanup_signal)

        try:
            # Release pyscard connection/context references before stopping pcscd.service
            kwargs = None
            conn = None
            chosen = None
            reader_list = None
            gc.collect()
            if coordinator is not None:
                try:
                    restored, restore_err = coordinator.restore()
                except Exception as exc:
                    restored, restore_err = False, f"restore_exception: {exc}"
                if result is not None:
                    result.service_restored = restored
                    result.service_restore_error = restore_err
                    if restored is False:
                        if exit_code == int(ExitCode.SUCCESS):
                            result.status = "service_restore_failed"
                            result.exit_code = ExitCode.SERVICE_ERROR
                            exit_code = int(ExitCode.SERVICE_ERROR)
                            if restore_err:
                                result.error = restore_err
                        else:
                            if restore_err:
                                warn = f"Service restore also failed: {restore_err}"
                                if warn not in result.warnings:
                                    result.warnings.append(warn)
            if op_lock is not None:
                try:
                    op_lock.release()
                except Exception as exc:
                    if result is not None:
                        result.warnings.append(f"Lock release warning: {exc}")
        finally:
            if prev_sigint is not None:
                signal.signal(signal.SIGINT, prev_sigint)
            if prev_sigterm is not None:
                signal.signal(signal.SIGTERM, prev_sigterm)

        if cleanup_signals and result is not None:
            warn = f"Deferred cleanup signals ({','.join(str(s) for s in cleanup_signals)}) until service restore/lock release finished."
            if warn not in result.warnings:
                result.warnings.append(warn)

    if result is not None:
        if args.json_output:
            emit_json(result.to_dict(show_raw_imsi=args.show_raw_imsi))
        else:
            log(
                f"Mode: {result.mode} | Action Performed: {'YES' if result.action_performed else 'NO'} "
                f"| Final State: {result.final_state} | Target Verified: {'YES' if result.imsi_verified else 'NO'}"
            )
            if result.service_restored is not None:
                log(f"Service Restored: {'YES' if result.service_restored else 'NO'}")
            if result.error:
                print(f"ERROR [{result.status}]: {result.error}", file=sys.stderr)
            else:
                log(f"Result: {result.status.upper()} (exit_code={exit_code})")
            if result.service_restored is False and result.service_restore_error:
                print(f"ERROR [service_restore]: {result.service_restore_error}", file=sys.stderr)

    return exit_code
