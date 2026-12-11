"""CLI flags, multi-reader safety, platform limits, locking, JSON masking, and service restoration tests."""

import json

import pytest

from mock_scard import MockReader, MockSmartCardConnection
from multi_imsi_switcher.cli import main as cli_main
from multi_imsi_switcher.exit_codes import ExitCode
from multi_imsi_switcher.service_coordinator import (
    OperationLock,
    ServiceCoordinationError,
    VoHiveServiceCoordinator,
)


def test_list_readers_and_json_output(capsys):
    r1 = MockReader("Alcor Link AK9563 00 00", lambda: MockSmartCardConnection())
    rc = cli_main(["--list-readers", "--json"], get_readers_fn=lambda: [r1])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["readers"] == ["Alcor Link AK9563 00 00"]


def test_multiple_readers_requires_explicit_selection(capsys):
    r1 = MockReader("Reader A", lambda: MockSmartCardConnection())
    r2 = MockReader("Reader B", lambda: MockSmartCardConnection())
    rc = cli_main(["--inspect", "--json"], get_readers_fn=lambda: [r1, r2])
    assert rc == int(ExitCode.USAGE_ERROR)
    payload = json.loads(capsys.readouterr().out)
    assert "Multiple PC/SC readers" in payload["error"]
    assert payload["final_imsi"] is None
    assert payload["final_state"] == "not_attempted"


def test_negative_reader_index_and_invalid_cli_flags_rejected():
    for bad_args in [
        ["--reader-index", "-1"],
        ["--timeout", "nan"],
        ["--timeout", "inf"],
        ["--settle-seconds", "nan"],
        ["--settle-seconds", "-inf"],
        ["--inspect", "--dry-run"],
        ["--list-readers", "--inspect"],
        ["--reader-index", "0", "--reader-name", "AK9563"],
        ["--list-readers", "--manage-vohive2"],
        ["--list-readers", "--reader-index", "0"],
        ["--list-readers", "--allow-unverified"],
    ]:
        with pytest.raises(SystemExit) as exc:
            cli_main(bad_args, get_readers_fn=lambda: [])
        assert exc.value.code == 2


