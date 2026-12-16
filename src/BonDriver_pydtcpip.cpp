#include "BonDriver_pydtcpip.h"
#include "IniConfig.h"
#include <cwchar>
#include <chrono>
#include <filesystem>
#include <system_error>

static BOOL ResolvePythonExecutable(
    const IniConfig& config,
    std::wstring& pythonExe)
{
    pythonExe.clear();

    std::wstring configuredPath;

    if (!config.GetString(L"Python", L"Executable", configuredPath))
        return FALSE;

    if (!configuredPath.empty())
    {
        const bool driveAbsolute =
            configuredPath.size() >= 3 &&
            ((configuredPath[0] >= L'A' && configuredPath[0] <= L'Z') ||
             (configuredPath[0] >= L'a' && configuredPath[0] <= L'z')) &&
            configuredPath[1] == L':' &&
            (configuredPath[2] == L'\\' || configuredPath[2] == L'/');

        const bool uncAbsolute =
            configuredPath.size() >= 2 &&
            configuredPath[0] == L'\\' &&
            configuredPath[1] == L'\\';

        if (!driveAbsolute && !uncAbsolute)
            return FALSE;

        const DWORD attributes = GetFileAttributesW(
            configuredPath.c_str());

        if (attributes == INVALID_FILE_ATTRIBUTES ||
            (attributes & FILE_ATTRIBUTE_DIRECTORY))
        {
            return FALSE;
        }

        pythonExe = configuredPath;
        return TRUE;
    }

    wchar_t searchResult[32768] = {};

    const DWORD length = SearchPathW(
        nullptr,
        L"python.exe",
        nullptr,
        static_cast<DWORD>(sizeof(searchResult) / sizeof(searchResult[0])),
        searchResult,
        nullptr);

    if (length == 0 ||
        length >= sizeof(searchResult) / sizeof(searchResult[0]))
    {
        return FALSE;
    }

    pythonExe.assign(searchResult, length);
    return TRUE;
}
#include <stdexcept>

#include "IniConfig.h"

CBonDriver_pydtcpip::CBonDriver_pydtcpip(HMODULE moduleHandle)
    : m_moduleHandle(moduleHandle),
      m_isOpen(FALSE),
      m_curSpace(0),
      m_curChannel(0),
      m_tsReceiver(&m_tsBuffer)
{
}

