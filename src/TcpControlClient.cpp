#include "TcpControlClient.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <vector>
#include <utility>

#include <nlohmann/json.hpp>

#pragma comment(lib, "Ws2_32.lib")

using json = nlohmann::json;

namespace
{
    constexpr size_t MAX_RESPONSE_SIZE = 1024 * 1024;
    constexpr int COMMAND_TIMEOUT_MS = 5000;
    constexpr int CONNECT_TIMEOUT_MS = 1000;
    enum class SocketWaitResult
    {
        Ready,
        Timeout,
        Error
    };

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

    SocketWaitResult WaitForSocket(
        SOCKET sock,
        BOOL write,
        const std::chrono::steady_clock::time_point& deadline,
        int& socketError)
    {
        socketError = 0;

        while (true)
        {
            auto now = std::chrono::steady_clock::now();

            if (now >= deadline)
                return SocketWaitResult::Timeout;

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
                return SocketWaitResult::Ready;

            if (result == 0)
                return SocketWaitResult::Timeout;

            socketError = WSAGetLastError();

            if (socketError == WSAEINTR)
            {
                socketError = 0;
                continue;
            }

            return SocketWaitResult::Error;
        }
    }
}

void TcpControlClient::SetLogCallback(
    std::function<void(const wchar_t*)> callback)
{
    m_logCallback = std::move(callback);
}