def test_reader_name_selection_and_masked_json_output(capsys, tmp_path):
    r1 = MockReader("Generic Reader A", lambda: MockSmartCardConnection(initial_imsi="204040000000001"))
    r2 = MockReader("Alcor Link AK9563 00 00", lambda: MockSmartCardConnection(initial_imsi="204040000000001"))
    rc = cli_main(
        ["--reader-name", "AK9563", "--json"],
        get_readers_fn=lambda: [r1, r2],
        connect_fn=lambda r: r.createConnection(),
        lock_factory=lambda: OperationLock(str(tmp_path / "sw.lock")),
        sleep_fn=lambda _: None,
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["reader"] == "Alcor Link AK9563 00 00"
    assert payload["iccid"] == "896366**************"
    assert payload["initial_imsi"] == "20404**********"
    assert payload["final_imsi"] == "51566**********"
    assert payload["final_state"] == "verified"
    assert payload["action_performed"] is True
    assert payload["imsi_verified"] is True
    assert payload["vowifi_registered"] is None
    assert payload["timeout_model"] == "cooperative_between_apdus"
    assert payload["status"] == "success"


def test_unverified_carrier_and_scoped_profile_gating(capsys, tmp_path):
    r = MockReader("Mock Reader", lambda: MockSmartCardConnection(initial_imsi="204040000000001"))

    # Unverified carrier switch blocked without --allow-unverified
    rc_blocked = cli_main(
        ["--mcc", "515", "--mnc", "03", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc_blocked == int(ExitCode.USAGE_ERROR)
    assert json.loads(capsys.readouterr().out)["status"] == "unverified_carrier_blocked"

    # Unverified scoped profile blocked without --allow-unverified
    rc_scoped_blocked = cli_main(
        ["--mcc", "515", "--mnc", "66", "--terminal-profile", "scoped", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc_scoped_blocked == int(ExitCode.USAGE_ERROR)
    assert json.loads(capsys.readouterr().out)["status"] == "unverified_profile_blocked"

    # Inspect allowed without --allow-unverified; action_performed must be False and final_imsi None
    rc_inspect = cli_main(
        ["--mcc", "515", "--mnc", "03", "--inspect", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc_inspect == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["carrier_verified"] is False
    assert payload["action_performed"] is False
    assert payload["final_imsi"] is None
    assert payload["final_state"] == "not_attempted"

    # Dry-run with --allow-unverified
    rc_allowed = cli_main(
        ["--mcc", "515", "--mnc", "03", "--allow-unverified", "--dry-run", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        lock_factory=lambda: OperationLock(str(tmp_path / "dr.lock")),
        sleep_fn=lambda _: None,
    )
    assert rc_allowed == 0
    allowed_payload = json.loads(capsys.readouterr().out)
    assert allowed_payload["status"] == "dry_run_ready"
    assert allowed_payload["action_performed"] is False
    assert allowed_payload["final_imsi"] is None


def test_non_linux_rejects_manage_vohive2_but_allows_help(capsys):
    rc = cli_main(["--manage-vohive2", "--json"], platform_name="darwin", get_readers_fn=lambda: [])
    assert rc == int(ExitCode.USAGE_ERROR)
    payload = json.loads(capsys.readouterr().out)
    assert "only supported on Linux" in payload["error"]

    with pytest.raises(SystemExit) as exc:
        cli_main(["--version"])
    assert exc.value.code == 0
    assert "0.2.0" in capsys.readouterr().out


def test_concurrent_operation_lock_conflict(tmp_path, capsys):
    lock_path = str(tmp_path / "concurrent.lock")
    holder = OperationLock(lock_path)
    holder.acquire()
    try:
        r = MockReader("Mock Reader", lambda: MockSmartCardConnection())
        rc = cli_main(
            ["--json"],
            get_readers_fn=lambda: [r],
            connect_fn=lambda rd: rd.createConnection(),
            lock_factory=lambda: OperationLock(lock_path),
        )
        assert rc == int(ExitCode.SERVICE_ERROR)
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "lock_conflict"
    finally:
        holder.release()


def test_service_coordinator_verifies_all_three_units_and_reports_mismatch(tmp_path):
    # Case 1: Clean restore (including stopping pcscd re-triggered by Wants=pcscd.service)
    state = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    def fake_runner_ok(cmd, timeout=10.0):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            unit = cmd[2]
            state[unit] = True
            if unit == "vohive2.service":
                state["pcscd.service"] = True
            return (0, "", "")
        return (1, "", "unexpected")

    coord = VoHiveServiceCoordinator(runner=fake_runner_ok, sleep_fn=lambda _: None)
    coord.prepare_for_pcsc()
    restored, err = coord.restore()
    assert restored is True
    assert err is None
    assert state == {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    # Case 2: pcscd.socket stayed active when it was originally inactive -> must report False!
    state_bad = {"vohive2.service": False, "pcscd.service": False, "pcscd.socket": False}

    def fake_runner_socket_stuck(cmd, timeout=10.0):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state_bad[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "start"]:
            state_bad[cmd[2]] = True
            if cmd[2] == "pcscd.service":
                state_bad["pcscd.socket"] = True
            return (0, "", "")
        if cmd[:2] == ["systemctl", "stop"]:
            if cmd[2] == "pcscd.socket":
                return (1, "", "failed to stop socket")
            state_bad[cmd[2]] = False
            return (0, "", "")
        return (0, "", "")

    coord2 = VoHiveServiceCoordinator(runner=fake_runner_socket_stuck, sleep_fn=lambda _: None)
    coord2.prepare_for_pcsc()
    restored2, err2 = coord2.restore()
    assert restored2 is False
    assert err2 is not None and "pcscd.socket" in err2

    # Case 3: systemctl timeout during prepare_for_pcsc -> raises ServiceCoordinationError
    def fake_runner_timeout(cmd, timeout=10.0):
        return (124, "", "command_timeout after 10.0s")

    coord3 = VoHiveServiceCoordinator(runner=fake_runner_timeout, sleep_fn=lambda _: None)
    with pytest.raises(ServiceCoordinationError, match="query_timeout"):
        coord3.prepare_for_pcsc()


def test_cli_with_manage_vohive2_restores_on_interrupt_and_surfaces_restore_failure(tmp_path, capsys):
    state = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    def fake_runner(cmd, timeout=10.0):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            state[cmd[2]] = True
            return (0, "", "")
        return (0, "", "")

    r = MockReader("Mock Reader", lambda: MockSmartCardConnection())
    rc = cli_main(
        ["--manage-vohive2", "--json"],
        platform_name="linux",
        get_readers_fn=lambda: [r],
        connect_fn=lambda _rd: (_ for _ in ()).throw(KeyboardInterrupt()),
        coordinator_factory=lambda: VoHiveServiceCoordinator(runner=fake_runner, sleep_fn=lambda _: None),
        lock_factory=lambda: OperationLock(str(tmp_path / "int.lock")),
    )
    assert rc == int(ExitCode.INTERRUPTED)
    payload = json.loads(capsys.readouterr().out)
    assert payload["service_restored"] is True
    assert payload["final_imsi"] is None
    assert payload["final_state"] == "unknown"

    # Simulate restore failure even when SIM inspect succeeded -> CLI must return SERVICE_ERROR (23)
    state_fail = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    def fake_runner_fail_start(cmd, timeout=10.0):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state_fail[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state_fail[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            if cmd[2] == "vohive2.service":
                return (1, "", "start failed")
            state_fail[cmd[2]] = True
            return (0, "", "")
        return (0, "", "")

    r_ok = MockReader("Mock Reader", lambda: MockSmartCardConnection(initial_imsi="515660000000001"))
    rc_fail = cli_main(
        ["--manage-vohive2", "--inspect", "--json"],
        platform_name="linux",
        get_readers_fn=lambda: [r_ok],
        connect_fn=lambda rd: rd.createConnection(),
        coordinator_factory=lambda: VoHiveServiceCoordinator(runner=fake_runner_fail_start, sleep_fn=lambda _: None),
        lock_factory=lambda: OperationLock(str(tmp_path / "fail.lock")),
    )
    assert rc_fail == int(ExitCode.SERVICE_ERROR)
    payload_fail = json.loads(capsys.readouterr().out)
    assert payload_fail["service_restored"] is False
    assert payload_fail["status"] == "service_restore_failed"
    assert "vohive2.service" in payload_fail["service_restore_error"]


def test_unreliable_systemd_states_abort_prepare_and_restore_none():
    for rc_val, state_str in [(3, "failed"), (3, "activating"), (3, "deactivating"), (4, "unknown"), (1, "unknown")]:
        mutated = []

        def fake_runner(cmd, timeout=10.0, _rc=rc_val, _st=state_str):
            if cmd[:2] == ["systemctl", "is-active"]:
                if cmd[2] == "vohive2.service":
                    return (_rc, _st, "")
                return (3, "inactive", "")
            mutated.append(cmd)
            return (0, "", "")

        coord = VoHiveServiceCoordinator(runner=fake_runner, sleep_fn=lambda _: None)
        with pytest.raises(ServiceCoordinationError):
            coord.prepare_for_pcsc()
        assert mutated == []
        restored, err = coord.restore()
        assert restored is None
        assert err is None


def test_original_error_not_overwritten_when_restore_fails(tmp_path, capsys):
    state = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    def fake_runner_fail_restore(cmd, timeout=10.0):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            if cmd[2] == "vohive2.service":
                return (1, "", "vohive2 start refused")
            state[cmd[2]] = True
            return (0, "", "")
        return (0, "", "")

    r = MockReader("Mock Reader", lambda: MockSmartCardConnection(truncate_fetch=True))
    rc = cli_main(
        ["--manage-vohive2", "--json"],
        platform_name="linux",
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        coordinator_factory=lambda: VoHiveServiceCoordinator(runner=fake_runner_fail_restore, sleep_fn=lambda _: None),
        lock_factory=lambda: OperationLock(str(tmp_path / "origerr.lock")),
        sleep_fn=lambda _: None,
    )
    assert rc == int(ExitCode.PROTOCOL_ERROR)
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "protocol_error"
    assert "truncated" in payload["error"].lower() or "fetch" in payload["error"].lower()
    assert payload["service_restored"] is False
    assert "vohive2.service" in payload["service_restore_error"]
    assert any("Service restore also failed" in w for w in payload["warnings"])


def test_cli_mid_workflow_interrupt_preserves_action_record(tmp_path, capsys):
    state = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    def fake_runner_ok(cmd, timeout=10.0):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            state[cmd[2]] = True
            return (0, "", "")
        return (0, "", "")

    class InterruptConn(MockSmartCardConnection):
        def transmit(self, apdu):
            if (apdu[0], apdu[1]) == (0x80, 0xF2):
                raise KeyboardInterrupt("mid-switch SIGINT")
            return super().transmit(apdu)

    r = MockReader("Mock Reader", lambda: InterruptConn(initial_imsi="204040000000001"))
    rc = cli_main(
        ["--manage-vohive2", "--json"],
        platform_name="linux",
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        coordinator_factory=lambda: VoHiveServiceCoordinator(runner=fake_runner_ok, sleep_fn=lambda _: None),
        lock_factory=lambda: OperationLock(str(tmp_path / "midint.lock")),
        sleep_fn=lambda _: None,
    )
    assert rc == int(ExitCode.INTERRUPTED)
    payload = json.loads(capsys.readouterr().out)
    assert payload["action_performed"] is True
    assert payload["initial_imsi"] == "20404**********"
    assert payload["reader"] == "Mock Reader"
    assert payload["final_imsi"] is None
    assert payload["final_state"] == "unknown"
    assert payload["service_restored"] is True


def test_operation_lock_covers_inspect_dry_run_and_rejects_symlink(tmp_path, capsys):
    lock_path = str(tmp_path / "ro_lock.lock")
    holder = OperationLock(lock_path)
    holder.acquire()
    try:
        r = MockReader("Mock Reader", lambda: MockSmartCardConnection())
        for flag in ("--inspect", "--dry-run"):
            rc = cli_main(
                [flag, "--json"],
                get_readers_fn=lambda: [r],
                connect_fn=lambda rd: rd.createConnection(),
                lock_factory=lambda: OperationLock(lock_path),
            )
            assert rc == int(ExitCode.SERVICE_ERROR)
            assert json.loads(capsys.readouterr().out)["status"] == "lock_conflict"
    finally:
        holder.release()

    target = tmp_path / "real.lock"
    target.write_text("", encoding="utf-8")
    link = tmp_path / "sym.lock"
    link.symlink_to(target)
    with pytest.raises(ServiceCoordinationError, match="symlink"):
        OperationLock(str(link)).acquire()
