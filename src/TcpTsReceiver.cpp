#include "TcpTsReceiver.h"
#include "TsRingBuffer.h"

#include <array>
#include <cstring>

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
    if (m_port == 0)
        return FALSE;

    if (!m_buffer || !m_buffer->IsValid())
        return FALSE;

    if (m_running)
        return TRUE;

    if (m_thread.joinable() || m_socket != INVALID_SOCKET)
        Stop();

    WSADATA wsaData{};

    if (WSAStartup(MAKEWORD(2, 2), &wsaData) != 0)
        return FALSE;

    m_wsaStarted = true;

    m_socket = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);

    if (m_socket == INVALID_SOCKET)
    {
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
        closesocket(m_socket);
        m_socket = INVALID_SOCKET;

        WSACleanup();
        m_wsaStarted = false;

        return FALSE;
    }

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

    while (!m_stopRequested)
    {
        int received = recv(
            m_socket,
            reinterpret_cast<char*>(buffer.data() + pending),
            static_cast<int>(RECV_SIZE),
            0);

        if (received <= 0)
            break;

        size_t total = pending + static_cast<size_t>(received);

        size_t complete =
            total - (total % PACKET_SIZE);

        if (complete > 0)
        {
            if (!m_buffer->Push(
                buffer.data(),
                static_cast<DWORD>(complete)))
            {
                break;
            }
        }

        pending = total - complete;

        if (pending > 0)
        {
            memmove(
                buffer.data(),
                buffer.data() + complete,
                pending);
        }
    }

    m_running = false;
}
