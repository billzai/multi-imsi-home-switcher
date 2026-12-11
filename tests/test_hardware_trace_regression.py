"""Hybrid simulated regression test replaying redacted DITO proactive frames.

Clearly distinguishes real redacted hardware captures from synthetic test elements:
- Redacted real hardware captures: USIM_AID, EF_DIR record structure, the five 0xD0
  proactive frames (SET UP MENU, SET UP EVENT LIST, POLL INTERVAL, PROVIDE LOCAL INFO,
  REFRESH), and Location Info TLV bytes (`930715F56600010001`).
- Synthetic / simulated elements: IMSI (`204040000000001` -> `515660000000001`),
  ICCID (`89636600000000000001`), EF_AD (`00000002`), FCP SELECT stub (`62028200`),
  and simplified state machine logic inside `HardwareTraceReplayConnection`.
"""

from mock_scard import encode_iccid, encode_imsi
from multi_imsi_switcher.carriers import lookup_carrier
from multi_imsi_switcher.exit_codes import ExitCode
from multi_imsi_switcher.protocol import execute_workflow


class HardwareTraceReplayConnection:
    """Hybrid simulator replaying real redacted D0 proactive frames with synthetic card files."""

    # Real redacted USIM AID observed in EF_DIR on DITO eSIM
    USIM_AID = bytes.fromhex("A0000000871002FF86FFFF89FFFFFFFF")

    # Captured redacted proactive frames from DITO eSIM:
    FRAME_SETUP_MENU = list(
        bytes.fromhex(
            "D032810301250082028182850F80005500530049004D53615E9475288F0A014361726420496E666F8F0AF14C504165204D656E75"
        )
    )
    FRAME_SETUP_EVENT_LIST = list(bytes.fromhex("D00E810301050082028182190303090A"))
    FRAME_POLL_INTERVAL = list(bytes.fromhex("D00D81030103008202818204020110"))
    FRAME_PROVIDE_LOCAL_INFO = list(bytes.fromhex("D009810301260082028182"))
    FRAME_REFRESH = list(bytes.fromhex("D009810301010382028182"))

    def __init__(self) -> None:
        # Synthetic IMSI / ICCID (privacy-safe test values, not captured user identifiers)
        self.imsi = "204040000000001"
        self.iccid = "89636600000000000001"
        self.selected = None
        self.pending_resp: list[int] = []
        self.proactive_queue: list[list[int]] = []
        self.nosvc_sent = False
        self.status_polls = 0
        self.disconnected = False

    def disconnect(self) -> None:
        self.disconnected = True

    def _next_sw(self) -> tuple[int, int]:
        if self.proactive_queue:
            return 0x91, len(self.proactive_queue[0])
        return 0x90, 0x00

    def transmit(self, apdu: list[int]):
        cla, ins, p1, p2 = apdu[0], apdu[1], apdu[2], apdu[3]
        if (cla, ins) == (0x00, 0xC0):
            resp = self.pending_resp[: apdu[4]]
            self.pending_resp = []
            sw1, sw2 = self._next_sw()
            return resp, sw1, sw2
        if (cla, ins) == (0x00, 0xA4):
            if p1 == 0x00 and p2 == 0x04:
                self.selected = (apdu[5], apdu[6])
                self.pending_resp = [0x62, 0x02, 0x82, 0x00]
                return [], 0x61, 0x04
            if p1 == 0x04 and p2 == 0x04 and bytes(apdu[5:]) == self.USIM_AID:
                self.selected = "USIM"
                self.pending_resp = [0x62, 0x02, 0x82, 0x00]
                return [], 0x61, 0x04
            return [], 0x6A, 0x82
        if (cla, ins) == (0x00, 0xB2):
            if p1 == 1:
                rec = list(bytes.fromhex("611D4F10A0000000871002FF86FFFF89FFFFFFFF5009556E6976657253494DFF"))
                if apdu[4] == 0x00:
                    return [], 0x6C, len(rec)
                return rec[: apdu[4]], 0x90, 0x00
            return [], 0x6A, 0x83
        if (cla, ins) == (0x00, 0xB0):
            if self.selected == (0x2F, 0xE2):
                return encode_iccid(self.iccid)[: apdu[4]], 0x90, 0x00
            if self.selected == (0x6F, 0x07):
                return encode_imsi(self.imsi), 0x90, 0x00
            if self.selected == (0x6F, 0xAD):
                return [0x00, 0x00, 0x00, 0x02][: apdu[4]], 0x90, 0x00
            return [], 0x69, 0x86
        if (cla, ins) == (0x80, 0x10):
            # Replays real compat TERMINAL PROFILE proactive sequence
            self.proactive_queue.extend(
                [self.FRAME_SETUP_MENU, self.FRAME_SETUP_EVENT_LIST, self.FRAME_POLL_INTERVAL]
            )
            sw1, sw2 = self._next_sw()
            return [], sw1, sw2
        if (cla, ins) == (0x80, 0x12):
            return self.proactive_queue.pop(0), 0x90, 0x00
        if (cla, ins) == (0x80, 0x14):
            payload = apdu[5:]
            cmd_type = payload[3]
            res_code = payload[11]
            if cmd_type == 0x26 and res_code == 0x00 and bytes.fromhex("930715F56600010001") in bytes(payload):
                if self.status_polls == 1:
                    self.proactive_queue.append(self.FRAME_REFRESH)
            elif cmd_type == 0x01 and res_code == 0x00:
                self.imsi = "515660000000001"
            sw1, sw2 = self._next_sw()
            return [], sw1, sw2
        if (cla, ins) == (0x80, 0xC2):
            self.nosvc_sent = True
            return [], 0x90, 0x00
        if (cla, ins) == (0x80, 0xF2):
            self.status_polls += 1
            if self.nosvc_sent:
                self.proactive_queue.append(self.FRAME_PROVIDE_LOCAL_INFO)
            sw1, sw2 = self._next_sw()
            return [], sw1, sw2
        return [], 0x6D, 0x00


def test_dito_hardware_trace_replay_compat_regression():
    conn = HardwareTraceReplayConnection()
    res = execute_workflow(
        conn=conn,
        reader_name="Alcor Link AK9563 00 00",
        carrier=lookup_carrier("515", "66"),
        version="0.2.0",
        mode="switch",
        terminal_profile_mode="compat",
        sleep_fn=lambda _: None,
    )
    assert res.exit_code == ExitCode.SUCCESS
    assert res.status == "success"
    assert res.final_state == "verified"
    assert res.imsi_verified is True
    assert res.refresh_seen is True
    assert res.poll_interval_raw == [0x01, 0x10]
    assert conn.disconnected is True
    # Warnings should transparently disclose auxiliary events (0x09, 0x0A) and SET UP MENU in compat mode
    assert any("0x09,0x0A" in w for w in res.warnings)
    assert any("SET UP MENU" in w for w in res.warnings)
