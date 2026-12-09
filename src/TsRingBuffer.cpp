#include "TsRingBuffer.h"

#include <algorithm>
#include <cstdlib>
#include <cstring>

TsRingBuffer::TsRingBuffer()
    : m_streamEvent(nullptr),
      m_buffer(nullptr),
      m_readBuffer(nullptr),
      m_readPosition(0),
      m_writePosition(0),
      m_usedBytes(0),
      m_droppedBytes(0)
{
    InitializeCriticalSection(&m_lock);

    m_buffer = static_cast<BYTE*>(malloc(RING_BUFFER_SIZE));
    m_readBuffer = static_cast<BYTE*>(malloc(READ_BLOCK_SIZE));

    m_streamEvent = CreateEvent(
        nullptr,
        TRUE,
        FALSE,
        nullptr);

    if (!m_buffer || !m_readBuffer || !m_streamEvent)
    {
        if (m_buffer)
        {
            free(m_buffer);
            m_buffer = nullptr;
        }

        if (m_readBuffer)
        {
            free(m_readBuffer);
            m_readBuffer = nullptr;
        }

        if (m_streamEvent)
        {
            CloseHandle(m_streamEvent);
            m_streamEvent = nullptr;
        }
    }
}

TsRingBuffer::~TsRingBuffer()
{
    if (m_streamEvent)
        CloseHandle(m_streamEvent);

    if (m_buffer)
        free(m_buffer);

    if (m_readBuffer)
        free(m_readBuffer);

    DeleteCriticalSection(&m_lock);
}

BOOL TsRingBuffer::IsValid() const
{
    return m_buffer && m_readBuffer && m_streamEvent;
}

BOOL TsRingBuffer::Push(const BYTE* data, DWORD size)
{
    if (!IsValid() || !data || size == 0)
        return FALSE;

    // TS packet boundary alignment is required.
    if (size % TS_PACKET_SIZE != 0)
        return FALSE;

    EnterCriticalSection(&m_lock);

    // If a single input block exceeds capacity,
    // retain its newest complete TS packets.
    if (size > RING_BUFFER_SIZE)
    {
        DWORD excess = size - RING_BUFFER_SIZE;
        excess = (excess / TS_PACKET_SIZE) * TS_PACKET_SIZE;

        data += excess;
        size -= excess;
        m_droppedBytes += excess;
    }

    // Drop the oldest complete TS packets if necessary.
    DWORD freeBytes = RING_BUFFER_SIZE - m_usedBytes;

    if (size > freeBytes)
    {
        DWORD dropBytes = size - freeBytes;
        dropBytes =
            ((dropBytes + TS_PACKET_SIZE - 1) / TS_PACKET_SIZE)
            * TS_PACKET_SIZE;

        if (dropBytes > m_usedBytes)
            dropBytes = m_usedBytes;

        m_readPosition =
            (m_readPosition + dropBytes) % RING_BUFFER_SIZE;

        m_usedBytes -= dropBytes;
        m_droppedBytes += dropBytes;
    }

    DWORD tail = RING_BUFFER_SIZE - m_writePosition;
    DWORD firstPart = (std::min)(size, tail);
    DWORD secondPart = size - firstPart;

    memcpy(m_buffer + m_writePosition, data, firstPart);

    if (secondPart > 0)
        memcpy(m_buffer, data + firstPart, secondPart);

    m_writePosition =
        (m_writePosition + size) % RING_BUFFER_SIZE;

    m_usedBytes += size;

    SetEvent(m_streamEvent);

    LeaveCriticalSection(&m_lock);

    return TRUE;
}

BOOL TsRingBuffer::Read(
    BYTE** destination,
    DWORD* size,
    DWORD* remain)
{
    if (!IsValid() || !destination || !size)
        return FALSE;

    EnterCriticalSection(&m_lock);

    DWORD readSize = (std::min)(m_usedBytes, READ_BLOCK_SIZE);

    DWORD tail = RING_BUFFER_SIZE - m_readPosition;
    DWORD firstPart = (std::min)(readSize, tail);
    DWORD secondPart = readSize - firstPart;

    if (firstPart > 0)
    {
        memcpy(
            m_readBuffer,
            m_buffer + m_readPosition,
            firstPart);
    }

    if (secondPart > 0)
    {
        memcpy(
            m_readBuffer + firstPart,
            m_buffer,
            secondPart);
    }

    m_readPosition =
        (m_readPosition + readSize) % RING_BUFFER_SIZE;

    m_usedBytes -= readSize;

    *destination = m_readBuffer;
    *size = readSize;

    if (remain)
    {
        *remain =
            (m_usedBytes + READ_BLOCK_SIZE - 1)
            / READ_BLOCK_SIZE;
    }

    if (m_usedBytes == 0)
        ResetEvent(m_streamEvent);

    LeaveCriticalSection(&m_lock);

    return TRUE;
}

BOOL TsRingBuffer::Read(
    BYTE* destination,
    DWORD* size,
    DWORD* remain)
{
    if (!destination || !size)
        return FALSE;

    BYTE* source = nullptr;
    DWORD readSize = 0;

    if (!Read(&source, &readSize, remain))
        return FALSE;

    if (readSize > 0)
        memcpy(destination, source, readSize);

    *size = readSize;

    return TRUE;
}

void TsRingBuffer::Purge()
{
    if (!IsValid())
        return;

    EnterCriticalSection(&m_lock);

    m_readPosition = 0;
    m_writePosition = 0;
    m_usedBytes = 0;

    ResetEvent(m_streamEvent);

    LeaveCriticalSection(&m_lock);
}

DWORD TsRingBuffer::GetReadyCount()
{
    if (!IsValid())
        return 0;

    EnterCriticalSection(&m_lock);

    DWORD count =
        (m_usedBytes + READ_BLOCK_SIZE - 1) / READ_BLOCK_SIZE;

    LeaveCriticalSection(&m_lock);

    return count;
}

DWORD TsRingBuffer::GetBufferedBytes()
{
    if (!IsValid())
        return 0;

    EnterCriticalSection(&m_lock);
    DWORD result = m_usedBytes;
    LeaveCriticalSection(&m_lock);

    return result;
}

uint64_t TsRingBuffer::GetDroppedBytes()
{
    if (!IsValid())
        return 0;

    EnterCriticalSection(&m_lock);
    uint64_t result = m_droppedBytes;
    LeaveCriticalSection(&m_lock);

    return result;
}

DWORD TsRingBuffer::Wait(DWORD timeout)
{
    if (!m_streamEvent)
        return WAIT_FAILED;

    return WaitForSingleObject(
        m_streamEvent,
        timeout == 0 ? INFINITE : timeout);
}

void TsRingBuffer::Wake()
{
    if (m_streamEvent)
        SetEvent(m_streamEvent);
}
