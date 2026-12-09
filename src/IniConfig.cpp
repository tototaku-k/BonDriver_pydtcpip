#include "IniConfig.h"

#include <windows.h>

#include <fstream>
#include <iterator>
#include <vector>
#include <string>
#include <limits>

std::wstring IniConfig::Normalize(const std::wstring& value)
{
    std::wstring result = Trim(value);

    for (wchar_t& ch : result)
    {
        if (ch >= L'A' && ch <= L'Z')
            ch = static_cast<wchar_t>(ch - L'A' + L'a');
    }

    return result;
}

std::wstring IniConfig::Trim(const std::wstring& value)
{
    const size_t first = value.find_first_not_of(L" \t\r\n");

    if (first == std::wstring::npos)
        return L"";

    const size_t last = value.find_last_not_of(L" \t\r\n");

    return value.substr(first, last - first + 1);
}

bool IniConfig::Load(const std::wstring& path)
{
    m_sections.clear();

    std::ifstream file(path, std::ios::binary);

    if (!file)
        return false;

    std::vector<unsigned char> bytes(
        (std::istreambuf_iterator<char>(file)),
        std::istreambuf_iterator<char>());

    if (bytes.empty())
        return false;

    size_t offset = 0;

    if (bytes.size() >= 3 &&
        bytes[0] == 0xEF &&
        bytes[1] == 0xBB &&
        bytes[2] == 0xBF)
    {
        offset = 3;
    }

    const int byteCount =
        static_cast<int>(bytes.size() - offset);

    if (byteCount <= 0)
        return false;

    const int charCount = MultiByteToWideChar(
        CP_UTF8,
        MB_ERR_INVALID_CHARS,
        reinterpret_cast<const char*>(bytes.data() + offset),
        byteCount,
        nullptr,
        0);

    if (charCount <= 0)
        return false;

    std::wstring content(
        static_cast<size_t>(charCount),
        L'\0');

    if (MultiByteToWideChar(
        CP_UTF8,
        MB_ERR_INVALID_CHARS,
        reinterpret_cast<const char*>(bytes.data() + offset),
        byteCount,
        &content[0],
        charCount) != charCount)
    {
        return false;
    }

    std::wstring currentSection;
    size_t position = 0;

    while (position <= content.size())
    {
        const size_t end = content.find(L'\n', position);

        std::wstring line = content.substr(
            position,
            end == std::wstring::npos
                ? std::wstring::npos
                : end - position);

        line = Trim(line);

        if (!line.empty() &&
            line[0] != L';' &&
            line[0] != L'#')
        {
            if (line.front() == L'[')
            {
                if (line.back() != L']')
                {
                    m_sections.clear();
                    return false;
                }

                currentSection = Normalize(
                    line.substr(1, line.size() - 2));

                if (currentSection.empty() ||
                    m_sections.find(currentSection) != m_sections.end())
                {
                    m_sections.clear();
                    return false;
                }

                m_sections.emplace(currentSection, Section{});
            }
            else
            {
                const size_t separator = line.find(L'=');

                if (separator == std::wstring::npos ||
                    currentSection.empty())
                {
                    m_sections.clear();
                    return false;
                }

                const std::wstring key =
                    Normalize(line.substr(0, separator));

                const std::wstring value =
                    Trim(line.substr(separator + 1));

                if (key.empty())
                {
                    m_sections.clear();
                    return false;
                }

                Section& section = m_sections[currentSection];

                if (section.find(key) != section.end())
                {
                    m_sections.clear();
                    return false;
                }

                section.emplace(key, value);
            }
        }

        if (end == std::wstring::npos)
            break;

        position = end + 1;
    }

    return !m_sections.empty();
}

bool IniConfig::GetString(
    const std::wstring& section,
    const std::wstring& key,
    std::wstring& value) const
{
    const auto sectionIt = m_sections.find(Normalize(section));

    if (sectionIt == m_sections.end())
        return false;

    const auto keyIt = sectionIt->second.find(Normalize(key));

    if (keyIt == sectionIt->second.end())
        return false;

    value = keyIt->second;
    return true;
}

bool IniConfig::GetPort(
    const std::wstring& section,
    const std::wstring& key,
    unsigned short& value) const
{
    std::wstring text;

    if (!GetString(section, key, text) || text.empty())
        return false;

    unsigned int number = 0;

    for (wchar_t ch : text)
    {
        if (ch < L'0' || ch > L'9')
            return false;

        const unsigned int digit =
            static_cast<unsigned int>(ch - L'0');

        if (number > (65535 - digit) / 10)
            return false;

        number = number * 10 + digit;
    }

    if (number == 0)
        return false;

    value = static_cast<unsigned short>(number);
    return true;
}
bool IniConfig::GetBool(
    const std::wstring& section,
    const std::wstring& key,
    bool& value) const
{
    std::wstring text;

    if (!GetString(section, key, text))
        return false;

    text = Normalize(text);

    if (text == L"true")
    {
        value = true;
        return true;
    }

    if (text == L"false")
    {
        value = false;
        return true;
    }

    return false;
}
