# BonDriver_pydtcpip v0.0.2

## Overview

This release introduces current program information retrieval through the nasne DLNA interface, periodic metadata updates, and experimental MPEG-TS EIT generation components.

## Added

### Current Program Information

- Added the `GET_CURRENT_PROGRAM` control command.
- Retrieve current program metadata through the DLNA ContentDirectory interface.
- Transfer program information from the Python receiver to the C++ BonDriver.
- Store current program information in the C++ driver.
- Added periodic program information refresh at 60-second intervals.
- Added thread synchronization and shutdown handling for the refresh process.
- Program information retrieval failures do not prevent channel selection from succeeding.

### MPEG-TS and EIT Components

- Added a shared MPEG-2 CRC-32 implementation.
- Added an experimental EIT section generator.
- Added an ARIB character encoder supporting a limited character set.
- Added MPEG-TS packetization for generated EIT sections.
- Added PSI analysis and stream diagnostic utilities.

### Build System

- Added a PowerShell build script.
- Added build documentation.
- Explicitly configured UTF-8 source encoding for MSVC.

## Experimental Status and Limitations

The EIT components are not yet integrated into the live transport stream pipeline.

Native EPG display and program information display in TVTest have not been verified.

The current ARIB encoder supports only a subset of the required character encoding and must not be considered a complete ARIB STD-B24 implementation.

Compatibility with devices other than the Sony nasne CECH-ZNR1J has not been verified.

## Validation

- Python unit tests: 35 passed.
- x64 DLL build: successful.
- Release package contents: verified.
- Packaged DLL size and SHA-256: verified against the build output.

## Package Contents

- `BonDriver_pydtcpip.dll`
- `BonDriver_pydtcpip.ini`
- `LICENSE`
- `THIRD_PARTY_NOTICES.md`

## Tested Environment

- OS: Windows 11
- TVTest: 0.10.0-260730
- Python: 3.14.10
- pydtcpip: 1.0.3
- Device: Sony nasne CECH-ZNR1J
- Compiler: Visual Studio 2026 / MSVC x64

## Notes

This is an early development release. Interfaces, implementation details, and configuration may change in future versions.