"""Insert EIT transport-stream packets into an existing MPEG-TS stream."""

import math
import time

from SI.EIT_Parser import TSPacketizer


TS_PACKET_SIZE = 188
TS_SYNC_BYTE = 0x47
DEFAULT_EIT_PID = 0x0012


class TSInjectionError(ValueError):
    """Raised when TS injection input or configuration is invalid."""


class TSInjector:
    """Insert EIT packets into an existing 188-byte MPEG-TS stream."""

    def __init__(
        self,
        interval_seconds=10.0,
        pid=DEFAULT_EIT_PID,
        continuity_counter=0,
        debug_logger=None,
    ):
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not math.isfinite(interval_seconds)
            or interval_seconds <= 0
        ):
            raise TSInjectionError(
                "interval_seconds must be a positive finite number"
            )

        self.interval_seconds = float(interval_seconds)
        self.packetizer = TSPacketizer(
            pid=pid,
            continuity_counter=continuity_counter,
        )

        self.section = None
        self.next_insertion_time = None
        self.debug_logger = debug_logger

    def _log(self, message):
        if self.debug_logger is None:
            return

        try:
            self.debug_logger(message)
        except Exception:
            pass

    def set_section(self, section):
        """Set the EIT section to be inserted.

        A changed section is scheduled for insertion on the next feed().
        Repeated calls with identical section data do not reset the schedule.
        """
        if not isinstance(section, (bytes, bytearray, memoryview)):
            raise TSInjectionError("section must be bytes-like")

        section = bytes(section)

        if self.section == section:
            return

        self.section = section
        self.next_insertion_time = None
        self._log(f"Section updated: bytes={len(section)}")

    def clear_section(self):
        """Stop inserting EIT packets."""
        self.section = None
        self.next_insertion_time = None

    def feed(self, ts_data):
        """Insert EIT packets into TS data and return the resulting stream."""
        if not isinstance(ts_data, (bytes, bytearray, memoryview)):
            raise TSInjectionError("ts_data must be bytes-like")

        ts_data = bytes(ts_data)

        if not ts_data:
            return b""

        if len(ts_data) % TS_PACKET_SIZE != 0:
            raise TSInjectionError(
                "ts_data length must be a multiple of 188 bytes"
            )

        for offset in range(0, len(ts_data), TS_PACKET_SIZE):
            if ts_data[offset] != TS_SYNC_BYTE:
                raise TSInjectionError(
                    f"Invalid TS sync byte at offset {offset}"
                )

        if self.section is None:
            return ts_data

        output = bytearray(ts_data)
        now = time.monotonic()

        if (
            self.next_insertion_time is None
            or now >= self.next_insertion_time
        ):
            eit_packets = self.packetizer.packetize(self.section)

            for eit_packet in eit_packets:
                output.extend(eit_packet)

            self.next_insertion_time = now + self.interval_seconds
            injected_bytes = sum(len(packet) for packet in eit_packets)
            self._log(
                f"TS packets injected: "
                f"packets={len(eit_packets)} "
                f"bytes={injected_bytes}"
            )

        return bytes(output)