CBonDriver_pydtcpip::~CBonDriver_pydtcpip()
{
    CloseTuner();
}
void CBonDriver_pydtcpip::WriteDebugLog(const wchar_t* message) const
{
    if (m_debugLogPath.empty() || !message)
        return;

    SYSTEMTIME time = {};
    GetLocalTime(&time);

    wchar_t wideLine[1024] = {};

    const int wideLength = swprintf_s(
        wideLine,
        _countof(wideLine),
        L"[%04u-%02u-%02u %02u:%02u:%02u.%03u] [C++] %s\r\n",
        time.wYear,
        time.wMonth,
        time.wDay,
        time.wHour,
        time.wMinute,
        time.wSecond,
        time.wMilliseconds,
        message);

    if (wideLength <= 0)
        return;

    char utf8Line[2048] = {};

    const int byteLength = WideCharToMultiByte(
        CP_UTF8,
        0,
        wideLine,
        wideLength,
        utf8Line,
        static_cast<int>(sizeof(utf8Line)),
        nullptr,
        nullptr);

    if (byteLength <= 0)
        return;

    HANDLE file = CreateFileW(
        m_debugLogPath.c_str(),
        FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        nullptr,
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);

    if (file == INVALID_HANDLE_VALUE)
        return;

    DWORD written = 0;

    WriteFile(
        file,
        utf8Line,
        static_cast<DWORD>(byteLength),
        &written,
        nullptr);

    CloseHandle(file);
}
BOOL CBonDriver_pydtcpip::GetIniPath(std::wstring& iniPath) const
{
    iniPath.clear();

    if (!m_moduleHandle)
        return FALSE;

    wchar_t modulePath[32768] = {};

    DWORD length = GetModuleFileNameW(
        m_moduleHandle,
        modulePath,
        static_cast<DWORD>(sizeof(modulePath) / sizeof(modulePath[0])));

    if (length == 0 ||
        length >= sizeof(modulePath) / sizeof(modulePath[0]))
    {
        return FALSE;
    }

    std::wstring path(modulePath, length);

    const size_t separator = path.find_last_of(L"\\/");

    if (separator == std::wstring::npos)
        return FALSE;

    path.resize(separator + 1);
    path += L"BonDriver_pydtcpip.ini";

    iniPath = std::move(path);

    return TRUE;
}
BOOL CBonDriver_pydtcpip::ExtractPythonScript()
{
    if (!m_moduleHandle)
        return FALSE;

    CleanupRuntimeFiles();

    if (!m_tempDirectory.empty())
        return FALSE;

    wchar_t tempPath[MAX_PATH] = {};

    DWORD tempPathLength = GetTempPathW(MAX_PATH, tempPath);

    if (tempPathLength == 0 || tempPathLength >= MAX_PATH)
        return FALSE;

    wchar_t uniquePath[MAX_PATH] = {};

    if (GetTempFileNameW(tempPath, L"BPD", 0, uniquePath) == 0)
        return FALSE;

    if (!DeleteFileW(uniquePath))
        return FALSE;

    if (!CreateDirectoryW(uniquePath, nullptr))
        return FALSE;

    m_tempDirectory = uniquePath;

    const std::wstring siDirectory =
        m_tempDirectory + L"\\SI";

    if (!CreateDirectoryW(siDirectory.c_str(), nullptr))
    {
        CleanupRuntimeFiles();
        return FALSE;
    }

    const auto extractResource =
        [this](WORD resourceId, const wchar_t* relativePath) -> BOOL
    {
        HRSRC resource = FindResourceW(
            m_moduleHandle,
            MAKEINTRESOURCEW(resourceId),
            RT_RCDATA);

        if (!resource)
            return FALSE;

        DWORD resourceSize = SizeofResource(
            m_moduleHandle,
            resource);

        if (resourceSize == 0)
            return FALSE;

        HGLOBAL loadedResource = LoadResource(
            m_moduleHandle,
            resource);

        if (!loadedResource)
            return FALSE;

        const void* resourceData = LockResource(loadedResource);

        if (!resourceData)
            return FALSE;

        const std::wstring outputPath =
            m_tempDirectory + L"\\" + relativePath;

        HANDLE file = CreateFileW(
            outputPath.c_str(),
            GENERIC_WRITE,
            0,
            nullptr,
            CREATE_NEW,
            FILE_ATTRIBUTE_NORMAL,
            nullptr);

        if (file == INVALID_HANDLE_VALUE)
            return FALSE;

        DWORD bytesWritten = 0;

        BOOL writeResult = WriteFile(
            file,
            resourceData,
            resourceSize,
            &bytesWritten,
            nullptr);

        CloseHandle(file);

        if (!writeResult || bytesWritten != resourceSize)
        {
            DeleteFileW(outputPath.c_str());
            return FALSE;
        }

        return TRUE;
    };

    if (!extractResource(102, L"M2TS_Parser.py") ||
        !extractResource(103, L"TS_CRC32.py") ||
        !extractResource(104, L"SI\\EIT_Parser.py") ||
        !extractResource(105, L"SI\\SIT_Parser.py") ||
        !extractResource(101, L"pydtcpipReceiver.py"))
    {
        CleanupRuntimeFiles();
        return FALSE;
    }

    m_scriptPath =
        m_tempDirectory + L"\\pydtcpipReceiver.py";

    return TRUE;
}

void CBonDriver_pydtcpip::CleanupRuntimeFiles()
{
    if (m_tempDirectory.empty())
    {
        m_scriptPath.clear();
        return;
    }

    std::error_code error;

    std::filesystem::remove_all(
        std::filesystem::path(m_tempDirectory),
        error);

    if (error)
    {
        WriteDebugLog(
            L"CleanupRuntimeFiles: failed to remove runtime directory");
        return;
    }

    m_scriptPath.clear();
    m_tempDirectory.clear();
}
BOOL CBonDriver_pydtcpip::WaitForPythonReady(DWORD timeoutMs)
{
    if (timeoutMs == 0)
        return FALSE;

    const ULONGLONG deadline = GetTickCount64() + timeoutMs;

    while (GetTickCount64() < deadline)
    {
        if (!m_pythonProcess.IsRunning())
            return FALSE;

        if (m_controlClient.Ping())
            return TRUE;

        if (!m_pythonProcess.IsRunning())
            return FALSE;

        ULONGLONG now = GetTickCount64();

        if (now >= deadline)
            break;

        DWORD remaining = static_cast<DWORD>(deadline - now);
        Sleep((remaining < 100) ? remaining : 100);
    }

    return FALSE;
}

