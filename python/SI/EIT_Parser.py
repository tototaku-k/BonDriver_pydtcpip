"""MPEG-TS EIT monitoring, ARIB encoding, section generation and packetization."""

from __future__ import annotations

import re
from datetime import datetime, date, timedelta, timezone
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


class EITSectionMonitor:
    """Reassemble EIT sections from MPEG-TS packets and validate their CRC."""

    PACKET_SIZE = 188
    EIT_PID = 0x0012
    MAX_SECTION_LENGTH = 4093

    def __init__(self):
        self.total_packets = 0
        self.eit_packets = 0
        self.completed_sections = 0
        self.crc_valid_sections = 0
        self.crc_invalid_sections = 0
        self.continuity_errors = 0
        self.section_length_errors = 0
        self.transport_error_packets = 0
        self.invalid_sync_packets = 0
        self.invalid_header_packets = 0
        self.trailing_bytes = 0
        self.incomplete_sections = 0

        self._last_continuity_counter = None
        self._section_buffer = bytearray()
        self._expected_section_length = None

    def _discard_pending_section(self):
        if self._section_buffer:
            self.incomplete_sections += 1

        self._section_buffer.clear()
        self._expected_section_length = None

    def _consume_section_data(self, data):
        offset = 0

        while offset < len(data):
            if not self._section_buffer and data[offset] == 0xFF:
                break

            if self._expected_section_length is None:
                needed = 3 - len(self._section_buffer)
                take = min(needed, len(data) - offset)

                self._section_buffer.extend(data[offset:offset + take])
                offset += take

                if len(self._section_buffer) < 3:
                    return

                section_length = (
                    ((self._section_buffer[1] & 0x0F) << 8)
                    | self._section_buffer[2]
                )

                if (
                    section_length < 4
                    or section_length > self.MAX_SECTION_LENGTH
                ):
                    self.section_length_errors += 1
                    self._discard_pending_section()
                    continue

                self._expected_section_length = 3 + section_length

            needed = (
                self._expected_section_length
                - len(self._section_buffer)
            )
            take = min(needed, len(data) - offset)

            self._section_buffer.extend(data[offset:offset + take])
            offset += take

            if len(self._section_buffer) < self._expected_section_length:
                return

            section = bytes(self._section_buffer)
            self.completed_sections += 1

            if mpeg_crc32(section) == 0:
                self.crc_valid_sections += 1
            else:
                self.crc_invalid_sections += 1

            self._section_buffer.clear()
            self._expected_section_length = None

    def feed(self, data):
        packet_count = len(data) // self.PACKET_SIZE
        self.trailing_bytes += len(data) % self.PACKET_SIZE

        for index in range(packet_count):
            offset = index * self.PACKET_SIZE
            packet = data[offset:offset + self.PACKET_SIZE]

            self.total_packets += 1

            if packet[0] != 0x47:
                self.invalid_sync_packets += 1
                self._discard_pending_section()
                self._last_continuity_counter = None
                continue

            pid = ((packet[1] & 0x1F) << 8) | packet[2]

            if pid != self.EIT_PID:
                continue

            self.eit_packets += 1

            if packet[1] & 0x80:
                self.transport_error_packets += 1
                self._discard_pending_section()
                self._last_continuity_counter = None
                continue

            adaptation_field_control = (packet[3] >> 4) & 0x03
            continuity_counter = packet[3] & 0x0F

            if adaptation_field_control == 0:
                self.invalid_header_packets += 1
                self._discard_pending_section()
                self._last_continuity_counter = None
                continue

            has_payload = adaptation_field_control in (1, 3)
            payload_offset = 4
            discontinuity = False

            if adaptation_field_control in (2, 3):
                adaptation_length = packet[4]

                if 5 + adaptation_length > self.PACKET_SIZE:
                    self.invalid_header_packets += 1
                    self._discard_pending_section()
                    self._last_continuity_counter = None
                    continue

                if adaptation_length > 0:
                    discontinuity = bool(packet[5] & 0x80)

                payload_offset = 5 + adaptation_length

            if not has_payload:
                continue

            if discontinuity:
                self._discard_pending_section()
                self._last_continuity_counter = None

            if self._last_continuity_counter is not None:
                expected_counter = (
                    self._last_continuity_counter + 1
                ) & 0x0F

                if continuity_counter != expected_counter:
                    self.continuity_errors += 1
                    self._discard_pending_section()

            self._last_continuity_counter = continuity_counter

            if payload_offset >= self.PACKET_SIZE:
                self.invalid_header_packets += 1
                self._discard_pending_section()
                continue

            payload = packet[payload_offset:]

            if packet[1] & 0x40:
                if not payload:
                    self.invalid_header_packets += 1
                    self._discard_pending_section()
                    continue

                pointer_field = payload[0]

                if pointer_field > len(payload) - 1:
                    self.invalid_header_packets += 1
                    self._discard_pending_section()
                    continue

                pointer_end = 1 + pointer_field

                if self._section_buffer:
                    self._consume_section_data(payload[1:pointer_end])

                    if self._section_buffer:
                        self._discard_pending_section()

                self._consume_section_data(payload[pointer_end:])

            elif self._section_buffer:
                self._consume_section_data(payload)

    def finish(self):
        """Discard any section that remained incomplete at stream end."""
        self._discard_pending_section()

