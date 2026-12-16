import unittest

from TS_CRC32 import mpeg_crc32
from PSI_Parser import PSISectionAnalyzer


def append_crc(section):
    crc = mpeg_crc32(section)
    return section + crc.to_bytes(4, "big")


def make_pat(entries, transport_stream_id=0x1234, version=3,
             section_number=0, last_section_number=0):
    body = bytearray()

    body.extend(transport_stream_id.to_bytes(2, "big"))
    body.append(0xC1 | ((version & 0x1F) << 1))
    body.append(section_number)
    body.append(last_section_number)

    for program_number, pid in entries:
        body.extend(program_number.to_bytes(2, "big"))
        body.append(0xE0 | ((pid >> 8) & 0x1F))
        body.append(pid & 0xFF)

    section_length = len(body) + 4
    section = bytearray([
        0x00,
        0xB0 | ((section_length >> 8) & 0x0F),
        section_length & 0xFF,
    ])
    section.extend(body)

    return append_crc(bytes(section))


def make_pmt(program_number=1, pcr_pid=0x0101, version=2,
             program_descriptors=b"", streams=None):
    if streams is None:
        streams = [
            (0x1B, 0x0101, b""),
            (0x0F, 0x0102, b""),
        ]

    body = bytearray()
    body.extend(program_number.to_bytes(2, "big"))
    body.append(0xC1 | ((version & 0x1F) << 1))
    body.append(0x00)
    body.append(0x00)

    body.append(0xE0 | ((pcr_pid >> 8) & 0x1F))
    body.append(pcr_pid & 0xFF)

    body.append(0xF0 | ((len(program_descriptors) >> 8) & 0x0F))
    body.append(len(program_descriptors) & 0xFF)
    body.extend(program_descriptors)

    for stream_type, elementary_pid, descriptors in streams:
        body.append(stream_type)
        body.append(0xE0 | ((elementary_pid >> 8) & 0x1F))
        body.append(elementary_pid & 0xFF)
        body.append(0xF0 | ((len(descriptors) >> 8) & 0x0F))
        body.append(len(descriptors) & 0xFF)
        body.extend(descriptors)

    section_length = len(body) + 4
    section = bytearray([
        0x02,
        0xB0 | ((section_length >> 8) & 0x0F),
        section_length & 0xFF,
    ])
    section.extend(body)

    return append_crc(bytes(section))


def make_ts_packet(pid, payload, pusi=False, pointer=0,
                   tei=False, sync=0x47, adaptation_length=None,
                   exact_payload=False):
    packet = bytearray([0xFF] * 188)
    packet[0] = sync
    packet[1] = ((0x80 if tei else 0)
                 | (0x40 if pusi else 0)
                 | ((pid >> 8) & 0x1F))
    packet[2] = pid & 0xFF

    if exact_payload and adaptation_length is None:
        adaptation_length = (
            183 - len(payload) - (1 if pusi else 0)
        )

    if adaptation_length is None:
        packet[3] = 0x10
        payload_offset = 4
    else:
        packet[3] = 0x30
        packet[4] = adaptation_length
        payload_offset = 5 + adaptation_length

    if pusi:
        payload = bytes([pointer]) + payload

    available = 188 - payload_offset
    packet[payload_offset:payload_offset + min(len(payload), available)] = (
        payload[:available]
    )

    return bytes(packet)


