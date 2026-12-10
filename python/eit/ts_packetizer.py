"""MPEG-TS packetizer for PSI/SI sections."""

from __future__ import annotations


TS_PACKET_SIZE = 188
TS_SYNC_BYTE = 0x47
DEFAULT_EIT_PID = 0x0012


class TSPacketizationError(ValueError):
    """Raised when a section cannot be packetized."""


class TSPacketizer:
    """Convert one PSI/SI section into 188-byte MPEG-TS packets."""

    def __init__(
        self,
        pid: int = DEFAULT_EIT_PID,
        continuity_counter: int = 0,
    ):
        if isinstance(pid, bool) or not isinstance(pid, int):
            raise TSPacketizationError("PID must be an integer")

        if not 0 <= pid <= 0x1FFF:
            raise TSPacketizationError("PID must be in range 0..8191")

        if (
            isinstance(continuity_counter, bool)
            or not isinstance(continuity_counter, int)
            or not 0 <= continuity_counter <= 15
        ):
            raise TSPacketizationError(
                "continuity_counter must be in range 0..15"
            )

        self.pid = pid
        self.continuity_counter = continuity_counter

    def packetize(self, section: bytes) -> list[bytes]:
        """Packetize a complete section.

        The first packet has PUSI=1 and pointer_field=0.
        Remaining payload bytes are filled with 0xFF.
        """
        if not isinstance(section, bytes):
            raise TypeError("section must be bytes")

        if len(section) < 3:
            raise TSPacketizationError(
                "Section must contain at least a 3-byte header"
            )

        declared_length = (
            ((section[1] & 0x0F) << 8)
            | section[2]
        ) + 3

        if declared_length != len(section):
            raise TSPacketizationError(
                f"Section length mismatch: header says "
                f"{declared_length}, actual length is {len(section)}"
            )

        packets = []
        offset = 0
        first_packet = True

        while offset < len(section):
            payload_capacity = 184
            payload = bytearray()

            if first_packet:
                payload.append(0x00)  # pointer_field

            remaining_capacity = payload_capacity - len(payload)
            chunk = section[offset:offset + remaining_capacity]
            payload.extend(chunk)
            offset += len(chunk)

            if len(payload) > 184:
                raise TSPacketizationError(
                    "Internal payload size exceeded 184 bytes"
                )

            payload.extend(b"\xFF" * (184 - len(payload)))

            pusi = 0x40 if first_packet else 0x00

            header = bytes((
                TS_SYNC_BYTE,
                pusi | ((self.pid >> 8) & 0x1F),
                self.pid & 0xFF,
                0x10 | self.continuity_counter,
            ))

            packet = header + bytes(payload)

            if len(packet) != TS_PACKET_SIZE:
                raise TSPacketizationError(
                    "Internal TS packet size validation failed"
                )

            packets.append(packet)
            self.continuity_counter = (
                self.continuity_counter + 1
            ) & 0x0F

            first_packet = False

        return packets