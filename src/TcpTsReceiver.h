#pragma once

#include <winsock2.h>
#include <windows.h>
#include <atomic>
#include <thread>

class TsRingBuffer;

class TcpTsReceiver
{
public:
    explicit TcpTsReceiver(TsRingBuffer* buffer, WORD port = 47622);
    ~TcpTsReceiver();

    TcpTsReceiver(const TcpTsReceiver&) = delete;
    TcpTsReceiver& operator=(const TcpTsReceiver&) = delete;

    BOOL SetPort(WORD port);
    BOOL Start();
    void Stop();

    BOOL IsRunning() const;

private:
    void ReceiveLoop();

    TsRingBuffer* m_buffer;
    WORD m_port;

    SOCKET m_socket;
    std::thread m_thread;
    std::atomic<bool> m_running;
    std::atomic<bool> m_stopRequested;
    bool m_wsaStarted;
};
