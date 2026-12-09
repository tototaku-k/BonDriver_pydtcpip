#pragma once

#include <string>
#include <unordered_map>

class IniConfig
{
public:
    bool Load(const std::wstring& path);

    bool GetString(
        const std::wstring& section,
        const std::wstring& key,
        std::wstring& value) const;

    bool GetPort(
        const std::wstring& section,
        const std::wstring& key,
        unsigned short& value) const;

    bool GetBool(
        const std::wstring& section,
        const std::wstring& key,
        bool& value) const;

private:
    using Section = std::unordered_map<std::wstring, std::wstring>;

    std::unordered_map<std::wstring, Section> m_sections;

    static std::wstring Normalize(const std::wstring& value);
    static std::wstring Trim(const std::wstring& value);
};