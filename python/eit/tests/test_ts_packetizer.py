import unittest

from eit.ts_packetizer import (
    DEFAULT_EIT_PID,
    TS_PACKET_SIZE,
    TSPacketizationError,
    TSPacketizer,
)


def make_section(payload_length):
    """Create a test section with a valid section_length field."""
    body = bytes((i & 0xFF) for i in range(payload_length))
    section_length = len(body)

    if section_length > 0x0FFF:
        raise ValueError("Test section too large")

    header = bytes((
        0x4E,
        0xB0 | ((section_length >> 8) & 0x0F),
        section_length & 0xFF,
    ))

    return header + body


def extract_section(packets):
    """Recover one section from packetized test data."""
    recovered = bytearray()

    for index, packet in enumerate(packets):
        if len(packet) != TS_PACKET_SIZE:
            raise AssertionError("Invalid TS packet length")

        if packet[0] != 0x47:
            raise AssertionError("Invalid sync byte")

        pusi = bool(packet[1] & 0x40)
        payload = packet[4:]

        if index == 0:
            if not pusi:
                raise AssertionError("First packet must have PUSI=1")

            pointer_field = payload[0]
            start = 1 + pointer_field
            recovered.extend(payload[start:])
        else:
            if pusi:
                raise AssertionError("Unexpected PUSI in continuation")
            recovered.extend(payload)

        if len(recovered) >= 3:
            section_length = (
                ((recovered[1] & 0x0F) << 8)
                | recovered[2]
            ) + 3

            if len(recovered) >= section_length:
                return bytes(recovered[:section_length])

    raise AssertionError("Section was not fully recovered")


class TSPacketizerTests(unittest.TestCase):

    def test_single_packet(self):
        section = make_section(20)
        packets = TSPacketizer().packetize(section)

        self.assertEqual(len(packets), 1)
        self.assertEqual(len(packets[0]), 188)

    def test_multiple_packets(self):
        section = make_section(500)
        packets = TSPacketizer().packetize(section)

        self.assertGreater(len(packets), 1)
        self.assertTrue(
            all(len(packet) == 188 for packet in packets)
        )

    def test_sync_byte(self):
        packets = TSPacketizer().packetize(make_section(20))

        for packet in packets:
            self.assertEqual(packet[0], 0x47)

    def test_eit_pid(self):
        packet = TSPacketizer().packetize(make_section(20))[0]
        pid = ((packet[1] & 0x1F) << 8) | packet[2]

        self.assertEqual(pid, DEFAULT_EIT_PID)

    def test_first_packet_pusi_and_pointer(self):
        packet = TSPacketizer().packetize(make_section(20))[0]

        self.assertTrue(packet[1] & 0x40)
        self.assertEqual(packet[4], 0x00)

    def test_continuation_packet_pusi_is_zero(self):
        packets = TSPacketizer().packetize(make_section(500))

        self.assertTrue(packets[0][1] & 0x40)

        for packet in packets[1:]:
            self.assertFalse(packet[1] & 0x40)

    def test_continuity_counter(self):
        packets = TSPacketizer(
            continuity_counter=5
        ).packetize(make_section(500))

        counters = [packet[3] & 0x0F for packet in packets]

        self.assertEqual(
            counters,
            [(5 + i) & 0x0F for i in range(len(packets))]
        )

    def test_continuity_counter_wraparound(self):
        packets = TSPacketizer(
            continuity_counter=14
        ).packetize(make_section(500))

        counters = [packet[3] & 0x0F for packet in packets]

        self.assertEqual(counters[:3], [14, 15, 0])

    def test_section_round_trip(self):
        section = make_section(500)
        packets = TSPacketizer().packetize(section)

        self.assertEqual(extract_section(packets), section)

    def test_stuffing(self):
        section = make_section(20)
        packet = TSPacketizer().packetize(section)[0]

        used_payload_end = 5 + len(section)
        self.assertEqual(
            packet[used_payload_end:],
            b"\xFF" * (188 - used_payload_end)
        )

    def test_invalid_section_length(self):
        section = b"\x4E\xB0\x10\x00"

        with self.assertRaises(TSPacketizationError):
            TSPacketizer().packetize(section)

    def test_short_section(self):
        with self.assertRaises(TSPacketizationError):
            TSPacketizer().packetize(b"\x4E\xB0")

    def test_invalid_pid(self):
        with self.assertRaises(TSPacketizationError):
            TSPacketizer(pid=0x2000)

    def test_invalid_counter(self):
        with self.assertRaises(TSPacketizationError):
            TSPacketizer(continuity_counter=16)


if __name__ == "__main__":
    unittest.main()