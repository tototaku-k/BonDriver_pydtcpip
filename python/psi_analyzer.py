from mpeg_crc import mpeg_crc32 as _mpeg_crc32

class PSISectionAnalyzer:
    """Reassemble and inspect MPEG-TS PAT and PMT sections."""

    PACKET_SIZE = 188

    STREAM_TYPES = {
        0x01: "MPEG-1 Video",
        0x02: "MPEG-2 Video",
        0x03: "MPEG-1 Audio",
        0x04: "MPEG-2 Audio",
        0x0F: "AAC",
        0x11: "AAC LATM",
        0x1B: "H.264/AVC",
        0x24: "H.265/HEVC",
        0x81: "AC-3",
        0x87: "E-AC-3",
    }

    def __init__(self):
        self.buffers = {}
        self.pat_sections = 0
        self.pmt_sections = 0
        self.bad_crc_sections = 0
        self.pat_programs = {}
        self.pmts = {}
        self.other_sections = {}

    @staticmethod
    def mpeg_crc32(data):
        return _mpeg_crc32(data)

    def _process_section(self, pid, section):
        if len(section) < 3:
            return

        table_id = section[0]
        section_length = ((section[1] & 0x0F) << 8) | section[2]

        if len(section) != 3 + section_length:
            return

        if table_id not in (0x00, 0x02):
            self.other_sections[table_id] = (
                self.other_sections.get(table_id, 0) + 1
            )
            return

        if len(section) < 12:
            return

        crc_valid = self.mpeg_crc32(section) == 0

        if not crc_valid:
            self.bad_crc_sections += 1
            return

        if table_id == 0x00 and pid == 0x0000:
            self._parse_pat(section)

        elif table_id == 0x02:
            self._parse_pmt(pid, section)

    def _parse_pat(self, section):
        self.pat_sections += 1

        transport_stream_id = (
            (section[3] << 8) | section[4]
        )

        version = (section[5] >> 1) & 0x1F
        section_number = section[6]
        last_section_number = section[7]

        end = len(section) - 4

        for offset in range(8, end - 3, 4):
            program_number = (
                (section[offset] << 8) | section[offset + 1]
            )

            program_map_pid = (
                ((section[offset + 2] & 0x1F) << 8)
                | section[offset + 3]
            )

            # Program number 0 is the network PID, not a PMT.
            if program_number == 0:
                continue

            self.pat_programs[program_number] = {
                "pmt_pid": program_map_pid,
                "transport_stream_id": transport_stream_id,
                "version": version,
                "section_number": section_number,
                "last_section_number": last_section_number,
            }

    DESCRIPTOR_NAMES = {
        0x02: "Video Stream",
        0x03: "Audio Stream",
        0x05: "Registration",
        0x06: "Data Stream Alignment",
        0x09: "CA",
        0x0A: "ISO 639 Language",
        0x0E: "Maximum Bitrate",
        0x28: "AVC Video",
        0x2A: "AVC Timing HRD",
        0x38: "HEVC Video",
        0x40: "Network Name",
        0x41: "Service List",
        0x43: "Satellite Delivery",
        0x44: "Cable Delivery",
        0x48: "Service",
        0x4D: "Short Event",
        0x4E: "Extended Event",
        0x50: "Component",
        0x52: "Stream Identifier",
        0x53: "CA Identifier",
        0x54: "Content",
        0x55: "Parental Rating",
        0x59: "Subtitling",
        0x5A: "Terrestrial Delivery",
        0x5F: "Private Data Specifier",
        0x62: "Frequency List",
        0x66: "Data Content",
        0xC1: "Digital Copy Control",
        0xC2: "Audio Component",
        0xC4: "Data Component",
        0xC5: "Video Decode Control",
        0xC7: "Content Availability",
    }

    @classmethod
    def _parse_descriptors(cls, data):
        descriptors = []
        offset = 0

        while offset < len(data):
            if offset + 2 > len(data):
                return None

            tag = data[offset]
            length = data[offset + 1]
            start = offset + 2
            end = start + length

            if end > len(data):
                return None

            payload = bytes(data[start:end])

            descriptors.append({
                "tag": tag,
                "name": cls.DESCRIPTOR_NAMES.get(tag, "Unknown"),
                "length": length,
                "data": payload,
            })

            offset = end

        return descriptors

    def _parse_pmt(self, pid, section):
        if len(section) < 16:
            return

        program_number = (section[3] << 8) | section[4]
        version = (section[5] >> 1) & 0x1F

        pcr_pid = (
            ((section[8] & 0x1F) << 8) | section[9]
        )

        program_info_length = (
            ((section[10] & 0x0F) << 8) | section[11]
        )

        end = len(section) - 4

        if 12 + program_info_length > end:
            return

        program_descriptors = self._parse_descriptors(
            section[12:12 + program_info_length]
        )

        if program_descriptors is None:
            return

        offset = 12 + program_info_length
        streams = []

        while offset + 5 <= end:
            stream_type = section[offset]

            elementary_pid = (
                ((section[offset + 1] & 0x1F) << 8)
                | section[offset + 2]
            )

            es_info_length = (
                ((section[offset + 3] & 0x0F) << 8)
                | section[offset + 4]
            )

            descriptor_start = offset + 5
            descriptor_end = descriptor_start + es_info_length

            if descriptor_end > end:
                break

            descriptors = self._parse_descriptors(
                section[descriptor_start:descriptor_end]
            )

            if descriptors is None:
                return

            streams.append({
                "stream_type": stream_type,
                "stream_name": self.STREAM_TYPES.get(
                    stream_type,
                    "Unknown",
                ),
                "elementary_pid": elementary_pid,
                "es_info_length": es_info_length,
                "descriptors": descriptors,
            })

            offset = descriptor_end

        self.pmt_sections += 1

        self.pmts[program_number] = {
            "pmt_pid": pid,
            "version": version,
            "pcr_pid": pcr_pid,
            "program_info_length": program_info_length,
            "program_descriptors": program_descriptors,
            "streams": streams,
        }

    def _consume(self, pid, data, allow_start):
        buffer = self.buffers.setdefault(pid, bytearray())

        if not buffer and not allow_start:
            return

        buffer.extend(data)

        while buffer:
            if not buffer:
                break

            # 0xFF is PSI stuffing.
            if buffer[0] == 0xFF:
                buffer.clear()
                break

            if len(buffer) < 3:
                break

            section_length = (
                ((buffer[1] & 0x0F) << 8) | buffer[2]
            )

            total_length = 3 + section_length

            if section_length < 4 or total_length > 4096:
                buffer.clear()
                break

            if len(buffer) < total_length:
                break

            section = bytes(buffer[:total_length])
            del buffer[:total_length]

            self._process_section(pid, section)

            # A completed section can be followed by another section
            # in the same TS payload.
            allow_start = True

        if not buffer:
            self.buffers.pop(pid, None)

    def feed(self, data):
        packet_count = len(data) // self.PACKET_SIZE

        for index in range(packet_count):
            offset = index * self.PACKET_SIZE
            packet = data[offset:offset + self.PACKET_SIZE]

            if packet[0] != 0x47:
                continue

            if packet[1] & 0x80:
                continue

            pusi = bool(packet[1] & 0x40)
            pid = ((packet[1] & 0x1F) << 8) | packet[2]

            if pid != 0x0000 and pid not in {
                item["pmt_pid"]
                for item in self.pat_programs.values()
            }:
                continue

            adaptation_control = (packet[3] >> 4) & 0x03

            if adaptation_control in (0, 2):
                continue

            payload_offset = 4

            if adaptation_control == 3:
                adaptation_length = packet[4]
                payload_offset = 5 + adaptation_length

            if payload_offset >= self.PACKET_SIZE:
                continue

            payload = packet[payload_offset:]

            if not payload:
                continue

            if pusi:
                pointer = payload[0]

                if pointer + 1 > len(payload):
                    continue

                prefix = payload[1:1 + pointer]

                if prefix:
                    self._consume(pid, prefix, False)

                # A new section starts after the pointer field.
                self.buffers.pop(pid, None)
                remaining = payload[1 + pointer:]

                if remaining:
                    self._consume(pid, remaining, True)

            else:
                self._consume(pid, payload, False)

    def report(self):
        print("\n=== PSI section analysis ===")
        print("Valid PAT sections:", self.pat_sections)
        print("Valid PMT sections:", self.pmt_sections)
        print("Invalid PAT/PMT CRC sections:", self.bad_crc_sections)

        print("\nPAT programs:")

        if not self.pat_programs:
            print("  No valid PAT program entries found.")

        for program, item in sorted(self.pat_programs.items()):
            print(
                f"  Program={program} "
                f"PMT PID=0x{item['pmt_pid']:04X} "
                f"TSID=0x{item['transport_stream_id']:04X} "
                f"Version={item['version']}"
            )

        print("\nPMT details:")

        if not self.pmts:
            print("  No valid PMT sections found.")

        for program, item in sorted(self.pmts.items()):
            print(
                f"\n  Program={program} "
                f"PMT PID=0x{item['pmt_pid']:04X} "
                f"PCR PID=0x{item['pcr_pid']:04X} "
                f"Version={item['version']}"
            )

            if item["program_descriptors"]:
                print("    Program descriptors:")
                for descriptor in item["program_descriptors"]:
                    print(
                        f"      Tag=0x{descriptor['tag']:02X} "
                        f"{descriptor['name']} "
                        f"Length={descriptor['length']} "
                        f"Data={descriptor['data'].hex().upper()}"
                    )

            for stream in item["streams"]:
                print(
                    f"    Type=0x{stream['stream_type']:02X} "
                    f"{stream['stream_name']:16s} "
                    f"PID=0x{stream['elementary_pid']:04X} "
                    f"Descriptors={stream['es_info_length']}"
                )

                for descriptor in stream["descriptors"]:
                    print(
                        f"      Tag=0x{descriptor['tag']:02X} "
                        f"{descriptor['name']} "
                        f"Length={descriptor['length']} "
                        f"Data={descriptor['data'].hex().upper()}"
                    )

        if self.other_sections:
            print("\nOther table IDs:")
            for table_id, count in sorted(self.other_sections.items()):
                print(f"  Table ID=0x{table_id:02X}: {count}")
