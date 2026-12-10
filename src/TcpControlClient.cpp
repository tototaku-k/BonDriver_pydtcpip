#include "TcpControlClient.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#pragma comment(lib, "Ws2_32.lib")

using json = nlohmann::json;

namespace
{
    constexpr size_t MAX_RESPONSE_SIZE = 1024 * 1024;
    constexpr int COMMAND_TIMEOUT_MS = 5000;
    constexpr int CONNECT_TIMEOUT_MS = 1000;

    BOOL Utf8ToWide(const std::string& source, std::wstring& destination)
    {
        if (source.empty())
        {
            destination.clear();
            return TRUE;
        }

        if (source.size() > static_cast<size_t>((std::numeric_limits<int>::max)()))
            return FALSE;

        int sourceLength = static_cast<int>(source.size());

        int requiredLength = MultiByteToWideChar(
            CP_UTF8,
            MB_ERR_INVALID_CHARS,
            source.data(),
            sourceLength,
            nullptr,
            0);

        if (requiredLength <= 0)
            return FALSE;

        std::wstring converted(
            static_cast<size_t>(requiredLength),
            L'\0');

        int convertedLength = MultiByteToWideChar(
            CP_UTF8,
            MB_ERR_INVALID_CHARS,
            source.data(),
            sourceLength,
            &converted[0],
            requiredLength);

        if (convertedLength != requiredLength)
            return FALSE;

        destination = std::move(converted);
        return TRUE;
    }

    BOOL GetRequiredString(
        const json& object,
        const char* key,
        std::string& value)
    {
        auto it = object.find(key);

        if (it == object.end() || !it->is_string())
            return FALSE;

        value = it->get<std::string>();
        return TRUE;
    }

    BOOL GetUnsignedValue(
        const json& object,
        const char* key,
        uint64_t& value)
    {
        auto it = object.find(key);

        if (it == object.end() || !it->is_number_integer())
            return FALSE;

        if (it->is_number_unsigned())
        {
            value = it->get<uint64_t>();
            return TRUE;
        }

        int64_t signedValue = it->get<int64_t>();

        if (signedValue < 0)
            return FALSE;

        value = static_cast<uint64_t>(signedValue);
        return TRUE;
    }

    BOOL WaitForSocket(
        SOCKET sock,
        BOOL write,
        const std::chrono::steady_clock::time_point& deadline)
    {
        while (true)
        {
            auto now = std::chrono::steady_clock::now();

            if (now >= deadline)
                return FALSE;

            auto remaining =
                std::chrono::duration_cast<std::chrono::microseconds>(
                    deadline - now);

            timeval timeout{};
            timeout.tv_sec =
                static_cast<long>(remaining.count() / 1000000);
            timeout.tv_usec =
                static_cast<long>(remaining.count() % 1000000);

            fd_set socketSet;
            FD_ZERO(&socketSet);
            FD_SET(sock, &socketSet);

            int result = select(
                0,
                write ? nullptr : &socketSet,
                write ? &socketSet : nullptr,
                nullptr,
                &timeout);

            if (result > 0)
                return TRUE;

            if (result == 0)
                return FALSE;

            if (WSAGetLastError() != WSAEINTR)
                return FALSE;
        }
    }
}

BOOL TcpControlClient::SetPort(WORD port)
{
    if (port == 0)
        return FALSE;

    m_port = port;
    return TRUE;
}

