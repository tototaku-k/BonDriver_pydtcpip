#include <winsock2.h>
#include <ws2tcpip.h>

#include "PythonProcess.h"

#include <string>
#include <vector>
#include <cstdio>
#include <cstring>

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

    if (m_job)
    {
        if (CloseHandle(m_job))
            m_job = nullptr;
    }

    if (m_process)
    {
        CloseHandle(m_process);
        m_process = nullptr;
    }

    m_processId = 0;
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
    m_lastStartErrorPhase.clear();
    m_lastStartErrorCode = ERROR_SUCCESS;

    auto fail = [this](const wchar_t* phase, DWORD errorCode) -> BOOL
    {
        m_lastStartErrorPhase = phase;
        m_lastStartErrorCode = errorCode;
        return FALSE;
    };

    if (pythonExe.empty() ||
        scriptPath.empty() ||
        iniPath.empty() ||
        controlPort == 0)
    {
        return fail(L"validate_arguments", ERROR_INVALID_PARAMETER);
    }

    m_controlPort = controlPort;

    DWORD stateError = ERROR_SUCCESS;
    const PythonProcessState state = GetState(stateError);

    if (state == PythonProcessState::Running)
        return TRUE;

    if (state == PythonProcessState::Error)
        return fail(L"process_state_check", stateError);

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

    const size_t separator = scriptPath.find_last_of(L"\\/");

    if (separator == std::wstring::npos)
        return fail(L"resolve_working_directory", ERROR_INVALID_NAME);

    const std::wstring workingDirectory =
        scriptPath.substr(0, separator);

    HANDLE job = CreateJobObjectW(nullptr, nullptr);

    if (!job)
        return fail(L"create_job_object", GetLastError());

    JOBOBJECT_EXTENDED_LIMIT_INFORMATION jobInfo{};

    jobInfo.BasicLimitInformation.LimitFlags =
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

    if (!SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        &jobInfo,
        sizeof(jobInfo)))
    {
        const DWORD errorCode = GetLastError();
        CloseHandle(job);
        return fail(L"configure_job_object", errorCode);
    }

    STARTUPINFOW startupInfo{};
    startupInfo.cb = sizeof(startupInfo);

    PROCESS_INFORMATION processInfo{};

    const BOOL created = CreateProcessW(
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
        const DWORD errorCode = GetLastError();
        CloseHandle(job);
        return fail(L"create_process", errorCode);
    }

    if (!AssignProcessToJobObject(job, processInfo.hProcess))
    {
        const DWORD errorCode = GetLastError();

        CloseHandle(processInfo.hThread);
        CloseHandle(job);

        m_process = processInfo.hProcess;
        m_processId = processInfo.dwProcessId;

        return fail(L"assign_process_to_job", errorCode);
    }

    if (ResumeThread(processInfo.hThread) == static_cast<DWORD>(-1))
    {
        const DWORD errorCode = GetLastError();

        CloseHandle(processInfo.hThread);

        m_process = processInfo.hProcess;
        m_job = job;
        m_processId = processInfo.dwProcessId;

        return fail(L"resume_process", errorCode);
    }

    CloseHandle(processInfo.hThread);

    m_process = processInfo.hProcess;
    m_job = job;
    m_processId = processInfo.dwProcessId;

    return TRUE;
}

