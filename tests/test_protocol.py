"""Protocol workflow, ETSI TS 102 223 Terminal Profile, card mismatch, MNC ambiguity, and error tests."""

from mock_scard import MockSmartCardConnection
from multi_imsi_switcher.carriers import lookup_carrier
from multi_imsi_switcher.exit_codes import ExitCode
from multi_imsi_switcher.protocol import (
    COMPAT_TERMINAL_PROFILE,
    PROFILE_VERIFICATION,
    SCOPED_TERMINAL_PROFILE,
    execute_workflow,
)


def test_successful_dito_switch_compat_and_scoped_with_allow_unverified():
    for tp_mode, allow_unv in [("compat", False), ("scoped", True)]:
        conn = MockSmartCardConnection(
            initial_imsi="204040000000001",
            target_after_switch="515660000000001",
            iccid="89636600000000000001",
            ef_ad_mnc_length=2,
        )
        res = execute_workflow(
            conn=conn,
            reader_name="Mock Reader",
            carrier=lookup_carrier("515", "66"),
            version="0.2.0",
            mode="switch",
            allow_unverified=allow_unv,
            terminal_profile_mode=tp_mode,
            sleep_fn=lambda _: None,
        )
        assert res.exit_code == ExitCode.SUCCESS
        assert res.status == "success"
        assert res.final_state == "verified"
        assert res.action_performed is True
        assert res.imsi_verified is True
        assert res.card_match is True
        assert res.plmn_match_confidence == "confirmed_by_ef_ad"
        assert res.refresh_seen is True
        assert conn.disconnected_called is True


def test_scoped_profile_blocked_without_allow_unverified():
    assert PROFILE_VERIFICATION["compat"] is True
    assert PROFILE_VERIFICATION["scoped"] is False
    conn = MockSmartCardConnection(initial_imsi="204040000000001")
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        allow_unverified=False,
        terminal_profile_mode="scoped",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.USAGE_ERROR
    assert res.status == "unverified_profile_blocked"
    assert res.action_performed is False
    assert res.final_imsi is None
    assert all(apdu[0] == 0x00 for apdu in conn.tx_log)


