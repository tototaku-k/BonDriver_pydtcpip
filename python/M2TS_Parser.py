"""192-byte M2TS transport stream parser."""


class M2TSParser:
    """
    192-byte M2TS packet:
        4-byte M2TS header
        188-byte MPEG-TS packet
    """

    PACKET_SIZE = 192
    TS_OFFSET = 4
    TS_SIZE = 188

    def __init__(self):
        self.buffer = bytearray()
        self.synced = False
        self.total_packets = 0

    def feed(self, data):
        self.buffer.extend(data)
        output = bytearray()

        while True:
            if not self.synced:
                last_start = len(self.buffer) - (
                    self.TS_OFFSET + self.PACKET_SIZE * 2 + 1
                )

                found = None

                for pos in range(max(0, last_start + 1)):
                    if (
                        self.buffer[pos + 4] == 0x47
                        and self.buffer[pos + 196] == 0x47
                        and self.buffer[pos + 388] == 0x47
                    ):
                        found = pos
                        break

                if found is None:
                    keep = self.TS_OFFSET + self.PACKET_SIZE * 2

                    if len(self.buffer) > keep:
                        del self.buffer[:-keep]

                    break

                if found > 0:
                    del self.buffer[:found]

                self.synced = True

            while self.synced and len(self.buffer) >= self.PACKET_SIZE:
                if self.buffer[self.TS_OFFSET] != 0x47:
                    self.synced = False
                    del self.buffer[0]
                    break

                output.extend(
                    self.buffer[
                        self.TS_OFFSET:
                        self.TS_OFFSET + self.TS_SIZE
                    ]
                )

                del self.buffer[:self.PACKET_SIZE]
                self.total_packets += 1

            # Critical: do not repeat the outer loop when fewer than
            # 192 bytes remain after processing complete packets.
            if self.synced and len(self.buffer) < self.PACKET_SIZE:
                break

        return bytes(output)
