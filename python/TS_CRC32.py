"""MPEG-2 CRC-32 implementation for MPEG transport stream sections."""


def mpeg_crc32(data):
    """Calculate MPEG-2 CRC-32 (ISO/IEC 13818-1).

    Parameters:
        data: Bytes-like input.

    Returns:
        32-bit CRC value.
    """
    crc = 0xFFFFFFFF

    for byte in data:
        crc ^= byte << 24

        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF

    return crc
