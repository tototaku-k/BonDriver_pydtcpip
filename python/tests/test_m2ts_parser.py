import unittest

from M2TS_Parser import M2TSParser


def make_m2ts_packet(marker):
    """Create one 192-byte M2TS packet containing a 188-byte TS packet."""
    header = bytes([0x00, 0x00, 0x00, marker & 0xFF])
    ts_packet = bytes([0x47]) + bytes([marker & 0xFF]) * 187
    return header + ts_packet


class M2TSParserTests(unittest.TestCase):
    def make_stream(self, markers):
        return b"".join(make_m2ts_packet(marker) for marker in markers)

    def test_sync_requires_three_packets(self):
        parser = M2TSParser()

        output = parser.feed(self.make_stream([1, 2]))

        self.assertEqual(output, b"")
        self.assertFalse(parser.synced)
        self.assertEqual(parser.total_packets, 0)

        output = parser.feed(make_m2ts_packet(3))

        self.assertEqual(len(output), 3 * 188)
        self.assertTrue(parser.synced)
        self.assertEqual(parser.total_packets, 3)

    def test_extracts_188_byte_ts_packets(self):
        parser = M2TSParser()
        stream = self.make_stream([0x11, 0x22, 0x33])

        output = parser.feed(stream)

        expected = b"".join(
            packet[4:] for packet in (
                make_m2ts_packet(0x11),
                make_m2ts_packet(0x22),
                make_m2ts_packet(0x33),
            )
        )

        self.assertEqual(output, expected)
        self.assertEqual(len(output), 3 * 188)

    def test_fragmented_input(self):
        parser = M2TSParser()
        stream = self.make_stream([1, 2, 3])

        first = parser.feed(stream[:200])
        second = parser.feed(stream[200:])

        self.assertEqual(first, b"")
        self.assertEqual(len(second), 3 * 188)
        self.assertEqual(parser.total_packets, 3)

    def test_skips_leading_noise(self):
        parser = M2TSParser()
        stream = b"\x00\xFF\x12\x34\x56" + self.make_stream([1, 2, 3])

        output = parser.feed(stream)

        self.assertEqual(len(output), 3 * 188)
        self.assertEqual(parser.total_packets, 3)

    def test_resynchronizes_after_invalid_sync_byte(self):
        parser = M2TSParser()

        initial = parser.feed(self.make_stream([1, 2, 3]))
        self.assertEqual(len(initial), 3 * 188)

        invalid_packet = bytearray(make_m2ts_packet(4))
        invalid_packet[4] = 0x00

        recovery_stream = (
            bytes(invalid_packet)
            + self.make_stream([5, 6, 7])
        )

        recovered = parser.feed(recovery_stream)

        expected = b"".join(
            make_m2ts_packet(marker)[4:]
            for marker in [5, 6, 7]
        )

        self.assertEqual(recovered, expected)
        self.assertEqual(parser.total_packets, 6)
        self.assertTrue(parser.synced)

    def test_retains_data_when_sync_is_not_found(self):
        parser = M2TSParser()

        parser.feed(b"\x00" * 600)

        self.assertFalse(parser.synced)
        self.assertEqual(
            len(parser.buffer),
            parser.TS_OFFSET + parser.PACKET_SIZE * 2,
        )
        self.assertEqual(parser.total_packets, 0)


if __name__ == "__main__":
    unittest.main()
