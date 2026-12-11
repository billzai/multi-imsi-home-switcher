"""Protocol workflow, exit code, unknown command rejection, and error tests."""

from mock_scard import MockSmartCardConnection
from multi_imsi_switcher.carriers import lookup_carrier
from multi_imsi_switcher.exit_codes import ExitCode
from multi_imsi_switcher.protocol import (
    SCOPED_TERMINAL_PROFILE,
    execute_workflow,
)


def test_successful_dito_switch():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", target_after_switch="515660000000001")
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.SUCCESS
    assert res.status == "success"
    assert res.imsi_verified is True
    assert res.refresh_seen is True
    assert conn.disconnected_called is True


def test_already_home_is_idempotent_and_sends_no_stk():
    conn = MockSmartCardConnection(initial_imsi="515660000000001")
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.SUCCESS
    assert res.status == "already_home"
    assert res.imsi_verified is True
    # Ensure no TERMINAL PROFILE / ENVELOPE / STATUS was sent
    assert all(apdu[0] == 0x00 for apdu in conn.tx_log)


def test_imsi_unchanged_returns_failure_exit_code():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", switch_on_refresh=False)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.IMSI_UNCHANGED
    assert res.status == "unchanged"
    assert res.imsi_verified is False


def test_wrong_target_plmn_returns_failure_exit_code():
    conn = MockSmartCardConnection(
        initial_imsi="204040000000001",
        target_after_switch="262030000000001",  # switched to wrong roaming PLMN
    )
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.WRONG_TARGET_PLMN
    assert res.status == "wrong_target_plmn"
    assert res.imsi_verified is False


def test_unknown_stk_command_replied_with_beyond_capabilities_0x30():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", send_unknown_cmd=True, switch_on_refresh=False)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert (0x13, 0x30) in conn.tr_results
    assert any("0x13" in cmd for cmd in res.unsupported_commands)


def test_truncated_fetch_tlv_aborts_with_protocol_error():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", truncate_fetch=True)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.PROTOCOL_ERROR
    assert res.status == "protocol_error"


def test_6cxx_not_retried_on_non_case2_apdu():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", force_6c_on_apdu=True)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.PROTOCOL_ERROR


def test_infinite_61xx_aborts_cleanly():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", infinite_61=True)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.PROTOCOL_ERROR


def test_reader_disconnect_returns_reader_error():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", disconnect_on_status=True)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.READER_ERROR
    assert res.status == "reader_error"


def test_timeout_enforced():
    conn = MockSmartCardConnection(initial_imsi="204040000000001", sleep_on_status=0.05)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        timeout_seconds=0.02,
        sleep_fn=lambda s: __import__("time").sleep(s),
    )
    assert res.exit_code == ExitCode.PROTOCOL_ERROR
    assert "timeout" in (res.error or "").lower()


def test_scoped_terminal_profile_consistency():
    assert len(SCOPED_TERMINAL_PROFILE) == 20
    # Must not claim SMS-PP (0x02/0x10), Cell Broadcast (0x04), Call Control (0x80) in byte 1
    assert (SCOPED_TERMINAL_PROFILE[0] & 0xD6) == 0
    # Must claim Profile Download (0x01), Menu selection (0x08), Timer expiration (0x20)
    assert (SCOPED_TERMINAL_PROFILE[0] & 0x29) == 0x29
    # Must claim Location Status event (0x01) in byte 6 and Access Tech (0x03) in byte 17
    assert (SCOPED_TERMINAL_PROFILE[5] & 0x01) == 0x01
    assert SCOPED_TERMINAL_PROFILE[16] == 0x03
