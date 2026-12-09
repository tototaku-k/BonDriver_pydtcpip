#pragma once

#include <windows.h>
#include <cstdint>

class TsRingBuffer
{
public:
    static constexpr DWORD TS_PACKET_SIZE = 188;
    static constexpr DWORD READ_BLOCK_SIZE = TS_PACKET_SIZE * 256;
    static constexpr DWORD RING_PACKET_COUNT = 174762;
    static constexpr DWORD RING_BUFFER_SIZE =
        TS_PACKET_SIZE * RING_PACKET_COUNT;

    TsRingBuffer();
    ~TsRingBuffer();

    TsRingBuffer(const TsRingBuffer&) = delete;
    TsRingBuffer& operator=(const TsRingBuffer&) = delete;

    BOOL IsValid() const;

    BOOL Push(const BYTE* data, DWORD size);

    BOOL Read(
        BYTE** destination,
        DWORD* size,
        DWORD* remain);

    BOOL Read(
        BYTE* destination,
        DWORD* size,
        DWORD* remain);

    void Purge();
    DWORD GetReadyCount();
    DWORD GetBufferedBytes();
    uint64_t GetDroppedBytes();

    DWORD Wait(DWORD timeout);
    void Wake();

private:
    CRITICAL_SECTION m_lock;
    HANDLE m_streamEvent;

    BYTE* m_buffer;
    BYTE* m_readBuffer;

    DWORD m_readPosition;
    DWORD m_writePosition;
    DWORD m_usedBytes;

    uint64_t m_droppedBytes;
};
