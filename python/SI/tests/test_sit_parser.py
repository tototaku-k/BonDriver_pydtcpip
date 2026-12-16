import unittest
from pathlib import Path

from SI.SIT_Parser import SITParser


class TestSITParser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_path = Path(__file__).parent / "data" / "sit-section.bin"
        cls.data = fixture_path.read_bytes()
        cls.result = SITParser().parse(cls.data)

    def test_fixture_size(self):
        self.assertEqual(len(self.data), 1190)

    def test_section_header_and_crc(self):
        self.assertEqual(self.result.table_id, 0x7F)
        self.assertEqual(self.result.reserved_future_use, 0xFFFF)
        self.assertEqual(self.result.section_length, 1187)
        self.assertTrue(self.result.crc_valid)

    def test_transmission_descriptors(self):
        descriptors = self.result.transmission_descriptors

        self.assertEqual(len(descriptors), 3)
        self.assertEqual(
            [descriptor.tag for descriptor in descriptors],
            [0x63, 0xC2, 0xCD],
        )

    def test_service_structure(self):
        self.assertEqual(len(self.result.services), 1)

        service = self.result.services[0]
        self.assertEqual(service.service_id, 0x0410)
        self.assertEqual(service.running_status, 4)
        self.assertEqual(len(service.descriptors), 16)

    def test_short_event_descriptor(self):
        service = self.result.services[0]

        self.assertEqual(len(service.short_events), 1)

        event = service.short_events[0]
        self.assertEqual(event.language, b"jpn")
        self.assertEqual(len(event.event_name), 71)
        self.assertEqual(len(event.text), 135)

    def test_extended_event_descriptors(self):
        service = self.result.services[0]
        events = service.extended_events

        self.assertEqual(len(events), 6)
        self.assertEqual(
            [event.descriptor_number for event in events],
            [0, 1, 2, 3, 4, 5],
        )

        expected_item_loop_lengths = [228, 7, 230, 116, 48, 108]

        for index, event in enumerate(events):
            with self.subTest(descriptor_number=index):
                self.assertEqual(event.last_descriptor_number, 5)
                self.assertEqual(event.language, b"jpn")
                self.assertEqual(
                    event.item_loop_length,
                    expected_item_loop_lengths[index],
                )
                self.assertEqual(len(event.items), 1)
                self.assertEqual(event.text, b"")

                item = event.items[0]
                self.assertIsInstance(item.description, bytes)
                self.assertIsInstance(item.value, bytes)

    def test_event_group_descriptor(self):
        service = self.result.services[0]

        self.assertEqual(len(service.event_groups), 1)

        group = service.event_groups[0]
        self.assertEqual(group.group_type, 1)
        self.assertEqual(len(group.events), 2)

        self.assertEqual(
            [
                (event.service_id, event.event_id)
                for event in group.events
            ],
            [
                (0x0410, 0x2E84),
                (0x0411, 0x2E84),
            ],
        )

    def test_unknown_descriptors_are_preserved(self):
        transmission_tags = {
            descriptor.tag
            for descriptor in self.result.transmission_descriptors
        }
        service_tags = {
            descriptor.tag
            for descriptor in self.result.services[0].descriptors
        }

        self.assertIn(0x63, transmission_tags)
        self.assertIn(0xC2, transmission_tags)
        self.assertIn(0xCD, transmission_tags)
        self.assertIn(0xC4, service_tags)
        self.assertIn(0xC7, service_tags)
        self.assertIn(0xCE, service_tags)
        self.assertIn(0x85, service_tags)
        self.assertIn(0xC3, service_tags)

        for descriptor in (
            self.result.transmission_descriptors
            + self.result.services[0].descriptors
        ):
            self.assertIsInstance(descriptor.tag, int)
            self.assertIsInstance(descriptor.payload, bytes)


if __name__ == "__main__":
    unittest.main()