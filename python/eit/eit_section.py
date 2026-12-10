"""MPEG-2 EIT present/following section generator."""

from __future__ import annotations

from datetime import datetime, date, timezone
from typing import Any

from mpeg_crc import mpeg_crc32
from eit.arib_encoder import encode_arib_text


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