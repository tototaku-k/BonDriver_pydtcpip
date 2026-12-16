import unittest

from SI.EIT_Parser import EITPacketMonitor


class EITPacketMonitorTests(unittest.TestCase):
    @staticmethod
    def make_packet(pid, tei=False, sync=0x47):
        packet = bytearray([0xFF] * 188)
        packet[0] = sync
        packet[1] = (0x80 if tei else 0x00) | ((pid >> 8) & 0x1F)
        packet[2] = pid & 0xFF
        return bytes(packet)

    def test_initial_counters(self):
        monitor = EITPacketMonitor()

        self.assertEqual(monitor.total_packets, 0)
        self.assertEqual(
            monitor.pid_counts,
            {
                0x0000: 0,
                0x0001: 0,
                0x0010: 0,
                0x0011: 0,
                0x0012: 0,
                0x0014: 0,
            },
        )
        self.assertEqual(monitor.all_pid_counts, {})
        self.assertEqual(monitor.eit_packets, 0)
        self.assertEqual(monitor.transport_error_packets, 0)
        self.assertEqual(monitor.invalid_sync_packets, 0)
        self.assertEqual(monitor.trailing_bytes, 0)

    def test_counts_monitored_pids(self):
        monitor = EITPacketMonitor()
        data = b"".join(
            self.make_packet(pid)
            for pid in (0x0000, 0x0001, 0x0010, 0x0011, 0x0012, 0x0014)
        )

        monitor.feed(data)

        self.assertEqual(monitor.total_packets, 6)
        self.assertEqual(
            monitor.pid_counts,
            {
                0x0000: 1,
                0x0001: 1,
                0x0010: 1,
                0x0011: 1,
                0x0012: 1,
                0x0014: 1,
            },
        )
        self.assertEqual(monitor.eit_packets, 1)

    def test_counts_unmonitored_pids(self):
        monitor = EITPacketMonitor()
        data = b"".join(
            self.make_packet(pid)
            for pid in (0x0020, 0x0020, 0x0100)
        )

        monitor.feed(data)

        self.assertEqual(monitor.total_packets, 3)
        self.assertEqual(monitor.all_pid_counts, {
            0x0020: 2,
            0x0100: 1,
        })
        self.assertEqual(sum(monitor.pid_counts.values()), 0)
        self.assertEqual(monitor.eit_packets, 0)

    def test_counts_transport_error_packets(self):
        monitor = EITPacketMonitor()
        data = (
            self.make_packet(0x0012, tei=True)
            + self.make_packet(0x0000, tei=False)
            + self.make_packet(0x0012, tei=True)
        )

        monitor.feed(data)

        self.assertEqual(monitor.total_packets, 3)
        self.assertEqual(monitor.transport_error_packets, 2)
        self.assertEqual(monitor.eit_packets, 2)
        self.assertEqual(monitor.pid_counts[0x0012], 2)

    def test_counts_invalid_sync_packets(self):
        monitor = EITPacketMonitor()
        data = (
            self.make_packet(0x0000)
            + self.make_packet(0x0012, sync=0x00)
            + self.make_packet(0x0012, sync=0x46)
        )

        monitor.feed(data)

        self.assertEqual(monitor.total_packets, 3)
        self.assertEqual(monitor.invalid_sync_packets, 2)
        self.assertEqual(monitor.all_pid_counts, {
            0x0000: 1,
        })
        self.assertEqual(monitor.eit_packets, 0)

    def test_counts_trailing_bytes_without_buffering(self):
        monitor = EITPacketMonitor()
        data = self.make_packet(0x0012) + b"\x47\x00\x12"

        monitor.feed(data)

        self.assertEqual(monitor.total_packets, 1)
        self.assertEqual(monitor.eit_packets, 1)
        self.assertEqual(monitor.trailing_bytes, 3)

    def test_accumulates_counters_across_feed_calls(self):
        monitor = EITPacketMonitor()

        monitor.feed(self.make_packet(0x0012))
        monitor.feed(self.make_packet(0x0012) + self.make_packet(0x0000))

        self.assertEqual(monitor.total_packets, 3)
        self.assertEqual(monitor.eit_packets, 2)
        self.assertEqual(monitor.pid_counts[0x0012], 2)
        self.assertEqual(monitor.pid_counts[0x0000], 1)
        self.assertEqual(monitor.all_pid_counts, {
            0x0012: 2,
            0x0000: 1,
        })


if __name__ == "__main__":
    unittest.main()
