# BonDriver_pydtcpip

**An experimental BonDriver bridge that enables TVTest to receive and display live TV streams from compatible DLNA/DTCP-IP devices through pydtcpip.**

> [!WARNING]
> **EXPERIMENTAL SOFTWARE — FOR RESEARCH AND EXPERIMENTATION**
>
> This project is an unofficial, experimental implementation. It is not a production-ready application. Compatibility, stability, and reliability are not guaranteed.

## About

BonDriver_pydtcpip is an experimental BonDriver for [TVTest](https://github.com/DBCTRADO/TVTest) that acts as a bridge to pydtcpip, allowing TVTest to receive live transport streams from compatible DLNA/DTCP-IP devices.

It uses [pydtcpip](https://pypi.org/project/pydtcpip/), an unofficial Python implementation of DTCP-IP with DLNA/UPnP support, as its communication backend.

The primary purpose of this project is technical research and experimentation into integrating DTCP-IP streaming with the TVTest BonDriver interface.

This is an independent, unofficial project. It is not affiliated with, endorsed by, or certified by Sony, DTLA, or any other manufacturer or standards organization.

## Scope and Supported Use

BonDriver_pydtcpip is an experimental BonDriver implementation primarily intended for real-time TV viewing through TVTest using compatible DLNA/DTCP-IP devices.

The primary purpose of this project is to enable live TV streaming from supported devices to TVTest.

The following uses are outside the scope of this project and are not officially supported:

- Recording and integration with recording applications.
- Tuner sharing or network streaming through applications such as Spinel.
- Multi-client access or simultaneous streaming to multiple applications.
- Integration with other applications or services beyond the intended TVTest environment.

Although some of these uses may be technically possible, they are not design goals and will not be actively developed, tested, or supported.

This project focuses on experimental real-time viewing functionality rather than providing a general-purpose streaming or recording solution.

### 4K/8K Broadcast Not Support

4K/8K satellite broadcasting (ISDB-S3) is outside the scope of this project.

The developer does not have the equipment required to receive and test 4K/8K broadcasts. Therefore, support for these broadcasts is neither implemented nor tested, and no compatibility or operational guarantees are provided.

Investigation, development, and troubleshooting related to ISDB-S3, MMT/TLV, and 4K/8K broadcast reception are outside the scope of this project.

## Project Goals

- Explore DTCP-IP streaming reception through pydtcpip.
- Integrate the pydtcpip library with the TVTest BonDriver interface.
- Investigate the interaction between DLNA device discovery, DTCP-IP communication, and local transport stream delivery.
- Provide an implementation that can be inspected, studied, modified, and extended by other developers.

Technical discussion, experimentation, compatibility testing, and code contributions are welcome.

## Experimental Status

This project is under development.

- Only the Sony SIE nasne CECH-ZNR1J has been tested by the author.
- DLNA discovery and ContentDirectory root browsing have been confirmed.
- Other nasne models and DTCP-IP devices have not been verified.
- Interfaces, implementation details, and configuration may change.
- Stability, reliability, and compatibility are not guaranteed.
- Prebuilt binaries are distributed through GitHub Releases.

Use this software at your own risk and only in environments where you are authorized to access the relevant devices and content.

## Requirements

- Windows 10 x64 / Windows 11
- TVTest x64
- Python 3.10 or later (tested with Python 3.14.10)
- [pydtcpip](https://pypi.org/project/pydtcpip/)
- A compatible DTCP-IP streaming device supported by pydtcpip and accessible over the local network

Install pydtcpip:

Original
```powershell
py -m pip install pydtcpip
```

Mirror
```powershell
py -m pip install "git+https://github.com/tototaku-k/pydtcpip_mirror.git"
```

Python must be accessible through `PATH`, or its executable path must be specified in the configuration file.

## Tested Environment

| Component | Tested environment |
|---|---|
| OS | Windows 11 |
| TVTest | [0.10.0-261205](https://github.com/tsukumijima/DTV-Builds/blob/master/TVTest-0.10.0-261205.zip) |
| Python | 3.14.10 |
| pydtcpip | 1.0.3 |
| Device | Sony SIE nasne CECH-ZNR1J |
| Compiler | Visual Studio 2026 / MSVC x64 |

These are the author's test results, not a statement of general compatibility.

## pydtcpip Credentials

pydtcpip requires a certificate and private key for DTCP-IP authentication.

Create or edit the following file:

`%APPDATA%\pydtcpip\credentials.env`

Set the following environment variables in the file:

```env
PYDTCPIP_CERTIFICATE=<your certificate value>
PYDTCPIP_PRIVATE_KEY=<your private key value>
```
Replace the placeholders with your own certificate and private key values.

Important: Do not share or publish your certificate or private key. These credentials are private and must be kept secure.

## Installation

The intended deployment consists of:

- `BonDriver_pydtcpip.dll`
- `BonDriver_pydtcpip.ini`

1. Download the latest release ZIP from GitHub Releases.
2. Extract the ZIP archive.
3. Copy the BonDriver_pydtcpip folder into the TVTest BonDriver directory.
4. Install Python and pydtcpip.
5. Configure the pydtcpip certificate and private key in `credentials.env`.
6. Configure the connection to your DTCP-IP device in the INI file.
7. Select BonDriver_pydtcpip in TVTest.

## Configuration

Edit `BonDriver_pydtcpip.ini` to match your environment.

### Connection

```ini
[Connection]
Host=192.168.x.x
;DlnaPort=58888
;StreamPort=58890
```

Set `Host` to the IP address or hostname of your DTCP-IP device.
The default value `192.168.x.x` is a placeholder and must be replaced with the actual address of your DTCP-IP device before use.

### Live tuner paths

```ini
[LiveTuner]
;地上波
;GR=0/video/LiveTuner/DTTB
;BS
;BS=0/video/LiveTuner/BS
;CS
;CS=0/video/LiveTuner/CS
```

These are example LiveTuner resource paths for Sony nasne devices.
If you are using a different device, check its DLNA resources and replace these values with the corresponding LiveTuner resource paths for terrestrial, BS, and 110-degree CS broadcasting, if available.
The resource paths may vary depending on the device and its firmware.

### Local server

```ini
[LocalServer]
ControlPort=47621
TsPort=47622
```

These ports are used for local communication between the BonDriver and its receiver process.

### Python executable

```ini
[Python]
Executable=
```

Leave this value empty to search for Python through `PATH`, or specify the full path to `python.exe`.

### Debug logging

```ini
[Debug]
Enabled=false
```

Set this value to `true` to enable debug logging.

## Building from Source

Build instructions are available in [BUILDING.md](BUILDING.md).

The project uses MSVC x64 and the Windows SDK. The Python receiver script is embedded in the DLL as a resource.

## Project Structure

```text
BonDriver_pydtcpip/
|-- .editorconfig
|-- .gitattributes
|-- .gitignore
|-- BUILDING.md
|-- BonDriver_pydtcpip.ini
|-- LICENSE
|-- README.md
|-- THIRD_PARTY_NOTICES.md
|-- python/
|   |-- M2TS_Parser.py
|   |-- PSI_Parser.py
|   |-- TS_CRC32.py
|   |-- diagnose_stream_qualities.py
|   |-- pydtcpipReceiver.py
|   \-- SI/
|       |-- EIT_Parser.py
|       \-- SIT_Parser.py
|-- resources/
|   \-- BonDriver_pydtcpip.rc
|-- scripts/
|   \-- build.ps1
|-- src/
|   |-- BonDriver_pydtcpip.cpp
|   |-- BonDriver_pydtcpip.h
|   |-- IBonDriver.h
|   |-- IBonDriver2.h
|   |-- IniConfig.cpp
|   |-- IniConfig.h
|   |-- PythonProcess.cpp
|   |-- PythonProcess.h
|   |-- TcpControlClient.cpp
|   |-- TcpControlClient.h
|   |-- TcpTsReceiver.cpp
|   |-- TcpTsReceiver.h
|   |-- TsRingBuffer.cpp
|   |-- TsRingBuffer.h
\-- third_party/
    \-- nlohmann/
        \-- json.hpp
```

## Contributing

This project is intended to be inspectable and extensible.

Contributions are welcome, especially:

- Compatibility testing with additional DTCP-IP devices and nasne models.
- Investigation of DLNA and DTCP-IP behavior.
- Improvements to streaming stability and error handling.
- Code improvements, documentation, and reproducible test results.

When reporting compatibility issues, please include the device model, software environment, and relevant logs. Do not include private credentials or sensitive device information.

## Legal Notice

DTCP-IP is subject to its own technical specifications, patent rights, and licensing requirements. This project does not grant any rights or licenses to use third-party patents, trademarks, or other intellectual property.

This project does not implement mechanisms intended to bypass or circumvent DRM or other content protection measures. It is designed to receive and handle streams through the supported DLNA/DTCP-IP functionality of compatible devices.

All trademarks, product names, and other related names mentioned in this project belong to their respective owners.

Users are responsible for ensuring that their use of this software complies with applicable laws, regulations, and the terms governing their devices and content.

## License

Original code in this project is released under the MIT License. See [LICENSE](LICENSE).

Third-party components and interface headers retain their respective origins and applicable terms. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Acknowledgements

This project is made possible by [pydtcpip](https://pypi.org/project/pydtcpip/), created by [tsukumijima](https://github.com/tsukumijima/).

I would like to express my sincere gratitude to tsukumijima for developing and sharing pydtcpip, and for providing valuable technical information that contributed to the development of pydtcpip 1.0.2.

The work on pydtcpip has provided an important foundation for this project. I deeply respect and appreciate the author's work.
