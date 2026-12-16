"""MPEG-TS EIT monitoring, ARIB encoding, section generation and packetization."""

from __future__ import annotations

from datetime import datetime, date, timezone
from typing import Any

from TS_CRC32 import mpeg_crc32



class EITPacketMonitor:
    """Read-only MPEG-TS packet counter for EIT PID diagnostics."""

    PACKET_SIZE = 188
    EIT_PID = 0x0012
    MONITORED_PIDS = {
        0x0000: "PAT",
        0x0001: "CAT",
        0x0010: "NIT",
        0x0011: "SDT_BAT",
        0x0012: "EIT",
        0x0014: "TDT_TOT",
    }

    def __init__(self):
        self.total_packets = 0
        self.pid_counts = {pid: 0 for pid in self.MONITORED_PIDS}
        self.all_pid_counts = {}
        self.eit_packets = 0
        self.transport_error_packets = 0
        self.invalid_sync_packets = 0
        self.trailing_bytes = 0

    def feed(self, data):
        packet_count = len(data) // self.PACKET_SIZE
        self.trailing_bytes += len(data) % self.PACKET_SIZE

        for index in range(packet_count):
            offset = index * self.PACKET_SIZE
            packet = data[offset:offset + self.PACKET_SIZE]

            self.total_packets += 1

            if packet[0] != 0x47:
                self.invalid_sync_packets += 1
                continue

            if packet[1] & 0x80:
                self.transport_error_packets += 1

            pid = ((packet[1] & 0x1F) << 8) | packet[2]
            self.all_pid_counts[pid] = self.all_pid_counts.get(pid, 0) + 1


            if pid in self.pid_counts:
                self.pid_counts[pid] += 1

            if pid == self.EIT_PID:
                self.eit_packets += 1


class AribEncodingError(UnicodeError):
    """Raised when text cannot be represented by the supported ARIB subset."""


_ESCAPE_ALPHANUMERIC = b"\x1b(J"
_ESCAPE_KANJI = b"\x1b$B"


def encode_arib_text(text: str) -> bytes:
    """Encode Unicode text into the supported ARIB STD-B24 subset.

    Printable ASCII characters are encoded using the ARIB alphanumeric set.
    Characters representable in JIS X 0208 are encoded using the ARIB
    Kanji set.

    LF is passed through as a control character.

    Unsupported characters and control characters raise AribEncodingError.
    No replacement or transliteration is performed.
    """
    if not isinstance(text, str):
        raise TypeError("text must be str")

    output = bytearray()
    current_set = None

    for index, char in enumerate(text):
        codepoint = ord(char)

        if char == "\n":
            output.append(0x0A)
            continue

        if 0x20 <= codepoint <= 0x7E:
            if current_set != "alphanumeric":
                output.extend(_ESCAPE_ALPHANUMERIC)
                current_set = "alphanumeric"

            output.append(codepoint)
            continue

        if codepoint < 0x20 or codepoint == 0x7F:
            raise AribEncodingError(
                f"Unsupported control character at index {index}: "
                f"U+{codepoint:04X}"
            )

        try:
            encoded = char.encode("iso2022_jp", errors="strict")
        except UnicodeEncodeError as exc:
            raise AribEncodingError(
                f"Character is outside the supported JIS X 0208 repertoire "
                f"at index {index}: U+{codepoint:04X} ({char!r})"
            ) from exc

        # A single JIS X 0208 character should be:
        # ESC $ B + two-byte character + ESC ( B
        if (
            not encoded.startswith(b"\x1b$B")
            or not encoded.endswith(b"\x1b(B")
            or len(encoded) != 8
        ):
            raise AribEncodingError(
                f"Unexpected ISO-2022-JP representation at index {index}: "
                f"U+{codepoint:04X}"
            )

        if current_set != "kanji":
            output.extend(_ESCAPE_KANJI)
            current_set = "kanji"

        output.extend(encoded[3:5])

    return bytes(output)


TABLE_ID_EIT_PF_ACTUAL = 0x4E
MAX_SECTION_LENGTH = 1021
MAX_DESCRIPTOR_DATA_LENGTH = 255
MAX_EXTENDED_DESCRIPTORS = 16


class EITGenerationError(ValueError):
    """Raised when EIT data cannot be generated safely."""