const BOOL CBonDriver_pydtcpip::OpenTuner(void)
{
    if (m_isOpen)
        return TRUE;

    m_debugLogPath.clear();
    {
        std::lock_guard<std::mutex> lock(m_programMutex);
        m_currentProgram = ProgramInfo{};
    }

    auto cleanup = [this]() {
        m_isOpen = FALSE;

        StopProgramRefreshThread();
        m_tsReceiver.Stop();
        m_pythonProcess.Stop();

        m_tsBuffer.Purge();
        m_tsBuffer.Wake();

        m_channels.clear();

        for (auto& map : m_channelMap)
            map.clear();

        m_tuningSpaceMap.clear();

        {
            std::lock_guard<std::mutex> lock(m_programMutex);
            m_currentProgram = ProgramInfo{};
        }

        CleanupRuntimeFiles();
    };

    if (!m_tsBuffer.IsValid())
        return FALSE;

    std::wstring iniPath;
    if (!GetIniPath(iniPath))
        return FALSE;

    IniConfig config;
    if (!config.Load(iniPath))
        return FALSE;

    bool debugEnabled = false;
    std::wstring debugSetting;

    if (config.GetString(L"Debug", L"Enabled", debugSetting))
    {
        config.GetBool(L"Debug", L"Enabled", debugEnabled);
    }

    std::wstring debugLogPath;

    if (debugEnabled)
    {
        const size_t separator = iniPath.find_last_of(L"\\/");

        if (separator == std::wstring::npos)
            return FALSE;

        debugLogPath =
            iniPath.substr(0, separator + 1) +
            L"BonDriver_pydtcpip.log";
    }

    m_debugLogPath = debugLogPath;
    WriteDebugLog(L"OpenTuner: starting");

    unsigned short controlPort = 0;
    unsigned short tsPort = 0;

    if (!config.GetPort(L"LocalServer", L"ControlPort", controlPort) ||
        !config.GetPort(L"LocalServer", L"TsPort", tsPort) ||
        controlPort == tsPort)
    {
        return FALSE;
    }

    std::wstring pythonExe;
    if (!ResolvePythonExecutable(config, pythonExe))
        return FALSE;

    if (!m_controlClient.SetPort(controlPort) ||
        !m_tsReceiver.SetPort(tsPort))
    {
        return FALSE;
    }

    m_tsBuffer.Purge();

    m_channels.clear();

    for (auto& map : m_channelMap)
        map.clear();

    m_tuningSpaceMap.clear();

    {
        std::lock_guard<std::mutex> lock(m_programMutex);
        m_currentProgram = ProgramInfo{};
    }

    if (!ExtractPythonScript()) {
        cleanup();
        return FALSE;
    }

    if (!m_pythonProcess.Start(
        pythonExe,
        m_scriptPath,
        iniPath,
        controlPort,
        debugLogPath))
    {
        cleanup();
        return FALSE;
    }

    if (!WaitForPythonReady(60000)) {
        cleanup();
        return FALSE;
    }

    if (!m_controlClient.GetChannels(m_channels) ||
        m_channels.empty())
    {
        cleanup();
        return FALSE;
    }

    if (!BuildChannelMap() ||
        m_tuningSpaceMap.empty())
    {
        cleanup();
        return FALSE;
    }

    if (!m_tsReceiver.Start()) {
        cleanup();
        return FALSE;
    }

    m_isOpen = TRUE;

    return TRUE;
}

void CBonDriver_pydtcpip::CloseTuner(void)
{
    WriteDebugLog(L"CloseTuner: stopping");
    m_isOpen = FALSE;

    StopProgramRefreshThread();
    m_tsReceiver.Stop();
    m_pythonProcess.Stop();

    m_tsBuffer.Purge();
    m_tsBuffer.Wake();

    m_channels.clear();

    for (auto& map : m_channelMap)
        map.clear();

    m_tuningSpaceMap.clear();

    {
        std::lock_guard<std::mutex> lock(m_programMutex);
        m_currentProgram = ProgramInfo{};
    }

    CleanupRuntimeFiles();
}
const BOOL CBonDriver_pydtcpip::SetChannel(const BYTE bCh)
{
    return SetChannel(0, static_cast<DWORD>(bCh));
}

const float CBonDriver_pydtcpip::GetSignalLevel(void)
{
    return 0.0f;
}

const DWORD CBonDriver_pydtcpip::WaitTsStream(const DWORD dwTimeOut)
{
    if (!m_isOpen)
        return WAIT_FAILED;

    return m_tsBuffer.Wait(dwTimeOut);
}

const DWORD CBonDriver_pydtcpip::GetReadyCount(void)
{
    if (!m_isOpen)
        return 0;

    return m_tsBuffer.GetReadyCount();
}

const BOOL CBonDriver_pydtcpip::GetTsStream(
    BYTE* pDst,
    DWORD* pdwSize,
    DWORD* pdwRemain)
{
    if (!m_isOpen || !pDst || !pdwSize)
        return FALSE;

    return m_tsBuffer.Read(pDst, pdwSize, pdwRemain);
}

