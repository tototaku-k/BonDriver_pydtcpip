#pragma once

#include <windows.h>
#include <string>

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

    void Stop();

    BOOL IsRunning() const;

    DWORD GetProcessId() const;

private:
    static std::wstring QuoteArgument(const std::wstring& argument);
    BOOL RequestShutdown(DWORD processId);

    void CloseHandles();

    HANDLE m_process;
    HANDLE m_job;
    DWORD m_processId;
    WORD m_controlPort = 47621;
};