class AribEncodingError(UnicodeError):
    """Raised when text cannot be represented by the supported ARIB subset."""


_ESCAPE_ALPHANUMERIC = b"\x1b(J"
_ESCAPE_KANJI = b"\x1b$B"


# Unicode broadcast-related symbols mapped to readable text.
ARIB_UNICODE_REPLACEMENTS = {
    # ARIB broadcast format symbols
    "\U0001F131": '[B]',
    "\U0001F13F": '[P]',
    "\U0001F146": '[W]',
    "\U0001F14A": '[HV]',
    "\U0001F14B": '[MV]',
    "\U0001F14C": '[SD]',
    "\U0001F14D": '[SS]',
    "\U0001F14E": '[PPV]',
    # ARIB program and baseball position symbols
    "\U0001F200": 'ほか',
    "\U0001F227": '[投]',
    "\U0001F228": '[捕]',
    "\U0001F229": '[一]',
    "\U0001F22A": '[三]',
    "\U0001F22B": '[遊]',
    "\U0001F22C": '[左]',
    "\U0001F22D": '[中]',
    "\U0001F22E": '[右]',
    "\U0001F22F": '[指]',
    "\U0001F230": '[走]',
    "\U0001F231": '[打]',
    # ARIB baseball scoring symbols
    "\U0001F12A": '〔S〕',
    "\U0001F240": '〔本〕',
    "\U0001F241": '〔三〕',
    "\U0001F242": '〔二〕',
    "\U0001F243": '〔安〕',
    "\U0001F244": '〔点〕',
    "\U0001F245": '〔打〕',
    "\U0001F246": '〔盗〕',
    "\U0001F247": '〔勝〕',
    "\U0001F248": '〔敗〕',
    # Common circled ideographs
    "\u3297": '(?)',
    "\u329A": '(?)',
    "\u329B": '(?)',
    "\u329F": '(?)',
    "\uFF5E": "\u301C",  # FULLWIDTH TILDE -> WAVE DASH (JIS X 0208)
    "\U0001F13D": "[N]",   # SQUARED LATIN CAPITAL LETTER N
    "\U0001F142": "[S]",   # SQUARED LATIN CAPITAL LETTER S (stereo)
    "\U0001F210": "[手]",  # SQUARED CJK UNIFIED IDEOGRAPH-624B
    "\U0001F211": "[字]",  # SQUARED CJK UNIFIED IDEOGRAPH-5B57
    "\U0001F212": "[双]",  # SQUARED CJK UNIFIED IDEOGRAPH-53CC
    "\U0001F213": "[デ]",  # SQUARED CJK UNIFIED IDEOGRAPH-30C7
    "\U0001F214": "[二]",  # SQUARED CJK UNIFIED IDEOGRAPH-4E8C
    "\U0001F215": "[多]",  # SQUARED CJK UNIFIED IDEOGRAPH-591A
    "\U0001F216": "[解]",  # SQUARED CJK UNIFIED IDEOGRAPH-89E3
    "\U0001F217": "[天]",  # SQUARED CJK UNIFIED IDEOGRAPH-5929
    "\U0001F218": "[交]",  # SQUARED CJK UNIFIED IDEOGRAPH-4EA4
    "\U0001F219": "[映]",  # SQUARED CJK UNIFIED IDEOGRAPH-6620
    "\U0001F21A": "[無]",  # SQUARED CJK UNIFIED IDEOGRAPH-7121
    "\U0001F21B": "[料]",  # SQUARED CJK UNIFIED IDEOGRAPH-6599
    "\U0001F21C": "[前]",  # SQUARED CJK UNIFIED IDEOGRAPH-524D
    "\U0001F21D": "[後]",  # SQUARED CJK UNIFIED IDEOGRAPH-5F8C
    "\U0001F21E": "[再]",  # SQUARED CJK UNIFIED IDEOGRAPH-518D
    "\U0001F21F": "[新]",  # SQUARED CJK UNIFIED IDEOGRAPH-65B0
    "\U0001F220": "[初]",  # SQUARED CJK UNIFIED IDEOGRAPH-521D
    "\U0001F221": "[終]",  # SQUARED CJK UNIFIED IDEOGRAPH-7D42
    "\U0001F222": "[生]",  # SQUARED CJK UNIFIED IDEOGRAPH-751F
    "\U0001F223": "[販]",  # SQUARED CJK UNIFIED IDEOGRAPH-8CA9
    "\U0001F224": "[声]",  # SQUARED CJK UNIFIED IDEOGRAPH-58F0
    "\U0001F225": "[吹]",  # SQUARED CJK UNIFIED IDEOGRAPH-5439
    "\U0001F226": "[演]",  # SQUARED CJK UNIFIED IDEOGRAPH-6F14
    "\uE19B": "(秘)",  # ARIB private-use symbol for ㊙
    "\u3299": "(秘)",  # CIRCLED IDEOGRAPH SECRET
}