const BOOL CBonDriver_pydtcpip::GetTsStream(
    BYTE** ppDst,
    DWORD* pdwSize,
    DWORD* pdwRemain)
{
    if (!m_isOpen || !ppDst || !pdwSize)
        return FALSE;

    return m_tsBuffer.Read(ppDst, pdwSize, pdwRemain);
}

void CBonDriver_pydtcpip::PurgeTsStream(void)
{
    m_tsBuffer.Purge();
}

void CBonDriver_pydtcpip::Release(void)
{
    delete this;
}

LPCTSTR CBonDriver_pydtcpip::GetTunerName(void)
{
    return TEXT("pydtcpip DTCP-IP Tuner");
}

const BOOL CBonDriver_pydtcpip::IsTunerOpening(void)
{
    return m_isOpen;
}

LPCTSTR CBonDriver_pydtcpip::EnumTuningSpace(const DWORD dwSpace)
{
    if (dwSpace >= m_tuningSpaceMap.size())
        return nullptr;

    switch (m_tuningSpaceMap[dwSpace]) {
    case 0:
        return TEXT("\u5730\u4E0A\u30C7\u30B8\u30BF\u30EB");
    case 1:
        return TEXT("BS\u30C7\u30B8\u30BF\u30EB");
    case 2:
        return TEXT("CS\u30C7\u30B8\u30BF\u30EB");
    default:
        return nullptr;
    }
}

LPCTSTR CBonDriver_pydtcpip::EnumChannelName(
    const DWORD dwSpace,
    const DWORD dwChannel)
{
    if (dwSpace >= m_tuningSpaceMap.size())
        return nullptr;

    const DWORD typeIndex = m_tuningSpaceMap[dwSpace];

    if (typeIndex >= m_channelMap.size())
        return nullptr;

    const auto& channelList = m_channelMap[typeIndex];

    if (dwChannel >= channelList.size())
        return nullptr;

    const DWORD channelIndex = channelList[dwChannel];

    for (const auto& channel : m_channels) {
        if (channel.index == channelIndex)
            return channel.name.c_str();
    }

    return nullptr;
}

const BOOL CBonDriver_pydtcpip::SetChannel(
    const DWORD dwSpace,
    const DWORD dwChannel)
{
    if (!m_isOpen)
        return FALSE;

    if (dwSpace >= m_tuningSpaceMap.size())
        return FALSE;

    const DWORD typeIndex = m_tuningSpaceMap[dwSpace];

    if (typeIndex >= m_channelMap.size())
        return FALSE;

    const auto& channelList = m_channelMap[typeIndex];

    if (dwChannel >= channelList.size())
        return FALSE;

    const DWORD channelIndex = channelList[dwChannel];

    ProgramInfo program{};
    BOOL programRetrieved = FALSE;

    {
        std::lock_guard<std::mutex> controlLock(m_controlMutex);

        if (!m_controlClient.SelectChannel(channelIndex))
            return FALSE;

        m_tsBuffer.Purge();

        m_curSpace = dwSpace;
        m_curChannel = dwChannel;

        {
            std::lock_guard<std::mutex> programLock(m_programMutex);
            m_currentProgram = ProgramInfo{};
        }

        // 番組情報の取得失敗は選局成功を妨げない。
        programRetrieved =
            m_controlClient.GetCurrentProgram(program);

        if (programRetrieved)
        {
            std::lock_guard<std::mutex> programLock(m_programMutex);
            m_currentProgram = program;
        }
    }

    for (const auto& channel : m_channels)
    {
        if (channel.index == channelIndex)
        {
            std::wstring stationLog = L"Station: ";
            stationLog += channel.name;
            WriteDebugLog(stationLog.c_str());
            break;
        }
    }

    if (!programRetrieved)
    {
        WriteDebugLog(L"CurrentProgram: retrieval failed");
    }
    else if (!program.available)
    {
        WriteDebugLog(L"CurrentProgram: unavailable");
    }
    else
    {
        std::wstring programLog = L"CurrentProgram: ";
        programLog += program.title;

        if (!program.scheduledStartTime.empty() ||
            !program.scheduledEndTime.empty())
        {
            programLog += L" [";
            programLog += program.scheduledStartTime;
            programLog += L" - ";
            programLog += program.scheduledEndTime;
            programLog += L"]";
        }

        WriteDebugLog(programLog.c_str());
    }

    wchar_t logMessage[128] = {};
    swprintf_s(
        logMessage,
        _countof(logMessage),
        L"SetChannel: space=%lu channel=%lu index=%lu",
        dwSpace,
        dwChannel,
        channelIndex);
    WriteDebugLog(logMessage);

    StartProgramRefreshThread();

    return TRUE;
}
const DWORD CBonDriver_pydtcpip::GetCurSpace(void)
{
    return m_curSpace;
}

