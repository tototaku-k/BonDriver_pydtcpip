#pragma once

#include <winsock2.h>
#include <windows.h>
#include <atomic>
#include <functional>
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
    void SetLogCallback(std::function<void(const wchar_t*)> callback);
    BOOL Start();
    void Stop();

    BOOL IsRunning() const;

private:
    void ReceiveLoop();
    void Log(const wchar_t* message) const;

    TsRingBuffer* m_buffer;
    WORD m_port;

    SOCKET m_socket;
    std::thread m_thread;
    std::atomic<bool> m_running;
    std::atomic<bool> m_stopRequested;
    bool m_wsaStarted;
    std::function<void(const wchar_t*)> m_logCallback;
};
