
# Building from Source

This document explains how to build `BonDriver_pydtcpip.dll` from source.

## Requirements

- Windows 10 x64 / Windows 11
- Visual Studio with the MSVC x64 build tools
- Windows SDK
- PowerShell

The build process has been tested with Visual Studio 2026 Community and its MSVC x64 toolchain.

When installing Visual Studio, select the **Desktop development with C++** workload, including the MSVC x64 build tools and a Windows SDK.

## Repository Contents

- `src/` - C++ source files
- `resources/BonDriver_pydtcpip.rc` - resource definition
- `python/pydtcpipReceiver.py` - Python receiver embedded in the DLL
- `third_party/nlohmann/json.hpp` - bundled third-party header
- `scripts/build.ps1` - build script

The Python receiver is embedded in the DLL as a Windows resource.

## Build

1. Clone or download the repository.
2. Open an x64 Developer PowerShell for Visual Studio.
3. Change to the repository directory.
4. Run the build script:

```powershell
.\scripts\build.ps1
```

The script compiles the C++ sources, compiles the embedded Python resource, and links the DLL.

By default, the output is:

`build/release/BonDriver_pydtcpip.dll`

To specify another output directory, run:

```powershell
.\scripts\build.ps1 -OutputDirectory "build/my-build"
```

The build script requires `cl.exe`, `rc.exe`, and `link.exe` to be available in the environment.

## Runtime Requirements

Python is not required to build the DLL because the receiver script is embedded as a resource.

Python and the `pydtcpip` package are required when running the driver. Refer to the main [README](README.md) for runtime requirements and configuration.

## Notes

- The build script targets x64.
- Intermediate object and resource files are generated in the output directory.
- Only the resulting DLL is required for normal driver installation.
