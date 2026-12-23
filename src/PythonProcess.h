#pragma once

#include <windows.h>
#include <string>

enum class PythonProcessState
{
    NotRunning,
    Running,
    Error
};

enum class PythonProcessStopMethod
{
    NotRunning,
    AlreadyExited,
    ShutdownRequest,
    ForcedTermination,
    JobObjectTermination,
    TerminationFailed
};

struct PythonProcessStopResult
{
    PythonProcessStopMethod method =
        PythonProcessStopMethod::NotRunning;

    DWORD processId = 0;
    DWORD exitCode = STILL_ACTIVE;
    DWORD win32Error = ERROR_SUCCESS;
    ULONGLONG elapsedMs = 0;
    BOOL shutdownRequested = FALSE;
    std::string shutdownErrorPhase;
    int shutdownWsaError = 0;
};

class PythonProcess
{
public:
    PythonProcess();
    ~PythonProcess();

    PythonProcess(const PythonProcess&) = delete;
    PythonProcess& operator=(const PythonProcess&) = delete;

    BOOL Start(
        const std::wstring& pythonExe,
        const std::wstring& scriptPath,
        const std::wstring& iniPath,
        WORD controlPort = 47621,
        const std::wstring& debugLogPath = L"");

    PythonProcessStopResult Stop();

    PythonProcessState GetState(DWORD& errorCode) const;

    DWORD GetProcessId() const;

    const std::wstring& GetLastStartErrorPhase() const;
    DWORD GetLastStartErrorCode() const;

private:
    static std::wstring QuoteArgument(const std::wstring& argument);
    BOOL RequestShutdown(
        DWORD processId,
        std::string& errorPhase,
        int& wsaError);

    void CloseHandles();

    HANDLE m_process;
    HANDLE m_job;
    DWORD m_processId;
    WORD m_controlPort = 47621;

    std::wstring m_lastStartErrorPhase;
    DWORD m_lastStartErrorCode = ERROR_SUCCESS;
};