def test_wrong_card_iccid_or_imsi_blocked_for_dito():
    # Non-DITO ICCID inserted while targeting 515-66
    conn_bad_iccid = MockSmartCardConnection(
        initial_imsi="204040000000001",
        iccid="89492100000000000001",
    )
    res1 = execute_workflow(
        conn=conn_bad_iccid,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res1.exit_code == ExitCode.USAGE_ERROR
    assert res1.status == "card_mismatch"
    assert res1.card_match is False
    assert res1.card_match_reason == "iccid_prefix_mismatch"
    assert res1.final_imsi is None
    assert all(apdu[0] == 0x00 for apdu in conn_bad_iccid.tx_log)

    # Non-DITO IMSI inserted even if ICCID prefix matched
    conn_bad_imsi = MockSmartCardConnection(
        initial_imsi="262030000000001",
        iccid="89636600000000000001",
    )
    res2 = execute_workflow(
        conn=conn_bad_imsi,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res2.exit_code == ExitCode.USAGE_ERROR
    assert res2.status == "card_mismatch"
    assert res2.card_match_reason == "imsi_plmn_mismatch"


def test_already_home_is_idempotent_and_sends_no_stk():
    conn = MockSmartCardConnection(initial_imsi="515660000000001", iccid="89636600000000000001", ef_ad_mnc_length=2)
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
    assert res.final_state == "already_home"
    assert res.action_performed is False
    assert res.final_imsi is None
    assert res.imsi_verified is True
    assert all(apdu[0] == 0x00 for apdu in conn.tx_log)


def test_mnc_2_vs_3_digit_ambiguity_and_mismatch():
    # EF_AD reports 3-digit MNC, while target is 2-digit 515-66 -> must reject verification
    conn_mismatch = MockSmartCardConnection(
        initial_imsi="204040000000001",
        target_after_switch="515660000000001",
        ef_ad_mnc_length=3,
    )
    res_mismatch = execute_workflow(
        conn=conn_mismatch,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res_mismatch.exit_code == ExitCode.WRONG_TARGET_PLMN
    assert res_mismatch.plmn_match_confidence == "mnc_length_mismatch"
    assert res_mismatch.imsi_verified is False

    # Missing EF_AD -> prefix_matched only (must NOT claim verified HOME / imsi_verified=True)
    conn_no_ad = MockSmartCardConnection(
        initial_imsi="204040000000001",
        target_after_switch="515660000000001",
        ef_ad_mnc_length=None,
    )
    res_no_ad = execute_workflow(
        conn=conn_no_ad,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res_no_ad.exit_code == ExitCode.SUCCESS
    assert res_no_ad.status == "prefix_matched"
    assert res_no_ad.final_state == "prefix_matched"
    assert res_no_ad.action_performed is True
    assert res_no_ad.imsi_verified is False
    assert res_no_ad.final_imsi == "515660000000001"
    assert res_no_ad.plmn_match_confidence == "prefix_only_ambiguous"
    assert any("EF_AD MNC length unavailable" in w for w in res_no_ad.warnings)


def test_inspect_and_prefix_matched_idempotency():
    # inspect with verified EF_AD HOME -> inspect_already_home + imsi_verified=True + not_attempted
    conn_home = MockSmartCardConnection(initial_imsi="515660000000001", ef_ad_mnc_length=2)
    res_home = execute_workflow(
        conn=conn_home, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", mode="inspect"
    )
    assert res_home.exit_code == ExitCode.SUCCESS
    assert res_home.status == "inspect_already_home"
    assert res_home.final_state == "not_attempted"
    assert res_home.action_performed is False
    assert res_home.final_imsi is None
    assert res_home.imsi_verified is True

    # inspect without EF_AD -> inspect_prefix_matched + imsi_verified=False
    conn_no_ad = MockSmartCardConnection(initial_imsi="515660000000001", ef_ad_mnc_length=None)
    res_insp_no_ad = execute_workflow(
        conn=conn_no_ad, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", mode="inspect"
    )
    assert res_insp_no_ad.exit_code == ExitCode.SUCCESS
    assert res_insp_no_ad.status == "inspect_prefix_matched"
    assert res_insp_no_ad.final_state == "not_attempted"
    assert res_insp_no_ad.imsi_verified is False
    assert res_insp_no_ad.plmn_match_confidence == "prefix_only_ambiguous"

    # switch when already prefix-matched without EF_AD -> idempotent skip (no STK APDUs), status=prefix_matched
    conn_sw_no_ad = MockSmartCardConnection(initial_imsi="515660000000001", ef_ad_mnc_length=None)
    res_sw_no_ad = execute_workflow(
        conn=conn_sw_no_ad, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", mode="switch"
    )
    assert res_sw_no_ad.exit_code == ExitCode.SUCCESS
    assert res_sw_no_ad.status == "prefix_matched"
    assert res_sw_no_ad.final_state == "prefix_matched"
    assert res_sw_no_ad.action_performed is False
    assert res_sw_no_ad.imsi_verified is False
    assert all(apdu[0] == 0x00 for apdu in conn_sw_no_ad.tx_log)


def test_imsi_unchanged_and_wrong_target_plmn_exit_codes():
    conn1 = MockSmartCardConnection(initial_imsi="204040000000001", switch_on_refresh=False)
    res1 = execute_workflow(
        conn=conn1,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res1.exit_code == ExitCode.IMSI_UNCHANGED
    assert res1.final_state == "unchanged"
    assert res1.final_imsi == "204040000000001"
    assert res1.imsi_verified is False

    conn2 = MockSmartCardConnection(initial_imsi="204040000000001", target_after_switch="262030000000001")
    res2 = execute_workflow(
        conn=conn2,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res2.exit_code == ExitCode.WRONG_TARGET_PLMN
    assert res2.final_state == "wrong_target_plmn"
    assert res2.imsi_verified is False


def test_honest_proactive_command_semantics():
    # Unknown command (0x13) -> 0x30
    conn_unk = MockSmartCardConnection(initial_imsi="204040000000001", send_unknown_cmd=True, switch_on_refresh=False)
    res_unk = execute_workflow(
        conn=conn_unk, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", sleep_fn=lambda _: None
    )
    assert (0x13, 0x30) in conn_unk.tr_results
    assert any("0x13" in c for c in res_unk.unsupported_commands)

    # TIMER MANAGEMENT (0x27) -> 0x30 (no fake success)
    conn_tmr = MockSmartCardConnection(initial_imsi="204040000000001", send_timer_mgmt=True, switch_on_refresh=False)
    res_tmr = execute_workflow(
        conn=conn_tmr, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", sleep_fn=lambda _: None
    )
    assert (0x27, 0x30) in conn_tmr.tr_results
    assert any("0x27" in c for c in res_tmr.unsupported_commands)

    # PROVIDE LOCAL INFO (IMEI qual=0x01) -> 0x30 (no fabricated IMEI)
    conn_imei = MockSmartCardConnection(initial_imsi="204040000000001", send_pli_imei=True, switch_on_refresh=False)
    res_imei = execute_workflow(
        conn=conn_imei, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", sleep_fn=lambda _: None
    )
    assert (0x26, 0x30) in conn_imei.tr_results
    assert "0x26:qual=0x01" in res_imei.unsupported_commands

    # POLLING OFF (0x04) -> stops subsequent STATUS polls
    conn_poff = MockSmartCardConnection(initial_imsi="204040000000001", send_polling_off=True, switch_on_refresh=False)
    res_poff = execute_workflow(
        conn=conn_poff, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", sleep_fn=lambda _: None
    )
    assert res_poff.polling_disabled is True
    assert not any(apdu[:2] == [0x80, 0xF2] for apdu in conn_poff.tx_log)

    # REFRESH qual=0x04 (UICC Reset, unimplemented) -> 0x30
    conn_rst = MockSmartCardConnection(initial_imsi="204040000000001", send_uicc_reset_refresh=True)
    res_rst = execute_workflow(
        conn=conn_rst, reader_name="Mock", carrier=lookup_carrier("515", "66"), version="0.2.0", sleep_fn=lambda _: None
    )
    assert (0x01, 0x30) in conn_rst.tr_results
    assert res_rst.refresh_seen is False


def test_errors_leave_final_imsi_none_and_state_unknown():
    for conn in [
        MockSmartCardConnection(initial_imsi="204040000000001", truncate_fetch=True),
        MockSmartCardConnection(initial_imsi="204040000000001", force_6c_on_apdu=True),
        MockSmartCardConnection(initial_imsi="204040000000001", infinite_61=True),
        MockSmartCardConnection(initial_imsi="204040000000001", disconnect_on_status=True),
    ]:
        res = execute_workflow(
            conn=conn,
            reader_name="Mock Reader",
            carrier=lookup_carrier("515", "66"),
            version="0.2.0",
            mode="switch",
            sleep_fn=lambda _: None,
        )
        assert res.exit_code in (ExitCode.PROTOCOL_ERROR, ExitCode.READER_ERROR)
        assert res.final_imsi is None
        assert res.final_state == "unknown"
        assert res.imsi_verified is False


def test_cooperative_timeout_enforced():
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
    assert res.final_imsi is None
    assert res.final_state == "unknown"
    assert "timeout" in (res.error or "").lower()


def test_etsi_ts_102_223_scoped_terminal_profile_bits():
    assert len(SCOPED_TERMINAL_PROFILE) == 20
    assert len(COMPAT_TERMINAL_PROFILE) == 20
    # Byte 1: Profile download (0x01) only; no SMS-PP/CB/MenuSel/TimerExp/CallCtrl
    assert SCOPED_TERMINAL_PROFILE[0] == 0x01
    # Byte 2: Command result (0x01) only
    assert SCOPED_TERMINAL_PROFILE[1] == 0x01
    # Byte 3: MORE TIME (0x08) | POLL INTERVAL (0x20) | POLLING OFF (0x40) | REFRESH (0x80) = 0xE8
    assert SCOPED_TERMINAL_PROFILE[2] == 0xE8
    # Byte 4: PROVIDE LOCAL INFORMATION MCC/MNC/LAC/CellID & IMEI (0x40)
    assert SCOPED_TERMINAL_PROFILE[3] == 0x40
    # Byte 5: SET UP EVENT LIST (0x01) | Event Location status (0x10) = 0x11
    assert SCOPED_TERMINAL_PROFILE[4] == 0x11
    # Bytes 6-20: all 0x00
    assert all(b == 0x00 for b in SCOPED_TERMINAL_PROFILE[5:])


def test_keyboard_interrupt_preserves_workflow_record():
    class InterruptOnStatusConn(MockSmartCardConnection):
        def transmit(self, apdu):
            if (apdu[0], apdu[1]) == (0x80, 0x10):
                self._pending_proactive.append([0xD0, 0x0D, 0x81, 0x03, 0x01, 0x03, 0x00, 0x82, 0x02, 0x81, 0x82, 0x04, 0x02, 0x01, 0x10])
                sw1, sw2 = self._next_sw()
                self.terminal_profile_bytes = list(apdu[5:])
                return [], sw1, sw2
            if (apdu[0], apdu[1]) == (0x80, 0xF2):
                raise KeyboardInterrupt("Ctrl+C during STATUS poll")
            return super().transmit(apdu)

    conn = InterruptOnStatusConn(initial_imsi="204040000000001", iccid="89636600000000000001")
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.INTERRUPTED
    assert res.status == "interrupted"
    assert res.action_performed is True
    assert res.initial_imsi == "204040000000001"
    assert res.iccid == "89636600000000000001"
    assert res.reader == "Mock Reader"
    assert res.final_imsi is None
    assert res.final_state == "unknown"
    assert res.imsi_verified is False
    assert any("POLL INTERVAL" in w for w in res.warnings)
    assert conn.disconnected_called is True


def test_refresh_05_06_rejected_and_poll_interval_warns():
    class Refresh0506AndPollConn(MockSmartCardConnection):
        def _queue_initial_proactive(self):
            self._pending_proactive.extend(
                [
                    [0xD0, 0x0D, 0x81, 0x03, 0x01, 0x03, 0x00, 0x82, 0x02, 0x81, 0x82, 0x04, 0x02, 0x01, 0x10],
                    [0xD0, 0x09, 0x81, 0x03, 0x01, 0x01, 0x05, 0x82, 0x02, 0x81, 0x82],
                    [0xD0, 0x09, 0x81, 0x03, 0x01, 0x01, 0x06, 0x82, 0x02, 0x81, 0x82],
                ]
            )

    conn = Refresh0506AndPollConn(initial_imsi="204040000000001", switch_on_refresh=False)
    res = execute_workflow(
        conn=conn,
        reader_name="Mock Reader",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        sleep_fn=lambda _: None,
    )
    assert (0x03, 0x00) in conn.tr_results
    assert (0x01, 0x30) in conn.tr_results
    assert "0x01:qual=0x05" in res.unsupported_commands
    assert "0x01:qual=0x06" in res.unsupported_commands
    assert res.refresh_seen is False
    assert any("POLL INTERVAL" in w for w in res.warnings)