BOOL TcpControlClient::SendCommand(
    const char* request,
    std::string* response)
{
    if (request == nullptr)
        return FALSE;

    WSADATA wsaData{};

    if (WSAStartup(MAKEWORD(2, 2), &wsaData) != 0)
        return FALSE;

    SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);

    if (sock == INVALID_SOCKET)
    {
        WSACleanup();
        return FALSE;
    }

    BOOL success = FALSE;

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(m_port);
    address.sin_addr.s_addr = inet_addr("127.0.0.1");

    u_long nonBlocking = 1;

    if (ioctlsocket(sock, FIONBIO, &nonBlocking) == 0)
    {
        int connectResult = connect(
            sock,
            reinterpret_cast<sockaddr*>(&address),
            sizeof(address));

        BOOL connected = FALSE;

        if (connectResult == 0)
        {
            connected = TRUE;
        }
        else
        {
            int error = WSAGetLastError();

            if (error == WSAEWOULDBLOCK ||
                error == WSAEINPROGRESS)
            {
                auto connectDeadline =
                    std::chrono::steady_clock::now() +
                    std::chrono::milliseconds(CONNECT_TIMEOUT_MS);

                if (WaitForSocket(sock, TRUE, connectDeadline))
                {
                    int socketError = 0;
                    int errorLength = sizeof(socketError);

                    if (getsockopt(
                        sock,
                        SOL_SOCKET,
                        SO_ERROR,
                        reinterpret_cast<char*>(&socketError),
                        &errorLength) == 0 &&
                        socketError == 0)
                    {
                        connected = TRUE;
                    }
                }
            }
        }

        if (connected)
        {
            auto deadline =
                std::chrono::steady_clock::now() +
                std::chrono::milliseconds(COMMAND_TIMEOUT_MS);

            std::string payload(request);
            payload += "\n";

            size_t sent = 0;

            while (sent < payload.size())
            {
                if (!WaitForSocket(sock, TRUE, deadline))
                    break;

                int result = send(
                    sock,
                    payload.data() + sent,
                    static_cast<int>(payload.size() - sent),
                    0);

                if (result > 0)
                {
                    sent += static_cast<size_t>(result);
                    continue;
                }

                if (result == SOCKET_ERROR &&
                    WSAGetLastError() == WSAEWOULDBLOCK)
                {
                    continue;
                }

                break;
            }

            if (sent == payload.size())
            {
                std::string receivedData;
                char buffer[4096];

                while (receivedData.find('\n') == std::string::npos)
                {
                    if (!WaitForSocket(sock, FALSE, deadline))
                        break;

                    int received = recv(
                        sock,
                        buffer,
                        sizeof(buffer),
                        0);

                    if (received > 0)
                    {
                        receivedData.append(
                            buffer,
                            static_cast<size_t>(received));

                        if (receivedData.size() > MAX_RESPONSE_SIZE)
                            break;

                        continue;
                    }

                    if (received == SOCKET_ERROR &&
                        WSAGetLastError() == WSAEWOULDBLOCK)
                    {
                        continue;
                    }

                    break;
                }

                size_t newlinePosition = receivedData.find('\n');

                if (newlinePosition != std::string::npos &&
                    newlinePosition <= MAX_RESPONSE_SIZE)
                {
                    std::string responseLine =
                        receivedData.substr(0, newlinePosition);

                    try
                    {
                        json parsed = json::parse(responseLine);

                        auto ok = parsed.find("ok");

                        if (parsed.is_object() &&
                            ok != parsed.end() &&
                            ok->is_boolean() &&
                            ok->get<bool>())
                        {
                            if (response != nullptr)
                                *response = std::move(responseLine);

                            success = TRUE;
                        }
                    }
                    catch (const json::exception&)
                    {
                        success = FALSE;
                    }
                }
            }
        }
    }

    shutdown(sock, SD_BOTH);
    closesocket(sock);
    WSACleanup();

    return success;
}