BOOL PythonProcess::RequestShutdown(
    DWORD processId,
    std::string& errorPhase,
    int& wsaError)
{
    errorPhase.clear();
    wsaError = 0;

    auto fail = [&errorPhase, &wsaError](
        const char* phase,
        int errorCode) -> BOOL
    {
        errorPhase = phase;
        wsaError = errorCode;
        return FALSE;
    };

    WSADATA wsaData{};

    const int startupResult = WSAStartup(MAKEWORD(2, 2), &wsaData);

    if (startupResult != 0)
        return fail("wsa_startup", startupResult);

    SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);

    if (sock == INVALID_SOCKET)
    {
        const int errorCode = WSAGetLastError();
        WSACleanup();
        return fail("socket", errorCode);
    }

    BOOL success = FALSE;
    BOOL connected = FALSE;
    BOOL readyToCommunicate = FALSE;

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(m_controlPort);
    address.sin_addr.s_addr = inet_addr("127.0.0.1");

    u_long nonBlocking = 1;

    if (ioctlsocket(sock, FIONBIO, &nonBlocking) == SOCKET_ERROR)
    {
        errorPhase = "connect_nonblocking";
        wsaError = WSAGetLastError();
    }
    else
    {
        const int connectResult = connect(
            sock,
            reinterpret_cast<sockaddr*>(&address),
            sizeof(address));

        if (connectResult == 0)
        {
            connected = TRUE;
        }
        else
        {
            const int connectError = WSAGetLastError();

            if (connectError != WSAEWOULDBLOCK &&
                connectError != WSAEINPROGRESS)
            {
                errorPhase = "connect";
                wsaError = connectError;
            }
            else
            {
                fd_set writeSet;
                fd_set exceptSet;

                FD_ZERO(&writeSet);
                FD_ZERO(&exceptSet);

                FD_SET(sock, &writeSet);
                FD_SET(sock, &exceptSet);

                timeval timeout{};
                timeout.tv_sec = 1;
                timeout.tv_usec = 0;

                const int selectResult = select(
                    0,
                    nullptr,
                    &writeSet,
                    &exceptSet,
                    &timeout);

                if (selectResult == 0)
                {
                    errorPhase = "connect_timeout";
                    wsaError = WSAETIMEDOUT;
                }
                else if (selectResult == SOCKET_ERROR)
                {
                    errorPhase = "connect_select";
                    wsaError = WSAGetLastError();
                }
                else
                {
                    int socketError = 0;
                    int socketErrorLength = sizeof(socketError);

                    if (getsockopt(
                        sock,
                        SOL_SOCKET,
                        SO_ERROR,
                        reinterpret_cast<char*>(&socketError),
                        &socketErrorLength) == SOCKET_ERROR)
                    {
                        errorPhase = "connect_result";
                        wsaError = WSAGetLastError();
                    }
                    else if (socketError != 0)
                    {
                        errorPhase = "connect";
                        wsaError = socketError;
                    }
                    else if (!FD_ISSET(sock, &writeSet))
                    {
                        errorPhase = "connect_select_invalid";
                        wsaError = WSAEINVAL;
                    }
                    else
                    {
                        connected = TRUE;
                    }
                }
            }
        }
    }

    if (connected)
    {
        u_long blocking = 0;

        if (ioctlsocket(sock, FIONBIO, &blocking) == SOCKET_ERROR)
        {
            errorPhase = "connect_blocking";
            wsaError = WSAGetLastError();
        }
        else
        {
            DWORD timeout = 1000;

            if (setsockopt(
                sock,
                SOL_SOCKET,
                SO_RCVTIMEO,
                reinterpret_cast<const char*>(&timeout),
                sizeof(timeout)) == SOCKET_ERROR)
            {
                errorPhase = "set_receive_timeout";
                wsaError = WSAGetLastError();
            }
            else if (setsockopt(
                sock,
                SOL_SOCKET,
                SO_SNDTIMEO,
                reinterpret_cast<const char*>(&timeout),
                sizeof(timeout)) == SOCKET_ERROR)
            {
                errorPhase = "set_send_timeout";
                wsaError = WSAGetLastError();
            }
            else
            {
                readyToCommunicate = TRUE;
            }
        }
    }

    if (readyToCommunicate)
    {
        char request[128]{};

        sprintf_s(
            request,
            sizeof(request),
            "{\"command\":\"SHUTDOWN\",\"pid\":%lu}\n",
            static_cast<unsigned long>(processId));

        const int requestLength = static_cast<int>(strlen(request));

        const int sent = send(
            sock,
            request,
            requestLength,
            0);

        if (sent == SOCKET_ERROR)
        {
            errorPhase = "send";
            wsaError = WSAGetLastError();
        }
        else if (sent != requestLength)
        {
            errorPhase = "send_incomplete";
        }
        else
        {
            char buffer[4096]{};

            const int received = recv(
                sock,
                buffer,
                sizeof(buffer) - 1,
                0);

            if (received == SOCKET_ERROR)
            {
                errorPhase = "recv";
                wsaError = WSAGetLastError();
            }
            else if (received == 0)
            {
                errorPhase = "recv_closed";
            }
            else
            {
                const std::string response(buffer, received);

                if (response.find("\"ok\": true") != std::string::npos ||
                    response.find("\"ok\":true") != std::string::npos)
                {
                    success = TRUE;
                }
                else
                {
                    errorPhase = "response_rejected";
                }
            }
        }
    }

    shutdown(sock, SD_BOTH);
    closesocket(sock);
    WSACleanup();

    return success;
}
PythonProcessStopResult PythonProcess::Stop()
{
    PythonProcessStopResult result{};

    const ULONGLONG startTime = GetTickCount64();

    result.processId = m_processId;

    auto finish = [&result, startTime]()
    {
        result.elapsedMs = GetTickCount64() - startTime;
        return result;
    };

    auto readExitCode = [this, &result]() -> BOOL
    {
        if (!GetExitCodeProcess(m_process, &result.exitCode))
        {
            result.win32Error = GetLastError();
            return FALSE;
        }

        return result.exitCode != STILL_ACTIVE;
    };

    auto finishConfirmed = [this, &result, &readExitCode, &finish](
        PythonProcessStopMethod method)
    {
        result.method = method;
        readExitCode();
        CloseHandles();
        return finish();
    };

    auto tryJobTermination = [this, &result, &readExitCode]() -> BOOL
    {
        if (!m_job)
            return FALSE;

        if (!CloseHandle(m_job))
        {
            result.win32Error = GetLastError();
            return FALSE;
        }

        m_job = nullptr;

        const DWORD waitResult =
            WaitForSingleObject(m_process, 5000);

        if (waitResult == WAIT_OBJECT_0)
        {
            result.method =
                PythonProcessStopMethod::JobObjectTermination;

            readExitCode();

            CloseHandle(m_process);
            m_process = nullptr;
            m_processId = 0;

            return TRUE;
        }

        if (waitResult == WAIT_FAILED)
            result.win32Error = GetLastError();
        else if (waitResult == WAIT_TIMEOUT)
            result.win32Error = ERROR_TIMEOUT;
        else
            result.win32Error = ERROR_INVALID_FUNCTION;

        return FALSE;
    };

    if (!m_process)
    {
        result.method = PythonProcessStopMethod::NotRunning;

        if (m_job)
        {
            CloseHandle(m_job);
            m_job = nullptr;
        }

        m_processId = 0;
        return finish();
    }

    const DWORD initialWait = WaitForSingleObject(m_process, 0);

    if (initialWait == WAIT_OBJECT_0)
    {
        return finishConfirmed(
            PythonProcessStopMethod::AlreadyExited);
    }

    if (initialWait == WAIT_FAILED)
    {
        result.win32Error = GetLastError();

        if (tryJobTermination())
            return finish();

        result.method = PythonProcessStopMethod::TerminationFailed;
        return finish();
    }

    if (initialWait != WAIT_TIMEOUT)
    {
        result.win32Error = ERROR_INVALID_FUNCTION;

        if (tryJobTermination())
            return finish();

        result.method = PythonProcessStopMethod::TerminationFailed;
        return finish();
    }

    if (RequestShutdown(
        m_processId,
        result.shutdownErrorPhase,
        result.shutdownWsaError))
    {
        result.shutdownRequested = TRUE;

        const DWORD shutdownWait =
            WaitForSingleObject(m_process, 5000);

        if (shutdownWait == WAIT_OBJECT_0)
        {
            return finishConfirmed(
                PythonProcessStopMethod::ShutdownRequest);
        }

        if (shutdownWait == WAIT_FAILED)
        {
            result.win32Error = GetLastError();

            if (tryJobTermination())
                return finish();

            result.method =
                PythonProcessStopMethod::TerminationFailed;

            return finish();
        }

        if (shutdownWait != WAIT_TIMEOUT)
        {
            result.win32Error = ERROR_INVALID_FUNCTION;

            if (tryJobTermination())
                return finish();

            result.method =
                PythonProcessStopMethod::TerminationFailed;

            return finish();
        }
    }

    if (!TerminateProcess(m_process, 1))
    {
        const DWORD terminateError = GetLastError();
        const DWORD stateWait = WaitForSingleObject(m_process, 0);

        if (stateWait == WAIT_OBJECT_0)
        {
            result.method = PythonProcessStopMethod::AlreadyExited;
            readExitCode();

            if (result.win32Error == ERROR_SUCCESS)
                result.win32Error = terminateError;

            CloseHandles();
            return finish();
        }

        if (stateWait == WAIT_FAILED)
            result.win32Error = GetLastError();
        else
            result.win32Error = terminateError;

        if (tryJobTermination())
            return finish();

        result.method = PythonProcessStopMethod::TerminationFailed;
        return finish();
    }

    const DWORD terminationWait =
        WaitForSingleObject(m_process, 5000);

    if (terminationWait == WAIT_OBJECT_0)
    {
        return finishConfirmed(
            PythonProcessStopMethod::ForcedTermination);
    }

    if (terminationWait == WAIT_FAILED)
        result.win32Error = GetLastError();
    else
        result.win32Error = ERROR_TIMEOUT;

    if (tryJobTermination())
        return finish();

    result.method = PythonProcessStopMethod::TerminationFailed;
    return finish();
}
PythonProcessState PythonProcess::GetState(DWORD& errorCode) const
{
    errorCode = ERROR_SUCCESS;

    if (!m_process)
        return PythonProcessState::NotRunning;

    const DWORD waitResult = WaitForSingleObject(m_process, 0);

    if (waitResult == WAIT_TIMEOUT)
        return PythonProcessState::Running;

    if (waitResult == WAIT_OBJECT_0)
        return PythonProcessState::NotRunning;

    if (waitResult == WAIT_FAILED)
        errorCode = GetLastError();
    else
        errorCode = ERROR_INVALID_FUNCTION;

    return PythonProcessState::Error;
}

DWORD PythonProcess::GetProcessId() const
{
    return m_processId;
}

const std::wstring& PythonProcess::GetLastStartErrorPhase() const
{
    return m_lastStartErrorPhase;
}

DWORD PythonProcess::GetLastStartErrorCode() const
{
    return m_lastStartErrorCode;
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
