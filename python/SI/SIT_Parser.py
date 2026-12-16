"""MPEG-TS SIT (Selection Information Table) section parser."""

from dataclasses import dataclass, field

from TS_CRC32 import mpeg_crc32


class SITParseError(ValueError):
    """Raised when an SIT section contains invalid or truncated data."""


@dataclass
class SITDescriptor:
    """Generic descriptor preserving its original payload."""

    tag: int
    payload: bytes


@dataclass
class ShortEventDescriptor(SITDescriptor):
    """Short event descriptor (tag 0x4D)."""

    language: bytes
    event_name: bytes
    text: bytes


@dataclass
class ExtendedEventItem:
    """One item in an extended event descriptor."""

    description: bytes
    value: bytes


@dataclass
class ExtendedEventDescriptor(SITDescriptor):
    """Extended event descriptor (tag 0x4E)."""

    descriptor_number: int
    last_descriptor_number: int
    language: bytes
    item_loop_length: int
    items: list = field(default_factory=list)
    text: bytes = b""


@dataclass
class RelatedEvent:
    """A service and event referenced by an event group descriptor."""

    service_id: int
    event_id: int


@dataclass
class EventGroupDescriptor(SITDescriptor):
    """Event group descriptor (tag 0xD6)."""

    group_type: int
    events: list = field(default_factory=list)
    private_data: bytes = b""


@dataclass
class SITService:
    """Service information and its descriptors."""

    service_id: int
    running_status: int
    descriptors: list = field(default_factory=list)

    @property
    def short_events(self):
        return [
            descriptor
            for descriptor in self.descriptors
            if isinstance(descriptor, ShortEventDescriptor)
        ]

    @property
    def extended_events(self):
        return [
            descriptor
            for descriptor in self.descriptors
            if isinstance(descriptor, ExtendedEventDescriptor)
        ]

    @property
    def event_groups(self):
        return [
            descriptor
            for descriptor in self.descriptors
            if isinstance(descriptor, EventGroupDescriptor)
        ]


@dataclass
class SITSection:
    """Parsed SIT section."""

    table_id: int
    section_length: int
    crc_valid: bool
    transmission_descriptors: list
    services: list
    reserved_future_use: int
    version_number: int
    current_next_indicator: int
    section_number: int
    last_section_number: int