def _require_uint(name: str, value: Any, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EITGenerationError(f"{name} must be an integer")

    if not 0 <= value <= maximum:
        raise EITGenerationError(
            f"{name} must be between 0 and {maximum}"
        )

    return value


def _bcd(value: int) -> int:
    if not 0 <= value <= 99:
        raise EITGenerationError(f"BCD value out of range: {value}")

    return ((value // 10) << 4) | (value % 10)


def _parse_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise EITGenerationError(
            f"{field_name} must be an ISO 8601 string"
        )

    try:
        result = datetime.fromisoformat(value)
    except ValueError as exc:
        raise EITGenerationError(
            f"Invalid datetime in {field_name}: {value!r}"
        ) from exc

    if result.tzinfo is None or result.utcoffset() is None:
        raise EITGenerationError(
            f"{field_name} must include a timezone offset"
        )

    return result.astimezone(timezone.utc)


def _encode_mjd_time(value: datetime) -> bytes:
    utc_value = value.astimezone(timezone.utc)

    mjd_epoch = date(1858, 11, 17)
    mjd = (utc_value.date() - mjd_epoch).days

    if not 0 <= mjd <= 0xFFFF:
        raise EITGenerationError("MJD is outside the 16-bit range")

    return bytes((
        (mjd >> 8) & 0xFF,
        mjd & 0xFF,
        _bcd(utc_value.hour),
        _bcd(utc_value.minute),
        _bcd(utc_value.second),
    ))


def _encode_duration(seconds: int) -> bytes:
    if isinstance(seconds, bool) or not isinstance(seconds, int):
        raise EITGenerationError("Duration must be an integer")

    if seconds <= 0:
        raise EITGenerationError("Duration must be positive")

    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    if hours > 99:
        raise EITGenerationError("Duration exceeds 99 hours")

    return bytes((
        _bcd(hours),
        _bcd(minutes),
        _bcd(seconds),
    ))


def _split_arib_text(data: bytes, max_length: int) -> list[bytes]:
    """Split supported ARIB data without splitting characters.

    This parser understands only the escape sequences emitted by
    encode_arib_text().
    """
    tokens = []
    index = 0
    current_set = None

    while index < len(data):
        if data[index] == 0x1B:
            if index + 2 >= len(data):
                raise EITGenerationError("Incomplete ARIB escape sequence")

            escape = data[index:index + 3]

            if escape == b"\x1b(J":
                current_set = "alphanumeric"
            elif escape == b"\x1b$B":
                current_set = "kanji"
            else:
                raise EITGenerationError(
                    f"Unsupported ARIB escape sequence: {escape.hex()}"
                )

            tokens.append(escape)
            index += 3
            continue

        if current_set == "kanji":
            if index + 1 >= len(data):
                raise EITGenerationError("Incomplete JIS character")

            tokens.append(data[index:index + 2])
            index += 2
        else:
            tokens.append(data[index:index + 1])
            index += 1

    chunks = []
    current = bytearray()

    for token in tokens:
        if len(token) > max_length:
            raise EITGenerationError("ARIB token exceeds descriptor limit")

        if current and len(current) + len(token) > max_length:
            chunks.append(bytes(current))
            current.clear()

        current.extend(token)

    if current:
        chunks.append(bytes(current))

    return chunks


def _short_event_descriptor(
    title: str,
    description: str,
) -> bytes:
    title_data = encode_arib_text(title)
    description_data = encode_arib_text(description)

    if len(title_data) > 255:
        raise EITGenerationError("Encoded event name exceeds 255 bytes")

    if len(description_data) > 255:
        raise EITGenerationError(
            "Short event description exceeds 255 bytes; "
            "use long_description instead"
        )

    payload = (
        b"jpn"
        + bytes((len(title_data),))
        + title_data
        + bytes((len(description_data),))
        + description_data
    )

    if len(payload) > MAX_DESCRIPTOR_DATA_LENGTH:
        raise EITGenerationError(
            "short_event_descriptor exceeds its 255-byte limit"
        )

    return bytes((0x4D, len(payload))) + payload


def _extended_event_descriptors(description: str) -> bytes:
    if not description:
        return b""

    encoded = encode_arib_text(description)

    # descriptor payload:
    # descriptor_number/last_descriptor_number (1)
    # language_code (3)
    # length_of_items (1)
    # length_of_text (1)
    # text (up to 249)
    chunks = _split_arib_text(encoded, 249)

    if len(chunks) > MAX_EXTENDED_DESCRIPTORS:
        raise EITGenerationError(
            "Long description requires more than 16 descriptors"
        )

    last_number = len(chunks) - 1
    output = bytearray()

    for number, chunk in enumerate(chunks):
        payload = (
            bytes(((number << 4) | last_number,))
            + b"jpn"
            + b"\x00"
            + bytes((len(chunk),))
            + chunk
        )

        if len(payload) > MAX_DESCRIPTOR_DATA_LENGTH:
            raise EITGenerationError(
                "extended_event_descriptor exceeds its size limit"
            )

        output.extend((0x4E, len(payload)))
        output.extend(payload)

    return bytes(output)


def build_eit_section(
    channel: dict,
    program: dict,
    *,
    event_id: int = 1,
    version: int = 0,
    now: datetime | None = None,
) -> bytes:
    """Build one EIT present/following section.

    channel:
        nid, tsid, sid

    program:
        title, scheduled_start_time, scheduled_end_time,
        description, long_description
    """
    if not isinstance(channel, dict):
        raise EITGenerationError("channel must be a dict")

    if not isinstance(program, dict):
        raise EITGenerationError("program must be a dict")

    service_id = _require_uint("sid", channel.get("sid"), 0xFFFF)
    tsid = _require_uint("tsid", channel.get("tsid"), 0xFFFF)
    onid = _require_uint("nid", channel.get("nid"), 0xFFFF)

    event_id = _require_uint("event_id", event_id, 0xFFFF)
    version = _require_uint("version", version, 31)

    title = program.get("title")
    if not isinstance(title, str) or not title:
        raise EITGenerationError("Program title is required")

    start = _parse_datetime(
        program.get("scheduled_start_time"),
        "scheduled_start_time",
    )
    end = _parse_datetime(
        program.get("scheduled_end_time"),
        "scheduled_end_time",
    )

    duration_seconds = int((end - start).total_seconds())

    if duration_seconds <= 0:
        raise EITGenerationError(
            "scheduled_end_time must be later than scheduled_start_time"
        )

    description = program.get("description") or ""
    long_description = program.get("long_description") or ""

    if not isinstance(description, str):
        raise EITGenerationError("description must be a string")

    if not isinstance(long_description, str):
        raise EITGenerationError("long_description must be a string")

    descriptors = bytearray()
    descriptors.extend(
        _short_event_descriptor(title, description)
    )
    descriptors.extend(
        _extended_event_descriptors(long_description)
    )

    if len(descriptors) > 0x0FFF:
        raise EITGenerationError("Descriptor loop exceeds 12-bit length")

    current_time = now or datetime.now(timezone.utc)

    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise EITGenerationError("now must be timezone-aware")

    current_time = current_time.astimezone(timezone.utc)

    if start <= current_time < end:
        running_status = 4
    else:
        running_status = 1

    event = (
        event_id.to_bytes(2, "big")
        + _encode_mjd_time(start)
        + _encode_duration(duration_seconds)
        + bytes((
            (running_status << 5) | ((len(descriptors) >> 8) & 0x0F),
            len(descriptors) & 0xFF,
        ))
        + descriptors
    )

    # EIT section header after section_length:
    # service_id, version/current_next, section_number,
    # last_section_number, TSID, ONID,
    # segment_last_section_number, last_table_id
    body = (
        service_id.to_bytes(2, "big")
        + bytes((0xC1 | (version << 1),))
        + b"\x00\x00"
        + tsid.to_bytes(2, "big")
        + onid.to_bytes(2, "big")
        + bytes((0x00, TABLE_ID_EIT_PF_ACTUAL))
        + event
    )

    section_length = len(body) + 4

    if section_length > MAX_SECTION_LENGTH:
        raise EITGenerationError(
            f"EIT section too large: {section_length} bytes"
        )

    header = bytes((
        TABLE_ID_EIT_PF_ACTUAL,
        0xB0 | ((section_length >> 8) & 0x0F),
        section_length & 0xFF,
    ))

    section_without_crc = header + body
    crc = mpeg_crc32(section_without_crc)

    section = section_without_crc + crc.to_bytes(4, "big")

    if mpeg_crc32(section) != 0:
        raise EITGenerationError("Internal MPEG-2 CRC validation failed")

    return section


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
