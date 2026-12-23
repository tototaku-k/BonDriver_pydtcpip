#include "TcpTsReceiver.h"
#include "TsRingBuffer.h"

#include <array>
#include <cstdint>
#include <cstring>
#include <cwchar>
#include <utility>

#pragma comment(lib, "Ws2_32.lib")

TcpTsReceiver::TcpTsReceiver(TsRingBuffer* buffer, WORD port)
    : m_buffer(buffer),
      m_port(port),
      m_socket(INVALID_SOCKET),
      m_running(false),
      m_stopRequested(false),
      m_wsaStarted(false)
{
}

void TcpTsReceiver::SetLogCallback(
    std::function<void(const wchar_t*)> callback)
{
    m_logCallback = std::move(callback);
}

void TcpTsReceiver::Log(const wchar_t* message) const
{
    if (!message || !m_logCallback)
        return;

    try
    {
        m_logCallback(message);
    }
    catch (...)
    {
        OutputDebugStringW(
            L"TcpTsReceiver: log callback failed.\n");
    }
}

TcpTsReceiver::~TcpTsReceiver()
{
    Stop();
}

BOOL TcpTsReceiver::SetPort(WORD port)
{
    if (port == 0 || m_running)
        return FALSE;

    m_port = port;
    return TRUE;
}

BOOL TcpTsReceiver::Start()
{
    wchar_t message[256] = {};

    swprintf_s(
        message,
        _countof(message),
        L"[INFO] TS receiver starting: endpoint=127.0.0.1:%u",
        static_cast<unsigned int>(m_port));

    Log(message);

    if (m_port == 0)
    {
        Log(L"[ERROR] TS receiver start failed: reason=invalid_port");
        return FALSE;
    }

    if (!m_buffer || !m_buffer->IsValid())
    {
        Log(L"[ERROR] TS receiver start failed: reason=invalid_ring_buffer");
        return FALSE;
    }

    if (m_running)
        return TRUE;

    if (m_thread.joinable() || m_socket != INVALID_SOCKET)
        Stop();

    WSADATA wsaData{};

    const int startupResult =
        WSAStartup(MAKEWORD(2, 2), &wsaData);

    if (startupResult != 0)
    {
        swprintf_s(
            message,
            _countof(message),
            L"[ERROR] TS receiver WSAStartup failed: wsa_error=%d",
            startupResult);

        Log(message);
        return FALSE;
    }

    m_wsaStarted = true;

    m_socket = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);

    if (m_socket == INVALID_SOCKET)
    {
        const int error = WSAGetLastError();

        swprintf_s(
            message,
            _countof(message),
            L"[ERROR] TS receiver socket creation failed: wsa_error=%d",
            error);

        Log(message);

        WSACleanup();
        m_wsaStarted = false;
        return FALSE;
    }

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(m_port);
    address.sin_addr.s_addr = inet_addr("127.0.0.1");

    if (connect(
        m_socket,
        reinterpret_cast<sockaddr*>(&address),
        sizeof(address)) == SOCKET_ERROR)
    {
        const int error = WSAGetLastError();

        swprintf_s(
            message,
            _countof(message),
            L"[ERROR] TS receiver connect failed: endpoint=127.0.0.1:%u wsa_error=%d",
            static_cast<unsigned int>(m_port),
            error);

        Log(message);

        closesocket(m_socket);
        m_socket = INVALID_SOCKET;

        WSACleanup();
        m_wsaStarted = false;

        return FALSE;
    }

    Log(L"[INFO] TS receiver TCP connected.");

    m_stopRequested = false;
    m_running = true;

    try
    {
        m_thread = std::thread(
            &TcpTsReceiver::ReceiveLoop,
            this);
    }
    catch (...)
    {
        Log(L"[ERROR] TS receiver thread creation failed.");

        m_running = false;

        closesocket(m_socket);
        m_socket = INVALID_SOCKET;

        WSACleanup();
        m_wsaStarted = false;

        return FALSE;
    }

    return TRUE;
}

void TcpTsReceiver::Stop()
{
    m_stopRequested = true;

    if (m_socket != INVALID_SOCKET)
        shutdown(m_socket, SD_BOTH);

    if (m_thread.joinable())
        m_thread.join();

    if (m_socket != INVALID_SOCKET)
    {
        closesocket(m_socket);
        m_socket = INVALID_SOCKET;
    }

    m_running = false;

    if (m_wsaStarted)
    {
        WSACleanup();
        m_wsaStarted = false;
    }
}

BOOL TcpTsReceiver::IsRunning() const
{
    return m_running;
}

