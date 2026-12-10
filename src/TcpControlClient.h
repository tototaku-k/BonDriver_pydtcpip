#pragma once

#include <winsock2.h>
#include <windows.h>

#include <string>
#include <vector>

struct ChannelInfo
{
    DWORD index;
    std::wstring broadcastType;
    std::wstring name;
    std::wstring channelNumber;
    std::wstring nid;
    std::wstring tsid;
    std::wstring sid;
};

struct ProgramInfo
{
    BOOL available = FALSE;
    std::wstring title;
    std::wstring scheduledStartTime;
    std::wstring scheduledEndTime;
    std::wstring description;
    std::wstring longDescription;
};

class TcpControlClient
{
public:
    BOOL SetPort(WORD port);
    BOOL Ping();
    BOOL GetChannels(std::vector<ChannelInfo>& channels);
    BOOL GetCurrentProgram(ProgramInfo& program);
    BOOL SelectChannel(DWORD index);
    BOOL StopStream();

private:
    BOOL SendCommand(const char* request, std::string* response = nullptr);

    WORD m_port = 47621;
};