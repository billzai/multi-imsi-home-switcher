"""CLI flags, multi-reader safety, JSON masking, and service coordinator tests."""

import json

import pytest

from mock_scard import MockReader, MockSmartCardConnection
from multi_imsi_switcher.cli import main as cli_main
from multi_imsi_switcher.exit_codes import ExitCode
from multi_imsi_switcher.service_coordinator import VoHiveServiceCoordinator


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


def test_negative_reader_index_rejected():
    with pytest.raises(SystemExit) as exc:
        cli_main(["--reader-index", "-1"], get_readers_fn=lambda: [])
    assert exc.value.code == 2


def test_reader_name_selection_and_masked_json_output(capsys):
    r1 = MockReader("Generic Reader A", lambda: MockSmartCardConnection(initial_imsi="204040000000001"))
    r2 = MockReader("Alcor Link AK9563 00 00", lambda: MockSmartCardConnection(initial_imsi="204040000000001"))
    rc = cli_main(
        ["--reader-name", "AK9563", "--json"],
        get_readers_fn=lambda: [r1, r2],
        connect_fn=lambda r: r.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["reader"] == "Alcor Link AK9563 00 00"
    assert payload["initial_imsi"] == "20404**********"
    assert payload["final_imsi"] == "51566**********"
    assert payload["imsi_verified"] is True
    assert payload["vowifi_registered"] is None
    assert payload["status"] == "success"


def test_unverified_carrier_requires_flag_for_switch_but_allows_inspect(capsys):
    r = MockReader("Mock Reader", lambda: MockSmartCardConnection(initial_imsi="204040000000001"))
    rc_blocked = cli_main(
        ["--mcc", "515", "--mnc", "03", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc_blocked == int(ExitCode.USAGE_ERROR)
    blocked_payload = json.loads(capsys.readouterr().out)
    assert blocked_payload["status"] == "usage_error"

    rc_inspect = cli_main(
        ["--mcc", "515", "--mnc", "03", "--inspect", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc_inspect == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["carrier_verified"] is False
    assert payload["mode"] == "inspect"

    rc_allowed = cli_main(
        ["--mcc", "515", "--mnc", "03", "--allow-unverified", "--dry-run", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc_allowed == 0
    allowed_payload = json.loads(capsys.readouterr().out)
    assert allowed_payload["status"] == "dry_run_ready"


def test_dry_run_makes_no_stk_calls(capsys):
    conn = MockSmartCardConnection(initial_imsi="204040000000001")
    r = MockReader("Mock Reader", lambda: conn)
    rc = cli_main(
        ["--dry-run", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=lambda rd: rd.createConnection(),
        sleep_fn=lambda _: None,
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry_run_ready"
    assert all(apdu[0] == 0x00 for apdu in conn.tx_log)


def test_service_coordinator_restores_vohive2_and_stops_retriggered_pcscd(tmp_path):
    state = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}
    calls: list[list[str]] = []

    def fake_runner(cmd):
        calls.append(cmd)
        if cmd[:2] == ["systemctl", "is-active"]:
            unit = cmd[2]
            return (0, "active", "") if state[unit] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            unit = cmd[2]
            state[unit] = True
            if unit == "vohive2.service":
                # Simulate Wants=pcscd.service re-triggering pcscd
                state["pcscd.service"] = True
            return (0, "", "")
        return (1, "", "unexpected")

    lock_file = str(tmp_path / "test.lock")
    coord = VoHiveServiceCoordinator(runner=fake_runner, sleep_fn=lambda _: None, lock_path=lock_file)
    coord.prepare_for_pcsc()
    assert state["vohive2.service"] is False
    assert state["pcscd.service"] is True

    restored = coord.restore()
    assert restored is True
    assert state["vohive2.service"] is True
    assert state["pcscd.service"] is False


def test_cli_with_manage_vohive2_restores_on_interrupt(tmp_path, capsys):
    state = {"vohive2.service": True, "pcscd.service": False, "pcscd.socket": True}

    def fake_runner(cmd):
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0, "active", "") if state[cmd[2]] else (3, "inactive", "")
        if cmd[:2] == ["systemctl", "stop"]:
            state[cmd[2]] = False
            return (0, "", "")
        if cmd[:2] == ["systemctl", "start"]:
            state[cmd[2]] = True
            return (0, "", "")
        return (0, "", "")

    def interrupt_connect(_reader):
        raise KeyboardInterrupt()

    r = MockReader("Mock Reader", lambda: MockSmartCardConnection())
    rc = cli_main(
        ["--manage-vohive2", "--json"],
        get_readers_fn=lambda: [r],
        connect_fn=interrupt_connect,
        coordinator_factory=lambda: VoHiveServiceCoordinator(
            runner=fake_runner, sleep_fn=lambda _: None, lock_path=str(tmp_path / "int.lock")
        ),
    )
    assert rc == int(ExitCode.INTERRUPTED)
    assert state["vohive2.service"] is True
    assert state["pcscd.service"] is False
    payload = json.loads(capsys.readouterr().out)
    assert payload["service_restored"] is True
