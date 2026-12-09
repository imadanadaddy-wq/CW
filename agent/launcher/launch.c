// HERV DASH agent: double-click starts dash_agent.pyw (next to this exe) with the installed Python, without a console window.
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

static int run(const wchar_t *exe, const wchar_t *script, const wchar_t *dir) {
    wchar_t found[MAX_PATH], cmd[2 * MAX_PATH + 16];
    if (!SearchPathW(NULL, exe, NULL, MAX_PATH, found, NULL)) return 0;
    if (wcsstr(found, L"WindowsApps")) return 0;          // Microsoft Store placeholder, not a real Python
    swprintf(cmd, sizeof(cmd) / sizeof(cmd[0]), L"\"%ls\" \"%ls\"", found, script);
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, dir, &si, &pi)) return 0;
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
    return 1;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR args, int show) {
    wchar_t dir[MAX_PATH], script[MAX_PATH];
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    swprintf(script, MAX_PATH, L"%ls\\dash_agent.pyw", dir);
    if (GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"같은 폴더에 dash_agent.pyw가 없어요.\nagent 폴더째로 풀어서 그 안의 HERV DASH.exe를 실행해 주세요.",
                    L"HERV DASH", MB_ICONWARNING);
        return 1;
    }
    if (run(L"pyw.exe", script, dir) || run(L"pythonw.exe", script, dir)) return 0;
    if ((INT_PTR)ShellExecuteW(NULL, L"open", script, NULL, dir, SW_SHOWNORMAL) > 32) return 0;
    MessageBoxW(NULL, L"Python 3를 찾지 못했어요.\npython.org에서 Python 3를 설치한 뒤 다시 실행해 주세요.", L"HERV DASH", MB_ICONWARNING);
    return 1;
}