class SITParser:
    """Parser for MPEG-TS Selection Information Table sections."""

    TABLE_ID = 0x7F
    CRC_SIZE = 4
    SECTION_HEADER_SIZE = 10

    def parse(self, data):
        """Parse one complete SIT section.

        Descriptor payloads and ARIB text fields are retained as bytes.
        A CRC mismatch is reported through the crc_valid property.
        Structural errors raise SITParseError.
        """
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise SITParseError("Input must be bytes-like.")

        data = bytes(data)

        if len(data) < self.SECTION_HEADER_SIZE + self.CRC_SIZE:
            raise SITParseError("SIT section is too short.")

        table_id = data[0]

        if table_id != self.TABLE_ID:
            raise SITParseError(
                "Invalid table_id: 0x{:02X}".format(table_id)
            )

        section_syntax_indicator = (data[1] >> 7) & 0x01

        if section_syntax_indicator != 1:
            raise SITParseError(
                "section_syntax_indicator must be 1."
            )

        section_length = ((data[1] & 0x0F) << 8) | data[2]

        if section_length + 3 != len(data):
            raise SITParseError(
                "Section length mismatch: declared {}, actual {}.".format(
                    section_length,
                    len(data) - 3,
                )
            )

        if section_length < 7 + self.CRC_SIZE:
            raise SITParseError("Section length is too short.")

        crc_valid = mpeg_crc32(data) == 0

        reserved_future_use = (data[3] << 8) | data[4]
        version_number = (data[5] >> 1) & 0x1F
        current_next_indicator = data[5] & 0x01
        section_number = data[6]
        last_section_number = data[7]

        crc_offset = len(data) - self.CRC_SIZE

        transmission_info_loop_length = (
            ((data[8] & 0x0F) << 8) | data[9]
        )

        transmission_start = self.SECTION_HEADER_SIZE
        transmission_end = (
            transmission_start + transmission_info_loop_length
        )

        if transmission_end > crc_offset:
            raise SITParseError(
                "Transmission Info Loop exceeds section boundary."
            )

        transmission_descriptors = self._parse_descriptor_loop(
            data[transmission_start:transmission_end]
        )

        services = []
        offset = transmission_end

        while offset < crc_offset:
            if crc_offset - offset < 4:
                raise SITParseError(
                    "Incomplete service header."
                )

            service_id_value = (
                (data[offset] << 8) | data[offset + 1]
            )

            running_status = (data[offset + 2] >> 5) & 0x07

            service_loop_length = (
                ((data[offset + 2] & 0x0F) << 8)
                | data[offset + 3]
            )

            descriptor_start = offset + 4
            descriptor_end = descriptor_start + service_loop_length

            if descriptor_end > crc_offset:
                raise SITParseError(
                    "Service descriptor loop exceeds section boundary."
                )

            descriptors = self._parse_descriptor_loop(
                data[descriptor_start:descriptor_end]
            )

            services.append(
                SITService(
                    service_id=service_id_value,
                    running_status=running_status,
                    descriptors=descriptors,
                )
            )

            offset = descriptor_end

        if offset != crc_offset:
            raise SITParseError(
                "Service loop does not end at CRC boundary."
            )

        return SITSection(
            table_id=table_id,
            section_length=section_length,
            crc_valid=crc_valid,
            transmission_descriptors=transmission_descriptors,
            services=services,
            reserved_future_use=reserved_future_use,
            version_number=version_number,
            current_next_indicator=current_next_indicator,
            section_number=section_number,
            last_section_number=last_section_number,
        )

    def _parse_descriptor_loop(self, data):
        """Parse a bounded descriptor loop."""
        descriptors = []
        offset = 0

        while offset < len(data):
            if len(data) - offset < 2:
                raise SITParseError(
                    "Incomplete descriptor header."
                )

            tag = data[offset]
            payload_length = data[offset + 1]

            payload_start = offset + 2
            payload_end = payload_start + payload_length

            if payload_end > len(data):
                raise SITParseError(
                    "Descriptor 0x{:02X} exceeds loop boundary.".format(
                        tag
                    )
                )

            payload = data[payload_start:payload_end]

            if tag == 0x4D:
                descriptor = self._parse_short_event(tag, payload)
            elif tag == 0x4E:
                descriptor = self._parse_extended_event(tag, payload)
            elif tag == 0xD6:
                descriptor = self._parse_event_group(tag, payload)
            else:
                descriptor = SITDescriptor(tag=tag, payload=payload)

            descriptors.append(descriptor)
            offset = payload_end

        if offset != len(data):
            raise SITParseError(
                "Descriptor loop boundary mismatch."
            )

        return descriptors

    @staticmethod
    def _parse_short_event(tag, payload):
        if len(payload) < 5:
            raise SITParseError(
                "Short Event Descriptor is too short."
            )

        language = payload[0:3]
        offset = 3

        event_name_length = payload[offset]
        offset += 1

        event_name_end = offset + event_name_length

        if event_name_end >= len(payload):
            raise SITParseError(
                "Invalid Short Event Descriptor event name length."
            )

        event_name = payload[offset:event_name_end]
        offset = event_name_end

        text_length = payload[offset]
        offset += 1

        text_end = offset + text_length

        if text_end != len(payload):
            raise SITParseError(
                "Invalid Short Event Descriptor text length."
            )

        text = payload[offset:text_end]

        return ShortEventDescriptor(
            tag=tag,
            payload=payload,
            language=language,
            event_name=event_name,
            text=text,
        )

    @staticmethod
    def _parse_extended_event(tag, payload):
        if len(payload) < 6:
            raise SITParseError(
                "Extended Event Descriptor is too short."
            )

        descriptor_number = (payload[0] >> 4) & 0x0F
        last_descriptor_number = payload[0] & 0x0F
        language = payload[1:4]

        item_loop_length = payload[4]
        item_loop_start = 5
        item_loop_end = item_loop_start + item_loop_length

        if item_loop_end >= len(payload):
            raise SITParseError(
                "Extended Event item loop exceeds descriptor boundary."
            )

        items = []
        offset = item_loop_start

        while offset < item_loop_end:
            if item_loop_end - offset < 1:
                raise SITParseError(
                    "Missing item description length."
                )

            description_length = payload[offset]
            offset += 1

            description_end = offset + description_length

            if description_end >= item_loop_end:
                raise SITParseError(
                    "Item description exceeds item loop boundary."
                )

            description = payload[offset:description_end]
            offset = description_end

            value_length = payload[offset]
            offset += 1

            value_end = offset + value_length

            if value_end > item_loop_end:
                raise SITParseError(
                    "Item value exceeds item loop boundary."
                )

            value = payload[offset:value_end]
            offset = value_end

            items.append(
                ExtendedEventItem(
                    description=description,
                    value=value,
                )
            )

        if offset != item_loop_end:
            raise SITParseError(
                "Extended Event item loop length mismatch."
            )

        if item_loop_end >= len(payload):
            raise SITParseError(
                "Missing Extended Event text length."
            )

        text_length = payload[item_loop_end]
        text_start = item_loop_end + 1
        text_end = text_start + text_length

        if text_end != len(payload):
            raise SITParseError(
                "Extended Event text length mismatch."
            )

        text = payload[text_start:text_end]

        return ExtendedEventDescriptor(
            tag=tag,
            payload=payload,
            descriptor_number=descriptor_number,
            last_descriptor_number=last_descriptor_number,
            language=language,
            item_loop_length=item_loop_length,
            items=items,
            text=text,
        )

    @staticmethod
    def _parse_event_group(tag, payload):
        if not payload:
            raise SITParseError(
                "Event Group Descriptor is empty."
            )

        group_type = (payload[0] >> 4) & 0x0F
        event_count = payload[0] & 0x0F

        required_length = 1 + (event_count * 4)

        if len(payload) < required_length:
            raise SITParseError(
                "Event Group Descriptor event list is truncated."
            )

        events = []
        offset = 1

        for _ in range(event_count):
            service_id = (
                (payload[offset] << 8) | payload[offset + 1]
            )
            event_id = (
                (payload[offset + 2] << 8) | payload[offset + 3]
            )

            events.append(
                RelatedEvent(
                    service_id=service_id,
                    event_id=event_id,
                )
            )

            offset += 4

        private_data = payload[offset:]

        return EventGroupDescriptor(
            tag=tag,
            payload=payload,
            group_type=group_type,
            events=events,
            private_data=private_data,
        )
