[CmdletBinding()]
param(
    [string]$OutputDirectory = "build\release"
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot

$SourceDirectory = Join-Path $ProjectRoot "src"
$ResourceDirectory = Join-Path $ProjectRoot "resources"

if ([System.IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputPath = [System.IO.Path]::GetFullPath($OutputDirectory)
}
else {
    $OutputPath = [System.IO.Path]::GetFullPath(
        (Join-Path $ProjectRoot $OutputDirectory)
    )
}

$Sources = @(
    "BonDriver_pydtcpip.cpp"
    "IniConfig.cpp"
    "PythonProcess.cpp"
    "TcpControlClient.cpp"
    "TcpTsReceiver.cpp"
    "TsRingBuffer.cpp"
)

$ResourceFile = Join-Path $ResourceDirectory "BonDriver_pydtcpip.rc"
$ResourceOutput = Join-Path $OutputPath "BonDriver_pydtcpip.res"
$DllOutput = Join-Path $OutputPath "BonDriver_pydtcpip.dll"
$PdbOutput = Join-Path $OutputPath "BonDriver_pydtcpip.pdb"
$CompilerPdbOutput = Join-Path $OutputPath "BonDriver_pydtcpip.compile.pdb"

Write-Host "=== BonDriver_pydtcpip build ===" -ForegroundColor Cyan
Write-Host "Project: $ProjectRoot"
Write-Host "Output : $OutputPath"

# Check required build tools.
foreach ($Tool in @("cl.exe", "rc.exe", "link.exe")) {
    if (-not (Get-Command $Tool -ErrorAction SilentlyContinue)) {
        throw "$Tool was not found. Run this script from an x64 Visual Studio Developer PowerShell."
    }
}

# Check source files.
foreach ($Source in $Sources) {
    $Path = Join-Path $SourceDirectory $Source

    if (-not (Test-Path $Path -PathType Leaf)) {
        throw "Source file not found: $Path"
    }
}

if (-not (Test-Path $ResourceFile -PathType Leaf)) {
    throw "Resource file not found: $ResourceFile"
}

$EmbeddedPythonFiles = @(
    "python\pydtcpipReceiver.py"
    "python\M2TS_Parser.py"
    "python\TS_CRC32.py"
    "python\TS_Injector.py"
    "python\SI\EIT_Parser.py"
    "python\SI\SIT_Parser.py"
)

foreach ($RelativePath in $EmbeddedPythonFiles) {
    $EmbeddedPath = Join-Path $ProjectRoot $RelativePath

    if (-not (Test-Path $EmbeddedPath -PathType Leaf)) {
        throw "Embedded Python module was not found: $EmbeddedPath"
    }
}

if (-not (Test-Path (Join-Path $ProjectRoot "third_party\nlohmann\json.hpp") -PathType Leaf)) {
    throw "Required third-party header was not found."
}

New-Item -ItemType Directory -Path $OutputPath -Force |
    Out-Null

# Compile C++ sources.
$Objects = @()

foreach ($Source in $Sources) {
    $SourcePath = Join-Path $SourceDirectory $Source
    $ObjectName = [System.IO.Path]::ChangeExtension($Source, ".obj")
    $ObjectPath = Join-Path $OutputPath $ObjectName

    Write-Host "`n=== Compiling $Source ===" -ForegroundColor Yellow

    $CompileArgs = @(
        "/nologo"
        "/c"
        "/std:c++17"
       "/utf-8"
        "/EHsc"
        "/MD"
        "/O2"
        "/Zi"
        "/Fd$CompilerPdbOutput"
        "/DUNICODE"
        "/D_UNICODE"
        "/I$SourceDirectory"
        "/I$(Join-Path $ProjectRoot 'third_party')"
        "/Fo$ObjectPath"
        $SourcePath
    )

    & cl.exe @CompileArgs

    if ($LASTEXITCODE -ne 0) {
        throw "C++ compilation failed: $Source"
    }

    $Objects += $ObjectPath
}

# Compile embedded Python resource.
Write-Host "`n=== Compiling Python resource ===" -ForegroundColor Yellow

Push-Location $ResourceDirectory
try {
    & rc.exe /nologo "/I$SourceDirectory" "/fo$ResourceOutput" "BonDriver_pydtcpip.rc"

    if ($LASTEXITCODE -ne 0) {
        throw "Resource compilation failed."
    }
}
finally {
    Pop-Location
}

# Link DLL.
Write-Host "`n=== Linking DLL ===" -ForegroundColor Yellow

$LinkArgs = @(
    "/nologo"
    "/DLL"
    "/MACHINE:X64"
    "/DEBUG"
    "/INCREMENTAL:NO"
    "/PDB:$PdbOutput"
    "/OUT:$DllOutput"
) + $Objects + @(
    $ResourceOutput
    "Ws2_32.lib"
)

& link.exe @LinkArgs

if ($LASTEXITCODE -ne 0) {
    throw "DLL linking failed."
}

if (-not (Test-Path $DllOutput -PathType Leaf)) {
    throw "Build reported success, but the DLL was not found."
}

if (-not (Test-Path $PdbOutput -PathType Leaf)) {
    throw "Build reported success, but the PDB was not found: $PdbOutput"
}

Write-Host "`n=== Build completed ===" -ForegroundColor Green

Get-Item $DllOutput |
    Select-Object FullName, Length, LastWriteTime