_DOLLAR_UTF16_SURROGATE_PAIR = re.compile(
    r"\$([dD][89aAbB][0-9A-Fa-f]{2})"
    r"\$([dD][c-fC-F][0-9A-Fa-f]{2})"
)


def _decode_dollar_surrogate_pairs(text: str) -> str:
    """Convert literal $D83C$DE11 notation into Unicode characters."""

    def replace(match: re.Match[str]) -> str:
        high = int(match.group(1), 16)
        low = int(match.group(2), 16)

        codepoint = (
            0x10000
            + ((high - 0xD800) << 10)
            + (low - 0xDC00)
        )

        return chr(codepoint)

    return _DOLLAR_UTF16_SURROGATE_PAIR.sub(replace, text)


def encode_arib_text(text: str) -> bytes:
    """Encode Unicode text into the supported ARIB STD-B24 subset.

    Printable ASCII characters are encoded using the ARIB alphanumeric set.
    Characters representable in JIS X 0208 are encoded using the ARIB
    Kanji set.

    LF is passed through as a control character.

    Known broadcast symbols are replaced using
    ARIB_UNICODE_REPLACEMENTS before encoding.
    Characters outside the supported JIS X 0208 repertoire are
    replaced with a white square (U+25A1).
    Unsupported control characters raise AribEncodingError.
    """
    if not isinstance(text, str):
        raise TypeError("text must be str")

    text = _decode_dollar_surrogate_pairs(text)

    text = "".join(
        ARIB_UNICODE_REPLACEMENTS.get(char, char)
        for char in text
    )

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
        except UnicodeEncodeError:
            encoded = "\u25A1".encode("iso2022_jp", errors="strict")

        # A single JIS X 0208 character should be:
        # ESC $ B + two-byte character + ESC ( B
        if (
            not encoded.startswith(b"\x1b$B")
            or not encoded.endswith(b"\x1b(B")
            or len(encoded) != 8
        ):
            encoded = "\u25A1".encode("iso2022_jp", errors="strict")

            if (
                not encoded.startswith(b"\x1b$B")
                or not encoded.endswith(b"\x1b(B")
                or len(encoded) != 8
            ):
                raise AribEncodingError(
                    "Fallback character is not representable in JIS X 0208"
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
    # ARIB STD-B10 encodes EIT event start_time in JST.
    jst_value = value.astimezone(timezone(timedelta(hours=9)))

    mjd_epoch = date(1858, 11, 17)
    mjd = (jst_value.date() - mjd_epoch).days

    if not 0 <= mjd <= 0xFFFF:
        raise EITGenerationError("MJD is outside the 16-bit range")

    return bytes((
        (mjd >> 8) & 0xFF,
        mjd & 0xFF,
        _bcd(jst_value.hour),
        _bcd(jst_value.minute),
        _bcd(jst_value.second),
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

    Each returned chunk starts with the character-set designation
    required to decode it independently.
    """
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")

    if isinstance(max_length, bool) or not isinstance(max_length, int):
        raise TypeError("max_length must be an integer")

    if max_length <= 0:
        raise ValueError("max_length must be positive")

    tokens = []
    index = 0
    current_set = None

    while index < len(data):
        if data[index] == 0x1B:
            if index + 2 >= len(data):
                raise EITGenerationError("Incomplete ARIB escape sequence")

            escape = data[index:index + 3]

            if escape == bytes((0x1B, 0x28, 0x4A)):
                next_set = "alphanumeric"
            elif escape == bytes((0x1B, 0x24, 0x42)):
                next_set = "kanji"
            else:
                raise EITGenerationError(
                    f"Unsupported ARIB escape sequence: {escape.hex()}"
                )

            tokens.append((escape, current_set, True))
            current_set = next_set
            index += 3
            continue

        if data[index] == 0x0A:
            tokens.append((data[index:index + 1], current_set, False))
            index += 1
            continue

        if current_set == "kanji":
            if index + 1 >= len(data):
                raise EITGenerationError("Incomplete JIS character")

            token = data[index:index + 2]
            index += 2
        else:
            token = data[index:index + 1]
            index += 1

        tokens.append((token, current_set, False))

    chunks = []
    current = bytearray()

    for token, state_before, is_escape in tokens:
        prefix = b""

        if current and len(current) + len(token) > max_length:
            chunks.append(bytes(current))
            current.clear()

            if not is_escape:
                if state_before == "kanji":
                    prefix = bytes((0x1B, 0x24, 0x42))
                elif state_before == "alphanumeric":
                    prefix = bytes((0x1B, 0x28, 0x4A))

        if len(prefix) + len(token) > max_length:
            raise EITGenerationError("ARIB token exceeds descriptor limit")

        current.extend(prefix)
        current.extend(token)

    if current:
        chunks.append(bytes(current))

    return chunks

def _short_event_descriptor(
    title: str,
    description: str,
) -> bytes:
    title_data = encode_arib_text(title)

    if len(title_data) > 250:
        raise EITGenerationError(
            "Encoded event name leaves insufficient room for the descriptor"
        )

    description_data = encode_arib_text(description)
    description_limit = 250 - len(title_data)

    if len(description_data) > description_limit:
        ellipsis = "..."
        truncated = ""

        if len(encode_arib_text(ellipsis)) <= description_limit:
            for char in description:
                candidate = truncated + char + ellipsis

                if len(encode_arib_text(candidate)) > description_limit:
                    break

                truncated += char

            description = truncated + ellipsis
        else:
            description = ""

        description_data = encode_arib_text(description)

    payload = (
        b"jpn"
        + bytes((len(title_data),))
        + title_data
        + bytes((len(description_data),))
        + description_data
    )

    if len(payload) > MAX_DESCRIPTOR_DATA_LENGTH:
        raise EITGenerationError(
            "short_event_descriptor exceeds its 255-byte limit: "
            f"payload={len(payload)}, "
            f"title={len(title_data)}, "
            f"description={len(description_data)}, "
            f"description_limit={description_limit}"
        )

    return bytes((0x4D, len(payload))) + payload


def _extended_event_descriptors(
    description: str,
    max_total_length: int,
) -> bytes:
    if not description or max_total_length <= 0:
        return b""

    def build_descriptors(text: str) -> bytes:
        encoded = encode_arib_text(text)
        chunks = _split_arib_text(encoded, 249)

        if len(chunks) > MAX_EXTENDED_DESCRIPTORS:
            return b""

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

    full_descriptors = build_descriptors(description)

    if full_descriptors and len(full_descriptors) <= max_total_length:
        return full_descriptors

    ellipsis = "..."
    ellipsis_descriptors = build_descriptors(ellipsis)

    if (
        not ellipsis_descriptors
        or len(ellipsis_descriptors) > max_total_length
    ):
        return b""

    low = 0
    high = len(description)
    best = ellipsis_descriptors

    while low <= high:
        middle = (low + high) // 2
        candidate = description[:middle] + ellipsis
        candidate_descriptors = build_descriptors(candidate)

        if (
            candidate_descriptors
            and len(candidate_descriptors) <= max_total_length
        ):
            best = candidate_descriptors
            low = middle + 1
        else:
            high = middle - 1

    return best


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

    short_descriptor = _short_event_descriptor(title, description)

    # 11 bytes of EIT fields, 12 bytes of event fields,
    # and 4 bytes of CRC are outside the descriptor loop.
    available_extended_length = (
        MAX_SECTION_LENGTH
        - 27
        - len(short_descriptor)
    )

    if available_extended_length < 0:
        raise EITGenerationError(
            "Short event descriptor exceeds the EIT section capacity"
        )

    extended_descriptor = _extended_event_descriptors(
        long_description,
        available_extended_length,
    )

    descriptors = bytearray(short_descriptor)
    descriptors.extend(extended_descriptor)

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