BOOL TcpControlClient::GetChannels(
    std::vector<ChannelInfo>& channels)
{
    std::string response;

    if (!SendCommand(
        "{\"command\":\"GET_CHANNELS\"}",
        &response))
    {
        return FALSE;
    }

    try
    {
        json root = json::parse(response);

        if (!root.is_object())
            return FALSE;

        auto ok = root.find("ok");

        if (ok == root.end() ||
            !ok->is_boolean() ||
            !ok->get<bool>())
        {
            return FALSE;
        }

        uint64_t count = 0;

        if (!GetUnsignedValue(root, "count", count))
            return FALSE;

        auto channelArray = root.find("channels");

        if (channelArray == root.end() ||
            !channelArray->is_array())
        {
            return FALSE;
        }

        if (count != channelArray->size())
            return FALSE;

        if (count > MAX_RESPONSE_SIZE / 32)
            return FALSE;

        std::vector<ChannelInfo> parsedChannels;
        parsedChannels.reserve(static_cast<size_t>(count));

        for (const auto& item : *channelArray)
        {
            if (!item.is_object())
                return FALSE;

            uint64_t index = 0;

            if (!GetUnsignedValue(item, "index", index) ||
                index > (std::numeric_limits<DWORD>::max)())
            {
                return FALSE;
            }

            std::string broadcastType;
            std::string name;
            std::string channelNumber;
            std::string nid;
            std::string tsid;
            std::string sid;

            if (!GetRequiredString(item, "broadcast_type", broadcastType) ||
                !GetRequiredString(item, "name", name) ||
                !GetRequiredString(item, "channel_number", channelNumber) ||
                !GetRequiredString(item, "nid", nid) ||
                !GetRequiredString(item, "tsid", tsid) ||
                !GetRequiredString(item, "sid", sid))
            {
                return FALSE;
            }

            if (broadcastType != "GR" &&
                broadcastType != "BS" &&
                broadcastType != "CS")
            {
                return FALSE;
            }

            ChannelInfo channel{};

            channel.index = static_cast<DWORD>(index);

            if (!Utf8ToWide(broadcastType, channel.broadcastType) ||
                !Utf8ToWide(name, channel.name) ||
                !Utf8ToWide(channelNumber, channel.channelNumber) ||
                !Utf8ToWide(nid, channel.nid) ||
                !Utf8ToWide(tsid, channel.tsid) ||
                !Utf8ToWide(sid, channel.sid))
            {
                return FALSE;
            }

            parsedChannels.push_back(std::move(channel));
        }

        channels = std::move(parsedChannels);
        return TRUE;
    }
    catch (const json::exception&)
    {
        return FALSE;
    }
    catch (...)
    {
        return FALSE;
    }
}


BOOL TcpControlClient::GetCurrentProgram(
    ProgramInfo& program)
{
    program = ProgramInfo{};

    std::string response;

    if (!SendCommand(
        "{\"command\":\"GET_CURRENT_PROGRAM\"}",
        &response))
    {
        return FALSE;
    }

    try
    {
        json root = json::parse(response);

        if (!root.is_object())
            return FALSE;

        auto ok = root.find("ok");

        if (ok == root.end() ||
            !ok->is_boolean() ||
            !ok->get<bool>())
        {
            return FALSE;
        }

        auto available = root.find("available");

        if (available == root.end() ||
            !available->is_boolean())
        {
            return FALSE;
        }

        if (!available->get<bool>())
            return TRUE;

        auto programObject = root.find("program");

        if (programObject == root.end() ||
            !programObject->is_object())
        {
            return FALSE;
        }

        auto getOptionalString =
            [](const json& object,
               const char* key,
               std::wstring& destination) -> BOOL
        {
            auto it = object.find(key);

            if (it == object.end() || it->is_null())
            {
                destination.clear();
                return TRUE;
            }

            if (!it->is_string())
                return FALSE;

            std::string value = it->get<std::string>();

            return Utf8ToWide(value, destination);
        };

        ProgramInfo parsed{};

        if (!getOptionalString(
                *programObject, "title", parsed.title) ||
            !getOptionalString(
                *programObject,
                "scheduled_start_time",
                parsed.scheduledStartTime) ||
            !getOptionalString(
                *programObject,
                "scheduled_end_time",
                parsed.scheduledEndTime) ||
            !getOptionalString(
                *programObject,
                "description",
                parsed.description) ||
            !getOptionalString(
                *programObject,
                "long_description",
                parsed.longDescription))
        {
            return FALSE;
        }

        parsed.available = TRUE;
        program = std::move(parsed);

        return TRUE;
    }
    catch (const json::exception&)
    {
        return FALSE;
    }
    catch (...)
    {
        return FALSE;
    }
}
BOOL TcpControlClient::SelectChannel(DWORD index)
{
    char request[128];

    sprintf_s(
        request,
        "{\"command\":\"SELECT\",\"index\":%lu}",
        static_cast<unsigned long>(index));

    return SendCommand(request);
}

BOOL TcpControlClient::StopStream()
{
    return SendCommand("{\"command\":\"STOP\"}");
}

BOOL TcpControlClient::Ping()
{
    return SendCommand("{\"command\":\"PING\"}");
}