class PSIParserTests(unittest.TestCase):

    def setUp(self):
        self.parser = PSISectionAnalyzer()

    def feed_pat(self, entries=None):
        if entries is None:
            entries = [(1, 0x0100)]

        section = make_pat(entries)
        self.parser.feed(make_ts_packet(0x0000, section, pusi=True))
        return section

    def test_initial_state(self):
        self.assertEqual(self.parser.buffers, {})
        self.assertEqual(self.parser.pat_sections, 0)
        self.assertEqual(self.parser.pmt_sections, 0)
        self.assertEqual(self.parser.bad_crc_sections, 0)
        self.assertEqual(self.parser.pat_programs, {})
        self.assertEqual(self.parser.pmts, {})
        self.assertEqual(self.parser.other_sections, {})

    def test_pat_parses_program_and_metadata(self):
        self.feed_pat([(1, 0x0100)])

        self.assertEqual(self.parser.pat_sections, 1)
        self.assertEqual(
            self.parser.pat_programs[1],
            {
                "pmt_pid": 0x0100,
                "transport_stream_id": 0x1234,
                "version": 3,
                "section_number": 0,
                "last_section_number": 0,
            },
        )

    def test_pat_skips_program_zero(self):
        self.feed_pat([(0, 0x0010), (1, 0x0100)])

        self.assertNotIn(0, self.parser.pat_programs)
        self.assertEqual(self.parser.pat_programs[1]["pmt_pid"], 0x0100)

    def test_pat_parses_multiple_programs(self):
        self.feed_pat([(1, 0x0100), (2, 0x0101), (3, 0x0102)])

        self.assertEqual(len(self.parser.pat_programs), 3)
        self.assertEqual(self.parser.pat_programs[2]["pmt_pid"], 0x0101)
        self.assertEqual(self.parser.pat_programs[3]["pmt_pid"], 0x0102)

    def test_pmt_parses_streams(self):
        self.feed_pat([(1, 0x0100)])

        section = make_pmt(
            program_number=1,
            pcr_pid=0x0101,
            streams=[
                (0x1B, 0x0101, b""),
                (0x0F, 0x0102, b""),
            ],
        )
        self.parser.feed(
            make_ts_packet(0x0100, section, pusi=True)
        )

        self.assertEqual(self.parser.pmt_sections, 1)

        pmt = self.parser.pmts[1]
        self.assertEqual(pmt["pmt_pid"], 0x0100)
        self.assertEqual(pmt["pcr_pid"], 0x0101)
        self.assertEqual(pmt["version"], 2)
        self.assertEqual(len(pmt["streams"]), 2)
        self.assertEqual(pmt["streams"][0]["stream_name"], "H.264/AVC")
        self.assertEqual(pmt["streams"][0]["elementary_pid"], 0x0101)
        self.assertEqual(pmt["streams"][1]["stream_name"], "AAC")
        self.assertEqual(pmt["streams"][1]["elementary_pid"], 0x0102)

    def test_pmt_parses_program_and_stream_descriptors(self):
        self.feed_pat([(1, 0x0100)])

        program_descriptors = bytes([0x05, 4]) + b"TEST"
        stream_descriptors = bytes([0x0A, 3, 0x6A, 0x70, 0x00])

        section = make_pmt(
            program_descriptors=program_descriptors,
            streams=[(0x1B, 0x0101, stream_descriptors)],
        )
        self.parser.feed(
            make_ts_packet(0x0100, section, pusi=True)
        )

        pmt = self.parser.pmts[1]

        self.assertEqual(pmt["program_descriptors"][0]["tag"], 0x05)
        self.assertEqual(pmt["program_descriptors"][0]["name"], "Registration")
        self.assertEqual(pmt["program_descriptors"][0]["data"], b"TEST")

        descriptor = pmt["streams"][0]["descriptors"][0]
        self.assertEqual(descriptor["tag"], 0x0A)
        self.assertEqual(descriptor["name"], "ISO 639 Language")
        self.assertEqual(descriptor["data"], bytes([0x6A, 0x70, 0x00]))

    def test_descriptor_parser_preserves_unknown_descriptor(self):
        result = PSISectionAnalyzer._parse_descriptors(
            bytes([0xEE, 2, 0x12, 0x34])
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["tag"], 0xEE)
        self.assertEqual(result[0]["name"], "Unknown")
        self.assertEqual(result[0]["length"], 2)
        self.assertEqual(result[0]["data"], bytes([0x12, 0x34]))

    def test_descriptor_parser_rejects_truncated_header(self):
        self.assertIsNone(
            PSISectionAnalyzer._parse_descriptors(bytes([0x05]))
        )

    def test_descriptor_parser_rejects_truncated_payload(self):
        self.assertIsNone(
            PSISectionAnalyzer._parse_descriptors(
                bytes([0x05, 4, 0x41, 0x42])
            )
        )

    def test_bad_crc_is_counted_and_ignored(self):
        section = bytearray(make_pat([(1, 0x0100)]))
        section[-1] ^= 0x01

        self.parser.feed(
            make_ts_packet(0x0000, bytes(section), pusi=True)
        )

        self.assertEqual(self.parser.bad_crc_sections, 1)
        self.assertEqual(self.parser.pat_sections, 0)
        self.assertEqual(self.parser.pat_programs, {})

    def test_other_table_id_is_counted(self):
        section = bytes([0x42, 0xB0, 0x04, 0, 0, 0, 0])
        self.parser._process_section(0x0020, section)

        self.assertEqual(self.parser.other_sections, {0x42: 1})

    def test_reassembles_fragmented_pat(self):
        section = make_pat([(1, 0x0100)])
        split = 7

        first = make_ts_packet(
            0x0000, section[:split], pusi=True,
            exact_payload=True
        )
        second = make_ts_packet(
            0x0000, section[split:], pusi=False,
            exact_payload=True
        )

        self.parser.feed(first)
        self.assertEqual(self.parser.pat_sections, 0)

        self.parser.feed(second)
        self.assertEqual(self.parser.pat_sections, 1)
        self.assertIn(1, self.parser.pat_programs)

    def test_processes_multiple_sections_in_one_payload(self):
        first = make_pat([(1, 0x0100)])
        second = make_pat([(2, 0x0101)], transport_stream_id=0x5678)

        packet = make_ts_packet(
            0x0000, first + second, pusi=True
        )
        self.parser.feed(packet)

        self.assertEqual(self.parser.pat_sections, 2)
        self.assertIn(1, self.parser.pat_programs)
        self.assertIn(2, self.parser.pat_programs)

    def test_pointer_field_completes_previous_section(self):
        first = make_pat([(1, 0x0100)])
        second = make_pat([(2, 0x0101)], transport_stream_id=0x5678)

        split = 7
        self.parser.feed(
            make_ts_packet(
                0x0000, first[:split], pusi=True,
                exact_payload=True
            )
        )

        continuation = first[split:]
        payload = continuation + second

        self.parser.feed(
            make_ts_packet(
                0x0000,
                payload,
                pusi=True,
                pointer=len(continuation),
                exact_payload=True
            )
        )

        self.assertEqual(self.parser.pat_sections, 2)
        self.assertIn(1, self.parser.pat_programs)
        self.assertIn(2, self.parser.pat_programs)

    def test_ignores_invalid_sync_byte(self):
        section = make_pat([(1, 0x0100)])
        self.parser.feed(
            make_ts_packet(0x0000, section, pusi=True, sync=0x00)
        )

        self.assertEqual(self.parser.pat_sections, 0)

    def test_ignores_transport_error_indicator(self):
        section = make_pat([(1, 0x0100)])
        self.parser.feed(
            make_ts_packet(0x0000, section, pusi=True, tei=True)
        )

        self.assertEqual(self.parser.pat_sections, 0)

    def test_ignores_adaptation_only_packet(self):
        packet = bytearray([0xFF] * 188)
        packet[0] = 0x47
        packet[1] = 0x40
        packet[2] = 0x00
        packet[3] = 0x20
        packet[4] = 183

        self.parser.feed(bytes(packet))

        self.assertEqual(self.parser.pat_sections, 0)

    def test_handles_adaptation_field_with_payload(self):
        section = make_pat([(1, 0x0100)])
        packet = make_ts_packet(
            0x0000,
            section,
            pusi=True,
            adaptation_length=3,
        )

        self.parser.feed(packet)

        self.assertEqual(self.parser.pat_sections, 1)
        self.assertIn(1, self.parser.pat_programs)

    def test_ignores_trailing_incomplete_ts_packet(self):
        section = make_pat([(1, 0x0100)])
        packet = make_ts_packet(0x0000, section, pusi=True)

        self.parser.feed(packet[:100])

        self.assertEqual(self.parser.pat_sections, 0)

    def test_ignores_pmt_until_pat_identifies_pid(self):
        section = make_pmt()
        self.parser.feed(
            make_ts_packet(0x0100, section, pusi=True)
        )

        self.assertEqual(self.parser.pmt_sections, 0)
        self.assertEqual(self.parser.pmts, {})


if __name__ == "__main__":
    unittest.main()