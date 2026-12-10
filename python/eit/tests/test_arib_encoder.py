import unittest

from eit.arib_encoder import (
    AribEncodingError,
    encode_arib_text,
)


class AribEncoderTests(unittest.TestCase):

    def test_empty_string(self):
        self.assertEqual(encode_arib_text(""), b"")

    def test_ascii(self):
        self.assertEqual(
            encode_arib_text("ABC 123"),
            b"\x1b(JABC 123",
        )

    def test_hiragana(self):
        self.assertEqual(
            encode_arib_text("あ"),
            b"\x1b$B\x24\x22",
        )

    def test_character_set_switching(self):
        self.assertEqual(
            encode_arib_text("AあB"),
            b"\x1b(JA\x1b$B\x24\x22\x1b(JB",
        )

    def test_japanese_text(self):
        encoded = encode_arib_text("赤灯えれい")

        self.assertTrue(encoded.startswith(b"\x1b$B"))
        self.assertGreater(len(encoded), 3)

    def test_line_feed(self):
        self.assertEqual(
            encode_arib_text("A\nB"),
            b"\x1b(JA\x0aB",
        )

    def test_unsupported_emoji(self):
        with self.assertRaises(AribEncodingError):
            encode_arib_text("🈑")

    def test_unsupported_control_character(self):
        with self.assertRaises(AribEncodingError):
            encode_arib_text("A\tB")

    def test_non_string_input(self):
        with self.assertRaises(TypeError):
            encode_arib_text(123)


if __name__ == "__main__":
    unittest.main()