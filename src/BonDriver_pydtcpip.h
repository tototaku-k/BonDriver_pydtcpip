#pragma once

#include "TcpTsReceiver.h"
#include "TcpControlClient.h"
#include "PythonProcess.h"
#include <string>
#include <windows.h>
#include "IBonDriver2.h"
#include "TsRingBuffer.h"

#include <array>
#include <condition_variable>
#include <mutex>
#include <thread>

class CBonDriver_pydtcpip final : public IBonDriver2
{
public:
    explicit CBonDriver_pydtcpip(HMODULE moduleHandle);
    ~CBonDriver_pydtcpip();

    const BOOL OpenTuner(void) override;
    void CloseTuner(void) override;

    const BOOL SetChannel(const BYTE bCh) override;
    const float GetSignalLevel(void) override;

    const DWORD WaitTsStream(const DWORD dwTimeOut = 0) override;
    const DWORD GetReadyCount(void) override;

    const BOOL GetTsStream(
        BYTE* pDst,
        DWORD* pdwSize,
        DWORD* pdwRemain) override;

    const BOOL GetTsStream(
        BYTE** ppDst,
        DWORD* pdwSize,
        DWORD* pdwRemain) override;

    void PurgeTsStream(void) override;
    void Release(void) override;

    LPCTSTR GetTunerName(void) override;
    const BOOL IsTunerOpening(void) override;

    LPCTSTR EnumTuningSpace(const DWORD dwSpace) override;
    LPCTSTR EnumChannelName(
        const DWORD dwSpace,
        const DWORD dwChannel) override;

    const BOOL SetChannel(
        const DWORD dwSpace,
        const DWORD dwChannel) override;

    const DWORD GetCurSpace(void) override;
    const DWORD GetCurChannel(void) override;

private:
    HMODULE m_moduleHandle;
    BOOL m_isOpen;
    DWORD m_curSpace;
    DWORD m_curChannel;

    std::vector<ChannelInfo> m_channels;
    ProgramInfo m_currentProgram;
    std::mutex m_programMutex;
    std::array<std::vector<DWORD>, 3> m_channelMap;
    std::vector<DWORD> m_tuningSpaceMap;

    BOOL BuildChannelMap();

    void StartProgramRefreshThread();
    void StopProgramRefreshThread();
    void ProgramRefreshLoop();

    BOOL GetIniPath(std::wstring& iniPath) const;
    BOOL ExtractPythonScript();
    BOOL WaitForPythonReady(DWORD timeoutMs);
    void StopPythonProcessWithLogging();
    void CleanupRuntimeFiles();
    void WriteDebugLog(const wchar_t* message) const;

    std::wstring m_tempDirectory;
    std::wstring m_scriptPath;
    std::wstring m_debugLogPath;
    mutable std::mutex m_debugLogMutex;

    TsRingBuffer m_tsBuffer;
    TcpTsReceiver m_tsReceiver;
    TcpControlClient m_controlClient;
    PythonProcess m_pythonProcess;

    std::mutex m_controlMutex;

    std::thread m_programRefreshThread;
    std::mutex m_programRefreshWaitMutex;
    std::condition_variable m_programRefreshWaitCondition;
    bool m_programRefreshStopRequested = true;
};
