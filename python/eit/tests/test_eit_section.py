import unittest
from datetime import datetime, timezone

from eit.eit_section import (
    EITGenerationError,
    TABLE_ID_EIT_PF_ACTUAL,
    build_eit_section,
)
from mpeg_crc import mpeg_crc32


class EITSectionTests(unittest.TestCase):

    def setUp(self):
        self.channel = {
            "nid": 4,
            "tsid": 1024,
            "sid": 1032,
        }

        self.program = {
            "title": "テスト番組",
            "scheduled_start_time": "2026-12-11T00:00:00+09:00",
            "scheduled_end_time": "2026-12-11T00:30:00+09:00",
            "description": "番組の説明です。",
            "long_description": "詳しい番組内容です。",
        }

        self.now = datetime(
            2026, 12, 10, 15, 5, 0,
            tzinfo=timezone.utc,
        )

    def test_table_id(self):
        section = build_eit_section(
            self.channel, self.program, now=self.now
        )
        self.assertEqual(section[0], TABLE_ID_EIT_PF_ACTUAL)

    def test_section_length(self):
        section = build_eit_section(
            self.channel, self.program, now=self.now
        )
        declared = ((section[1] & 0x0F) << 8) | section[2]
        self.assertEqual(declared, len(section) - 3)

    def test_crc(self):
        section = build_eit_section(
            self.channel, self.program, now=self.now
        )
        self.assertEqual(mpeg_crc32(section), 0)

    def test_service_identity(self):
        section = build_eit_section(
            self.channel, self.program, now=self.now
        )
        self.assertEqual(int.from_bytes(section[3:5], "big"), 1032)
        self.assertEqual(int.from_bytes(section[8:10], "big"), 1024)
        self.assertEqual(int.from_bytes(section[10:12], "big"), 4)

    def test_descriptor_tags(self):
        section = build_eit_section(
            self.channel, self.program, now=self.now
        )
        self.assertIn(b"\x4D", section)
        self.assertIn(b"\x4E", section)

    def test_running_status(self):
        section = build_eit_section(
            self.channel, self.program, now=self.now
        )
        # Event begins at offset 14. Running status is in event byte 10.
        self.assertEqual((section[24] >> 5) & 0x07, 4)

    def test_future_program_status(self):
        future_now = datetime(
            2026, 12, 11, 0, 0, 0,
            tzinfo=timezone.utc,
        )
        section = build_eit_section(
            self.channel, self.program, now=future_now
        )
        self.assertEqual((section[24] >> 5) & 0x07, 1)

    def test_unsupported_emoji_is_rejected(self):
        program = dict(self.program)
        program["title"] = "番組🈑"

        with self.assertRaises(UnicodeError):
            build_eit_section(
                self.channel, program, now=self.now
            )

    def test_timezone_is_required(self):
        program = dict(self.program)
        program["scheduled_start_time"] = "2026-12-11T00:00:00"

        with self.assertRaises(EITGenerationError):
            build_eit_section(
                self.channel, program, now=self.now
            )

    def test_end_before_start_is_rejected(self):
        program = dict(self.program)
        program["scheduled_end_time"] = "2026-12-10T23:00:00+09:00"

        with self.assertRaises(EITGenerationError):
            build_eit_section(
                self.channel, program, now=self.now
            )

    def test_long_description_fragmentation(self):
        program = dict(self.program)
        program["long_description"] = "あ" * 200

        section = build_eit_section(
            self.channel, program, now=self.now
        )

        # More than one extended_event_descriptor should be present.
        self.assertGreater(section.count(b"\x4E"), 1)

    def test_oversized_description_is_rejected(self):
        program = dict(self.program)
        program["long_description"] = "あ" * 5000

        with self.assertRaises(EITGenerationError):
            build_eit_section(
                self.channel, program, now=self.now
            )


if __name__ == "__main__":
    unittest.main()