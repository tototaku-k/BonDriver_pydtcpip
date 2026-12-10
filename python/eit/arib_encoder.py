"""ARIB STD-B24 text encoder.

Supported subset:
- ARIB alphanumeric set (G0 designation)
- JIS X 0208 Kanji set (G0 designation)
- LF control character

This module intentionally rejects unsupported characters rather than
silently replacing them.
"""

from __future__ import annotations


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