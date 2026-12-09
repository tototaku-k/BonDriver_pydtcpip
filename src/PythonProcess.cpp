#include <winsock2.h>
#include <ws2tcpip.h>

#include "PythonProcess.h"

#include <string>
#include <vector>

#pragma comment(lib, "Ws2_32.lib")

PythonProcess::PythonProcess()
    : m_process(nullptr),
      m_job(nullptr),
      m_processId(0),
      m_controlPort(47621)
{
}

PythonProcess::~PythonProcess()
{
    Stop();
}

std::wstring PythonProcess::QuoteArgument(
    const std::wstring& argument)
{
    std::wstring result = L"\"";
    size_t backslashes = 0;

    for (wchar_t ch : argument)
    {
        if (ch == L'\\')
        {
            ++backslashes;
            continue;
        }

        if (ch == L'"')
        {
            result.append(backslashes * 2 + 1, L'\\');
            result += ch;
            backslashes = 0;
            continue;
        }

        result.append(backslashes, L'\\');
        backslashes = 0;
        result += ch;
    }

    result.append(backslashes * 2, L'\\');
    result += L'"';

    return result;
}

BOOL PythonProcess::Start(
    const std::wstring& pythonExe,
    const std::wstring& scriptPath,
    const std::wstring& iniPath,
    WORD controlPort,
    const std::wstring& debugLogPath)
{
    if (pythonExe.empty() || scriptPath.empty() || iniPath.empty() || controlPort == 0)
        return FALSE;

    m_controlPort = controlPort;

    if (IsRunning())
        return TRUE;

    CloseHandles();

    std::wstring commandLine =
        QuoteArgument(pythonExe) + L" " +
        QuoteArgument(scriptPath) + L" " +
        L"--ini " + QuoteArgument(iniPath);
    if (!debugLogPath.empty())
    {
        commandLine += L" --debug-log ";
        commandLine += QuoteArgument(debugLogPath);
    }

    std::vector<wchar_t> commandBuffer(
        commandLine.begin(),
        commandLine.end());

    commandBuffer.push_back(L'\0');

    size_t separator = scriptPath.find_last_of(L"\\/");

    if (separator == std::wstring::npos)
        return FALSE;

    std::wstring workingDirectory =
        scriptPath.substr(0, separator);

    HANDLE job = CreateJobObjectW(nullptr, nullptr);

    if (!job)
        return FALSE;

    JOBOBJECT_EXTENDED_LIMIT_INFORMATION jobInfo{};

    jobInfo.BasicLimitInformation.LimitFlags =
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

    if (!SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        &jobInfo,
        sizeof(jobInfo)))
    {
        CloseHandle(job);
        return FALSE;
    }

    STARTUPINFOW startupInfo{};
    startupInfo.cb = sizeof(startupInfo);

    PROCESS_INFORMATION processInfo{};

    BOOL created = CreateProcessW(
        pythonExe.c_str(),
        commandBuffer.data(),
        nullptr,
        nullptr,
        FALSE,
        CREATE_SUSPENDED | CREATE_NO_WINDOW,
        nullptr,
        workingDirectory.c_str(),
        &startupInfo,
        &processInfo);

    if (!created)
    {
        CloseHandle(job);
        return FALSE;
    }

    if (!AssignProcessToJobObject(job, processInfo.hProcess))
    {
        TerminateProcess(processInfo.hProcess, 1);
        WaitForSingleObject(processInfo.hProcess, 5000);

        CloseHandle(processInfo.hThread);
        CloseHandle(processInfo.hProcess);
        CloseHandle(job);

        return FALSE;
    }

    if (ResumeThread(processInfo.hThread) == static_cast<DWORD>(-1))
    {
        TerminateProcess(processInfo.hProcess, 1);
        WaitForSingleObject(processInfo.hProcess, 5000);

        CloseHandle(processInfo.hThread);
        CloseHandle(processInfo.hProcess);
        CloseHandle(job);

        return FALSE;
    }

    CloseHandle(processInfo.hThread);

    m_process = processInfo.hProcess;
    m_job = job;
    m_processId = processInfo.dwProcessId;

    return TRUE;
}

BOOL PythonProcess::RequestShutdown(DWORD processId)
{
    WSADATA wsaData{};

    if (WSAStartup(MAKEWORD(2, 2), &wsaData) != 0)
        return FALSE;

    SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);

    if (sock == INVALID_SOCKET)
    {
        WSACleanup();
        return FALSE;
    }

    DWORD timeout = 1000;

    setsockopt(
        sock,
        SOL_SOCKET,
        SO_RCVTIMEO,
        reinterpret_cast<const char*>(&timeout),
        sizeof(timeout));

    setsockopt(
        sock,
        SOL_SOCKET,
        SO_SNDTIMEO,
        reinterpret_cast<const char*>(&timeout),
        sizeof(timeout));

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(m_controlPort);
    address.sin_addr.s_addr = inet_addr("127.0.0.1");

    BOOL success = FALSE;

    if (connect(
        sock,
        reinterpret_cast<sockaddr*>(&address),
        sizeof(address)) != SOCKET_ERROR)
    {
        char request[128]{};

        sprintf_s(
            request,
            sizeof(request),
            "{\"command\":\"SHUTDOWN\",\"pid\":%lu}\n",
            static_cast<unsigned long>(processId));

        int requestLength = static_cast<int>(strlen(request));

        int sent = send(
            sock,
            request,
            requestLength,
            0);

        if (sent == requestLength)
        {
            char buffer[4096]{};

            int received = recv(
                sock,
                buffer,
                sizeof(buffer) - 1,
                0);

            if (received > 0)
            {
                std::string response(buffer, received);

                if (response.find("\"ok\": true") != std::string::npos ||
                    response.find("\"ok\":true") != std::string::npos)
                {
                    success = TRUE;
                }
            }
        }
    }

    shutdown(sock, SD_BOTH);
    closesocket(sock);
    WSACleanup();

    return success;
}

void PythonProcess::Stop()
{
    if (!m_process)
    {
        CloseHandles();
        return;
    }

    if (WaitForSingleObject(m_process, 0) == WAIT_OBJECT_0)
    {
        CloseHandles();
        return;
    }

    if (RequestShutdown(m_processId))
    {
        if (WaitForSingleObject(m_process, 5000) == WAIT_OBJECT_0)
        {
            CloseHandles();
            return;
        }
    }

    TerminateProcess(m_process, 1);
    WaitForSingleObject(m_process, 5000);

    CloseHandles();
}

BOOL PythonProcess::IsRunning() const
{
    if (!m_process)
        return FALSE;

    return WaitForSingleObject(m_process, 0) == WAIT_TIMEOUT;
}

DWORD PythonProcess::GetProcessId() const
{
    return m_processId;
}

void PythonProcess::CloseHandles()
{
    if (m_process)
    {
        CloseHandle(m_process);
        m_process = nullptr;
    }

    if (m_job)
    {
        CloseHandle(m_job);
        m_job = nullptr;
    }

    m_processId = 0;
}