void TcpTsReceiver::ReceiveLoop()
{
    constexpr size_t PACKET_SIZE = 188;
    constexpr size_t RECV_SIZE = 65536;

    std::array<BYTE, RECV_SIZE + PACKET_SIZE> buffer{};

    size_t pending = 0;

    std::uint64_t totalReceivedBytes = 0;
    std::uint64_t totalCompleteTsBytes = 0;
    std::uint64_t totalPushedBytes = 0;
    const std::uint64_t droppedBytesAtStart =
        m_buffer->GetDroppedBytes();

    bool firstDataReceived = false;

    enum class TerminationReason
    {
        Unknown,
        StopRequested,
        PeerClosed,
        ReceiveError,
        RingBufferPushFailed
    };

    TerminationReason terminationReason =
        TerminationReason::Unknown;
    int receiveError = 0;

    while (!m_stopRequested)
    {
        const int received = recv(
            m_socket,
            reinterpret_cast<char*>(buffer.data() + pending),
            static_cast<int>(RECV_SIZE),
            0);

        if (received == 0)
        {
            terminationReason =
                m_stopRequested
                    ? TerminationReason::StopRequested
                    : TerminationReason::PeerClosed;
            break;
        }

        if (received == SOCKET_ERROR)
        {
            const int error = WSAGetLastError();

            if (m_stopRequested)
            {
                terminationReason = TerminationReason::StopRequested;
            }
            else
            {
                terminationReason = TerminationReason::ReceiveError;
                receiveError = error;
            }

            break;
        }

        totalReceivedBytes +=
            static_cast<std::uint64_t>(received);

        const size_t total =
            pending + static_cast<size_t>(received);

        const size_t complete =
            total - (total % PACKET_SIZE);

        pending = total - complete;

        totalCompleteTsBytes +=
            static_cast<std::uint64_t>(complete);

        if (!firstDataReceived)
        {
            wchar_t message[256] = {};

            swprintf_s(
                message,
                _countof(message),
                L"[INFO] TS receiver first data received: tcp_bytes=%d complete_ts_bytes=%llu",
                received,
                static_cast<unsigned long long>(complete));

            Log(message);

            firstDataReceived = true;
        }

        if (complete > 0)
        {
            if (!m_buffer->Push(
                buffer.data(),
                static_cast<DWORD>(complete)))
            {
                terminationReason = TerminationReason::RingBufferPushFailed;
                break;
            }

            totalPushedBytes +=
                static_cast<std::uint64_t>(complete);
        }

        if (pending > 0)
        {
            memmove(
                buffer.data(),
                buffer.data() + complete,
                pending);
        }
    }

    if (terminationReason == TerminationReason::Unknown &&
        m_stopRequested)
    {
        terminationReason = TerminationReason::StopRequested;
    }

    const wchar_t* terminationReasonText = L"unknown";

    switch (terminationReason)
    {
    case TerminationReason::StopRequested:
        terminationReasonText = L"stop_requested";
        break;

    case TerminationReason::PeerClosed:
        terminationReasonText = L"peer_closed";
        break;

    case TerminationReason::ReceiveError:
        terminationReasonText = L"recv_error";
        break;

    case TerminationReason::RingBufferPushFailed:
        terminationReasonText = L"ring_buffer_push_failed";
        break;

    case TerminationReason::Unknown:
    default:
        break;
    }

    m_running = false;

    const std::uint64_t droppedBytesAtEnd =
        m_buffer->GetDroppedBytes();

    const std::uint64_t droppedBytes =
        droppedBytesAtEnd >= droppedBytesAtStart
            ? droppedBytesAtEnd - droppedBytesAtStart
            : droppedBytesAtEnd;

    wchar_t summary[512] = {};

    swprintf_s(
        summary,
        _countof(summary),
        L"[INFO] TS receiver stopped: reason=%s tcp_received_bytes=%llu complete_ts_bytes=%llu pushed_bytes=%llu ring_dropped_bytes=%llu pending_bytes=%zu",
        terminationReasonText,
        static_cast<unsigned long long>(totalReceivedBytes),
        static_cast<unsigned long long>(totalCompleteTsBytes),
        static_cast<unsigned long long>(totalPushedBytes),
        static_cast<unsigned long long>(droppedBytes),
        pending);

    Log(summary);

    if (receiveError != 0)
    {
        swprintf_s(
            summary,
            _countof(summary),
            L"[ERROR] TS receiver recv failed: wsa_error=%d",
            receiveError);

        Log(summary);
    }
}