void TcpControlClient::Log(const wchar_t* message) const
{
    if (!message || !m_logCallback)
        return;

    try
    {
        std::wstring fullMessage = L"[TcpControlClient] ";
        fullMessage += message;
        m_logCallback(fullMessage.c_str());
    }
    catch (...)
    {
        OutputDebugStringW(
            L"TcpControlClient: log callback failed.\n");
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

    int startupResult = WSAStartup(MAKEWORD(2, 2), &wsaData);

    if (startupResult != 0)
    {
        std::wstring logMessage =
            L"WSAStartup failed: wsa_error=" +
            std::to_wstring(startupResult);
        Log(logMessage.c_str());
        return FALSE;
    }

    SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);

    if (sock == INVALID_SOCKET)
    {
        int socketError = WSAGetLastError();

        std::wstring logMessage =
            L"Socket creation failed: wsa_error=" +
            std::to_wstring(socketError);
        Log(logMessage.c_str());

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

                int waitError = 0;
                SocketWaitResult waitResult =
                    WaitForSocket(sock, TRUE, connectDeadline, waitError);

                if (waitResult == SocketWaitResult::Ready)
                {
                    int socketError = 0;
                    int errorLength = sizeof(socketError);

                    int optionResult = getsockopt(
                        sock,
                        SOL_SOCKET,
                        SO_ERROR,
                        reinterpret_cast<char*>(&socketError),
                        &errorLength);

                    if (optionResult == 0)
                    {
                        if (socketError == 0)
                        {
                            connected = TRUE;
                        }
                        else
                        {
                            std::wstring logMessage =
                                L"Connect completion failed: socket_error=" +
                                std::to_wstring(socketError);
                            Log(logMessage.c_str());
                        }
                    }
                    else
                    {
                        int optionError = WSAGetLastError();

                        std::wstring logMessage =
                            L"Connect completion getsockopt failed: wsa_error=" +
                            std::to_wstring(optionError);
                        Log(logMessage.c_str());
                    }
                }
                else
                {
                    const wchar_t* resultText =
                        waitResult == SocketWaitResult::Timeout
                            ? L"timeout"
                            : L"error";

                    std::wstring logMessage =
                        L"Connect wait failed: result=";
                    logMessage += resultText;

                    if (waitResult == SocketWaitResult::Error)
                    {
                        logMessage += L", wsa_error=";
                        logMessage += std::to_wstring(waitError);
                    }

                    Log(logMessage.c_str());
                }
            }
            else
            {
                std::wstring logMessage =
                    L"Connect failed: wsa_error=" +
                    std::to_wstring(error);
                Log(logMessage.c_str());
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
                int waitError = 0;
                SocketWaitResult waitResult =
                    WaitForSocket(sock, TRUE, deadline, waitError);

                if (waitResult != SocketWaitResult::Ready)
                {
                    const wchar_t* resultText =
                        waitResult == SocketWaitResult::Timeout
                            ? L"timeout"
                            : L"error";

                    std::wstring logMessage =
                        L"Send wait failed: result=";
                    logMessage += resultText;

                    if (waitResult == SocketWaitResult::Error)
                    {
                        logMessage += L", wsa_error=";
                        logMessage += std::to_wstring(waitError);
                    }

                    Log(logMessage.c_str());
                    break;
                }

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

                if (result == SOCKET_ERROR)
                {
                    int sendError = WSAGetLastError();

                    if (sendError == WSAEWOULDBLOCK)
                        continue;

                    std::wstring logMessage =
                        L"Send failed: wsa_error=" +
                        std::to_wstring(sendError);
                    Log(logMessage.c_str());
                    break;
                }

                if (result == 0)
                {
                    Log(L"Send returned zero bytes.");
                    break;
                }
            }

            if (sent == payload.size())
            {
                std::string receivedData;
                char buffer[4096];

                while (receivedData.find('\n') == std::string::npos)
                {
                    int waitError = 0;
                    SocketWaitResult waitResult =
                        WaitForSocket(sock, FALSE, deadline, waitError);

                    if (waitResult != SocketWaitResult::Ready)
                    {
                        const wchar_t* resultText =
                            waitResult == SocketWaitResult::Timeout
                                ? L"timeout"
                                : L"error";

                        std::wstring logMessage =
                            L"Receive wait failed: result=";
                        logMessage += resultText;

                        if (waitResult == SocketWaitResult::Error)
                        {
                            logMessage += L", wsa_error=";
                            logMessage += std::to_wstring(waitError);
                        }

                        Log(logMessage.c_str());
                        break;
                    }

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
                        {
                            Log(L"Response size exceeded MAX_RESPONSE_SIZE.");
                            break;
                        }

                        continue;
                    }

                    if (received == SOCKET_ERROR)
                    {
                        int receiveError = WSAGetLastError();

                        if (receiveError == WSAEWOULDBLOCK)
                            continue;

                        std::wstring logMessage =
                            L"Receive failed: wsa_error=" +
                            std::to_wstring(receiveError);
                        Log(logMessage.c_str());
                        break;
                    }

                    if (received == 0)
                    {
                        Log(L"Receive returned zero bytes: peer closed connection.");
                        break;
                    }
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

                        if (!parsed.is_object())
                        {
                            Log(L"Invalid JSON response: root is not an object.");
                        }
                        else
                        {
                            auto ok = parsed.find("ok");

                            if (ok == parsed.end())
                            {
                                Log(L"Invalid JSON response: missing ok field.");
                            }
                            else if (!ok->is_boolean())
                            {
                                Log(L"Invalid JSON response: ok field is not boolean.");
                            }
                            else if (!ok->get<bool>())
                            {
                                Log(L"Server returned ok=false.");
                            }
                            else
                            {
                                if (response != nullptr)
                                    *response = std::move(responseLine);

                                success = TRUE;
                            }
                        }
                    }
                    catch (const json::parse_error& error)
                    {
                        std::wstring logMessage =
                            L"JSON parse failed: id=" +
                            std::to_wstring(error.id) +
                            L", byte=" +
                            std::to_wstring(error.byte);
                        Log(logMessage.c_str());

                        success = FALSE;
                    }
                    catch (const json::exception& error)
                    {
                        std::wstring logMessage =
                            L"JSON exception: id=" +
                            std::to_wstring(error.id);
                        Log(logMessage.c_str());

                        success = FALSE;
                    }
                }
            }
        }
    }
    else
    {
        int ioctlError = WSAGetLastError();

        std::wstring logMessage =
            L"ioctlsocket failed: wsa_error=" +
            std::to_wstring(ioctlError);
        Log(logMessage.c_str());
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
        {
            Log(L"GetChannels failed: JSON root is not an object.");
            return FALSE;
        }

        auto ok = root.find("ok");

        if (ok == root.end())
        {
            Log(L"GetChannels failed: missing ok field.");
            return FALSE;
        }

        if (!ok->is_boolean())
        {
            Log(L"GetChannels failed: ok field is not boolean.");
            return FALSE;
        }

        if (!ok->get<bool>())
        {
            Log(L"GetChannels failed: server returned ok=false.");
            return FALSE;
        }

        uint64_t count = 0;

        auto countField = root.find("count");

        if (countField == root.end())
        {
            Log(L"GetChannels failed: count field is missing.");
            return FALSE;
        }

        if (!countField->is_number_integer())
        {
            Log(L"GetChannels failed: count field is not an integer.");
            return FALSE;
        }

        if (!countField->is_number_unsigned() &&
            countField->get<int64_t>() < 0)
        {
            Log(L"GetChannels failed: count field is negative.");
            return FALSE;
        }

        if (!GetUnsignedValue(root, "count", count))
        {
            Log(L"GetChannels failed: count conversion to uint64_t failed.");
            return FALSE;
        }

        auto channelArray = root.find("channels");

        if (channelArray == root.end())
        {
            Log(L"GetChannels failed: channels field is missing.");
            return FALSE;
        }

        if (!channelArray->is_array())
        {
            Log(L"GetChannels failed: channels field is not an array.");
            return FALSE;
        }

        if (count != channelArray->size())
        {
            Log(L"GetChannels failed: count does not match channels array size.");
            return FALSE;
        }

        if (count > MAX_RESPONSE_SIZE / 32)
        {
            Log(L"GetChannels failed: count exceeds maximum allowed value.");
            return FALSE;
        }

        std::vector<ChannelInfo> parsedChannels;
        parsedChannels.reserve(static_cast<size_t>(count));

        for (const auto& item : *channelArray)
        {
            if (!item.is_object())
            {
                Log(L"GetChannels failed: channel item is not an object.");
                return FALSE;
            }

            uint64_t index = 0;

            auto indexField = item.find("index");

            if (indexField == item.end())
            {
                Log(L"GetChannels failed: channel index field is missing.");
                return FALSE;
            }

            if (!indexField->is_number_integer())
            {
                Log(L"GetChannels failed: channel index is not an integer.");
                return FALSE;
            }

            if (!indexField->is_number_unsigned() &&
                indexField->get<int64_t>() < 0)
            {
                Log(L"GetChannels failed: channel index is negative.");
                return FALSE;
            }

            if (!GetUnsignedValue(item, "index", index))
            {
                Log(L"GetChannels failed: channel index conversion to uint64_t failed.");
                return FALSE;
            }

            if (index > (std::numeric_limits<DWORD>::max)())
            {
                Log(L"GetChannels failed: channel index exceeds DWORD maximum.");
                return FALSE;
            }

            std::string broadcastType;
            std::string name;
            std::string channelNumber;
            std::string nid;
            std::string tsid;
            std::string sid;

            auto broadcastTypeField = item.find("broadcast_type");
            if (broadcastTypeField == item.end())
            {
                Log(L"GetChannels failed: channel broadcast_type field is missing.");
                return FALSE;
            }
            if (!broadcastTypeField->is_string())
            {
                Log(L"GetChannels failed: channel broadcast_type is not a string.");
                return FALSE;
            }

            auto nameField = item.find("name");
            if (nameField == item.end())
            {
                Log(L"GetChannels failed: channel name field is missing.");
                return FALSE;
            }
            if (!nameField->is_string())
            {
                Log(L"GetChannels failed: channel name is not a string.");
                return FALSE;
            }

            auto channelNumberField = item.find("channel_number");
            if (channelNumberField == item.end())
            {
                Log(L"GetChannels failed: channel channel_number field is missing.");
                return FALSE;
            }
            if (!channelNumberField->is_string())
            {
                Log(L"GetChannels failed: channel channel_number is not a string.");
                return FALSE;
            }

            auto nidField = item.find("nid");
            if (nidField == item.end())
            {
                Log(L"GetChannels failed: channel nid field is missing.");
                return FALSE;
            }
            if (!nidField->is_string())
            {
                Log(L"GetChannels failed: channel nid is not a string.");
                return FALSE;
            }

            auto tsidField = item.find("tsid");
            if (tsidField == item.end())
            {
                Log(L"GetChannels failed: channel tsid field is missing.");
                return FALSE;
            }
            if (!tsidField->is_string())
            {
                Log(L"GetChannels failed: channel tsid is not a string.");
                return FALSE;
            }

            auto sidField = item.find("sid");
            if (sidField == item.end())
            {
                Log(L"GetChannels failed: channel sid field is missing.");
                return FALSE;
            }
            if (!sidField->is_string())
            {
                Log(L"GetChannels failed: channel sid is not a string.");
                return FALSE;
            }

            if (!GetRequiredString(item, "broadcast_type", broadcastType) ||
                !GetRequiredString(item, "name", name) ||
                !GetRequiredString(item, "channel_number", channelNumber) ||
                !GetRequiredString(item, "nid", nid) ||
                !GetRequiredString(item, "tsid", tsid) ||
                !GetRequiredString(item, "sid", sid))
            {
                Log(L"GetChannels failed: channel string extraction failed.");
                return FALSE;
            }

            if (broadcastType != "GR" &&
                broadcastType != "BS" &&
                broadcastType != "CS")
            {
                std::wstring logMessage =
                    L"GetChannels failed: unsupported broadcast_type.";

                std::wstring broadcastTypeWide;
                if (Utf8ToWide(broadcastType, broadcastTypeWide))
                {
                    logMessage += L" value=";
                    logMessage += broadcastTypeWide;
                }

                Log(logMessage.c_str());
                return FALSE;
            }

            ChannelInfo channel{};

            channel.index = static_cast<DWORD>(index);

            if (!Utf8ToWide(broadcastType, channel.broadcastType))
            {
                Log(L"GetChannels failed: channel broadcast_type UTF-8 conversion failed.");
                return FALSE;
            }

            if (!Utf8ToWide(name, channel.name))
            {
                Log(L"GetChannels failed: channel name UTF-8 conversion failed.");
                return FALSE;
            }

            if (!Utf8ToWide(channelNumber, channel.channelNumber))
            {
                Log(L"GetChannels failed: channel channel_number UTF-8 conversion failed.");
                return FALSE;
            }

            if (!Utf8ToWide(nid, channel.nid))
            {
                Log(L"GetChannels failed: channel nid UTF-8 conversion failed.");
                return FALSE;
            }

            if (!Utf8ToWide(tsid, channel.tsid))
            {
                Log(L"GetChannels failed: channel tsid UTF-8 conversion failed.");
                return FALSE;
            }

            if (!Utf8ToWide(sid, channel.sid))
            {
                Log(L"GetChannels failed: channel sid UTF-8 conversion failed.");
                return FALSE;
            }

            parsedChannels.push_back(std::move(channel));
        }

        channels = std::move(parsedChannels);
        return TRUE;
    }
    catch (const json::parse_error& error)
    {
        std::wstring logMessage =
            L"GetChannels JSON parse failed: id=" +
            std::to_wstring(error.id) +
            L", byte=" +
            std::to_wstring(error.byte);
        Log(logMessage.c_str());

        return FALSE;
    }
    catch (const json::exception& error)
    {
        std::wstring logMessage =
            L"GetChannels JSON exception: id=" +
            std::to_wstring(error.id);
        Log(logMessage.c_str());

        return FALSE;
    }
    catch (...)
    {
        Log(L"GetChannels failed: unexpected exception.");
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
        {
            Log(L"GetCurrentProgram failed: JSON root is not an object.");
            return FALSE;
        }

        auto ok = root.find("ok");

        if (ok == root.end())
        {
            Log(L"GetCurrentProgram failed: missing ok field.");
            return FALSE;
        }

        if (!ok->is_boolean())
        {
            Log(L"GetCurrentProgram failed: ok field is not boolean.");
            return FALSE;
        }

        if (!ok->get<bool>())
        {
            Log(L"GetCurrentProgram failed: server returned ok=false.");
            return FALSE;
        }

        auto available = root.find("available");

        if (available == root.end())
        {
            Log(L"GetCurrentProgram failed: missing available field.");
            return FALSE;
        }

        if (!available->is_boolean())
        {
            Log(L"GetCurrentProgram failed: available field is not boolean.");
            return FALSE;
        }

        if (!available->get<bool>())
            return TRUE;

        auto programObject = root.find("program");

        if (programObject == root.end())
        {
            Log(L"GetCurrentProgram failed: missing program field.");
            return FALSE;
        }

        if (!programObject->is_object())
        {
            Log(L"GetCurrentProgram failed: program field is not an object.");
            return FALSE;
        }

        auto getOptionalString =
            [this](
                const json& object,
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
            {
                std::wstring logMessage =
                    L"GetCurrentProgram failed: ";
                logMessage.append(key, key + std::strlen(key));
                logMessage += L" field is not a string.";
                Log(logMessage.c_str());
                return FALSE;
            }

            std::string value = it->get<std::string>();

            if (!Utf8ToWide(value, destination))
            {
                std::wstring logMessage =
                    L"GetCurrentProgram failed: ";
                logMessage.append(key, key + std::strlen(key));
                logMessage += L" UTF-8 conversion failed.";
                Log(logMessage.c_str());
                return FALSE;
            }

            return TRUE;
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
    catch (const json::exception& error)
    {
        std::wstring logMessage =
            L"GetCurrentProgram failed: JSON exception: id=" +
            std::to_wstring(error.id);
        Log(logMessage.c_str());
        return FALSE;
    }
    catch (...)
    {
        Log(L"GetCurrentProgram failed: unexpected exception.");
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
