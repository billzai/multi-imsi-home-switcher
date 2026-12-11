"""Pure in-memory Mock PC/SC reader and Multi-IMSI card simulator for tests."""


def encode_imsi(imsi: str) -> list[int]:
    """Encode 15-digit IMSI string to 3GPP TS 31.102 EF_IMSI binary (9 bytes)."""
    assert len(imsi) == 15 and imsi.isdigit()
    # Odd length indicator (0x08 | 0x01 = 0x09) + first digit in high nibble
    b0 = (int(imsi[0]) << 4) | 0x09
    out = [0x08, b0]
    for i in range(1, 15, 2):
        lo = int(imsi[i])
        hi = int(imsi[i + 1])
        out.append((hi << 4) | lo)
    return out


class MockReader:
    def __init__(self, name: str, conn_factory):
        self._name = name
        self._conn_factory = conn_factory

    def __str__(self) -> str:
        return self._name

    def createConnection(self):
        return self._conn_factory()


class MockSmartCardConnection:
    """Simulates a USIM + Multi-IMSI STK Applet without touching hardware."""

    USIM_AID = [0xA0, 0x00, 0x00, 0x00, 0x87, 0x10, 0x02, 0xFF, 0x86, 0xFF, 0xFF, 0x89, 0xFF, 0xFF, 0xFF, 0xFF]

    def __init__(
        self,
        initial_imsi: str = "204040000000001",
        target_after_switch: str = "515660000000001",
        switch_on_refresh: bool = True,
        send_unknown_cmd: bool = False,
        truncate_fetch: bool = False,
        disconnect_on_status: bool = False,
        infinite_61: bool = False,
        force_6c_on_apdu: bool = False,
        sleep_on_status: float = 0.0,
    ) -> None:
        self.imsi = initial_imsi
        self.target_after_switch = target_after_switch
        self.switch_on_refresh = switch_on_refresh
        self.send_unknown_cmd = send_unknown_cmd
        self.truncate_fetch = truncate_fetch
        self.disconnect_on_status = disconnect_on_status
        self.infinite_61 = infinite_61
        self.force_6c_on_apdu = force_6c_on_apdu
        self.sleep_on_status = sleep_on_status

        self.connected = True
        self.disconnected_called = False
        self.tx_log: list[list[int]] = []
        self.tr_results: list[tuple[int, int]] = []  # (cmd_type, result_code)

        self._selected = None
        self._pending_resp: list[int] = []
        self._pending_proactive: list[list[int]] = []
        self._nosvc_received = False

    def disconnect(self) -> None:
        self.connected = False
        self.disconnected_called = True

    def _queue_initial_proactive(self) -> None:
        if self.send_unknown_cmd:
            # 0x13 = SEND SHORT MESSAGE (unimplemented)
            self._pending_proactive.append([0xD0, 0x09, 0x81, 0x03, 0x01, 0x13, 0x00, 0x82, 0x02, 0x81, 0x82])
            return
        # SET UP MENU -> SET UP EVENT LIST -> POLL INTERVAL
        self._pending_proactive.append(
            [0xD0, 0x15, 0x81, 0x03, 0x01, 0x25, 0x00, 0x82, 0x02, 0x81, 0x82, 0x8F, 0x0A, 0x01, 0x43, 0x61, 0x72, 0x64, 0x20, 0x49, 0x6E, 0x66, 0x6F]
        )
        self._pending_proactive.append([0xD0, 0x0E, 0x81, 0x03, 0x01, 0x05, 0x00, 0x82, 0x02, 0x81, 0x82, 0x19, 0x03, 0x03, 0x09, 0x0A])
        self._pending_proactive.append([0xD0, 0x0D, 0x81, 0x03, 0x01, 0x03, 0x00, 0x82, 0x02, 0x81, 0x82, 0x04, 0x02, 0x01, 0x10])

    def _next_sw(self) -> tuple[int, int]:
        if self._pending_proactive:
            return 0x91, len(self._pending_proactive[0])
        return 0x90, 0x00

    def transmit(self, apdu: list[int]):
        self.tx_log.append(list(apdu))
        if not self.connected:
            raise RuntimeError("Reader disconnected")

        cla, ins, p1, p2 = apdu[0], apdu[1], apdu[2], apdu[3]

        if self.infinite_61 and (cla, ins) == (0x00, 0xA4):
            return [], 0x61, 0x04
        if self.infinite_61 and (cla, ins) == (0x00, 0xC0):
            return [0x00, 0x00, 0x00, 0x00], 0x61, 0x04

        if (cla, ins) == (0x00, 0xC0):  # GET RESPONSE
            resp = self._pending_resp[: apdu[4]]
            self._pending_resp = []
            sw1, sw2 = self._next_sw()
            return resp, sw1, sw2

        if (cla, ins) == (0x00, 0xA4):  # SELECT
            if p1 == 0x00 and p2 == 0x04:
                fid = (apdu[5], apdu[6])
                self._selected = fid
                self._pending_resp = [0x62, 0x02, 0x82, 0x00]
                return [], 0x61, 0x04
            if p1 == 0x04 and p2 == 0x04 and apdu[5:] == self.USIM_AID:
                self._selected = "USIM"
                self._pending_resp = [0x62, 0x02, 0x82, 0x00]
                return [], 0x61, 0x04
            return [], 0x6A, 0x82

        if (cla, ins) == (0x00, 0xB2):  # READ RECORD
            if self._selected == (0x2F, 0x00):
                if p1 == 1:
                    rec = [0x61, 0x1D, 0x4F, 0x10] + self.USIM_AID + [0x50, 0x09] + list(b"UniverSIM")
                    if apdu[4] == 0x00:
                        return [], 0x6C, len(rec)
                    return rec[: apdu[4]], 0x90, 0x00
                return [], 0x6A, 0x83
            return [], 0x6A, 0x82

        if (cla, ins) == (0x00, 0xB0):  # READ BINARY
            if self._selected == (0x6F, 0x07):
                return encode_imsi(self.imsi), 0x90, 0x00
            return [], 0x69, 0x86

        if (cla, ins) == (0x80, 0x10):  # TERMINAL PROFILE
            if self.force_6c_on_apdu:
                return [], 0x6C, 0x14
            self._queue_initial_proactive()
            sw1, sw2 = self._next_sw()
            return [], sw1, sw2

        if (cla, ins) == (0x80, 0x12):  # FETCH
            if self.truncate_fetch:
                self._pending_proactive.pop(0)
                return [0xD0, 0x10, 0x81, 0x03, 0x01], 0x90, 0x00
            item = self._pending_proactive.pop(0)
            return item, 0x90, 0x00

        if (cla, ins) == (0x80, 0x14):  # TERMINAL RESPONSE
            # Extract cmd_type and result_code from 81 03 num type qual 82 02 82 81 83 01 res
            payload = apdu[5:]
            cmd_type = payload[3]
            res_code = payload[11]
            self.tr_results.append((cmd_type, res_code))
            if cmd_type == 0x26 and res_code == 0x00:
                # Check if PH DITO location TLV 93 07 15 F5 66 ... is present
                if 0x93 in payload and self.switch_on_refresh:
                    self._pending_proactive.append([0xD0, 0x09, 0x81, 0x03, 0x01, 0x01, 0x03, 0x82, 0x02, 0x81, 0x82])
            elif cmd_type == 0x01 and res_code == 0x00 and self.switch_on_refresh:
                self.imsi = self.target_after_switch
            sw1, sw2 = self._next_sw()
            return [], sw1, sw2

        if (cla, ins) == (0x80, 0xC2):  # ENVELOPE
            if apdu[5] == 0xD6:
                self._nosvc_received = True
            return [], 0x90, 0x00

        if (cla, ins) == (0x80, 0xF2):  # STATUS
            if self.sleep_on_status > 0:
                import time

                time.sleep(self.sleep_on_status)
            if self.disconnect_on_status:
                self.connected = False
                raise RuntimeError("USB CCID reader removed")
            if self._nosvc_received:
                self._nosvc_received = False
                # Ask PROVIDE LOCAL INFORMATION (0x26, qual=0x00)
                self._pending_proactive.append([0xD0, 0x09, 0x81, 0x03, 0x01, 0x26, 0x00, 0x82, 0x02, 0x81, 0x82])
            sw1, sw2 = self._next_sw()
            return [], sw1, sw2

        return [], 0x6D, 0x00