const DWORD CBonDriver_pydtcpip::GetCurChannel(void)
{
    return m_curChannel;
}

void CBonDriver_pydtcpip::StartProgramRefreshThread()
{
    if (m_programRefreshThread.joinable())
        return;

    {
        std::lock_guard<std::mutex> lock(m_programRefreshWaitMutex);
        m_programRefreshStopRequested = false;
    }

    try
    {
        m_programRefreshThread = std::thread(
            &CBonDriver_pydtcpip::ProgramRefreshLoop,
            this);

        WriteDebugLog(L"Program refresh: thread started");
    }
    catch (...)
    {
        {
            std::lock_guard<std::mutex> lock(m_programRefreshWaitMutex);
            m_programRefreshStopRequested = true;
        }

        WriteDebugLog(L"Program refresh: thread creation failed");
    }
}

void CBonDriver_pydtcpip::StopProgramRefreshThread()
{
    {
        std::lock_guard<std::mutex> lock(m_programRefreshWaitMutex);
        m_programRefreshStopRequested = true;
    }

    m_programRefreshWaitCondition.notify_all();

    if (m_programRefreshThread.joinable())
        m_programRefreshThread.join();

    WriteDebugLog(L"Program refresh: thread stopped");
}

void CBonDriver_pydtcpip::ProgramRefreshLoop()
{
    while (true)
    {
        {
            std::unique_lock<std::mutex> lock(m_programRefreshWaitMutex);

            const bool stopRequested =
                m_programRefreshWaitCondition.wait_for(
                    lock,
                    std::chrono::seconds(60),
                    [this]() {
                        return m_programRefreshStopRequested;
                    });

            if (stopRequested)
                return;
        }

        ProgramInfo program{};
        BOOL retrieved = FALSE;

        {
            std::lock_guard<std::mutex> controlLock(m_controlMutex);
            retrieved = m_controlClient.GetCurrentProgram(program);
        }

        if (!retrieved)
        {
            WriteDebugLog(L"Program refresh: retrieval failed");
            continue;
        }

        {
            std::lock_guard<std::mutex> programLock(m_programMutex);
            m_currentProgram = program;
        }

        if (!program.available)
        {
            WriteDebugLog(L"Program refresh: unavailable");
            continue;
        }

        std::wstring log = L"Program refresh: updated ";
        log += program.title;

        if (!program.scheduledStartTime.empty() ||
            !program.scheduledEndTime.empty())
        {
            log += L" [";
            log += program.scheduledStartTime;
            log += L" - ";
            log += program.scheduledEndTime;
            log += L"]";
        }

        WriteDebugLog(log.c_str());
    }
}

BOOL CBonDriver_pydtcpip::BuildChannelMap()
{
    std::array<std::vector<DWORD>, 3> channelMap;
    std::vector<DWORD> tuningSpaceMap;

    try {
        for (const auto& channel : m_channels) {
            DWORD typeIndex = 3;

            if (channel.broadcastType == L"GR")
                typeIndex = 0;
            else if (channel.broadcastType == L"BS")
                typeIndex = 1;
            else if (channel.broadcastType == L"CS")
                typeIndex = 2;

            if (typeIndex >= 3)
                throw std::runtime_error("Unsupported broadcast type");

            channelMap[typeIndex].push_back(channel.index);
        }

        for (DWORD i = 0; i < 3; ++i) {
            if (!channelMap[i].empty())
                tuningSpaceMap.push_back(i);
        }

        m_channelMap.swap(channelMap);
        m_tuningSpaceMap.swap(tuningSpaceMap);

        return TRUE;
    }
    catch (...) {
        for (auto& map : m_channelMap)
            map.clear();

        m_tuningSpaceMap.clear();

        {
            std::lock_guard<std::mutex> lock(m_programMutex);
            m_currentProgram = ProgramInfo{};
        }

        return FALSE;
    }
}
extern "C" __declspec(dllexport)
IBonDriver* CreateBonDriver(void)
{
    HMODULE moduleHandle = nullptr;

    if (!GetModuleHandleExW(
        GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
        GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
        reinterpret_cast<LPCWSTR>(&CreateBonDriver),
        &moduleHandle))
    {
        return nullptr;
    }

    return new CBonDriver_pydtcpip(moduleHandle);
}
