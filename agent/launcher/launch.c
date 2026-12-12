// HERV DASH agent: double-click starts dash_agent.pyw (next to this exe) without a console window.
// A PC without Python (형 2026-12-13: most LEAGUE PCs): it runs setup.cmd next to it, which installs Python for this user and the
// browser tool and then starts the agent itself.
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

static int start(const wchar_t *python, const wchar_t *script, const wchar_t *dir) {
    wchar_t cmd[3 * MAX_PATH + 16];
    swprintf(cmd, sizeof(cmd) / sizeof(cmd[0]), L"\"%ls\" \"%ls\"", python, script);
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, dir, &si, &pi)) return 0;
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
    return 1;
}

static int run(const wchar_t *exe, const wchar_t *script, const wchar_t *dir) {
    wchar_t found[MAX_PATH];
    if (!SearchPathW(NULL, exe, NULL, MAX_PATH, found, NULL)) return 0;
    if (wcsstr(found, L"WindowsApps")) return 0;          // Microsoft Store placeholder, not a real Python
    return start(found, script, dir);
}

// Python installed for this user but not on this process's PATH (e.g. installed a moment ago): %LOCALAPPDATA%\Programs\Python\Python3xx
static int run_local(const wchar_t *script, const wchar_t *dir) {
    static const wchar_t *vers[] = { L"312", L"313", L"314", L"311", L"310" };
    wchar_t base[MAX_PATH], path[2 * MAX_PATH];
    if (!GetEnvironmentVariableW(L"LOCALAPPDATA", base, MAX_PATH)) return 0;
    for (int i = 0; i < 5; i++) {
        swprintf(path, sizeof(path) / sizeof(path[0]), L"%ls\\Programs\\Python\\Python%ls\\pythonw.exe", base, vers[i]);
        if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES && start(path, script, dir)) return 1;
    }
    return 0;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR args, int show) {
    wchar_t dir[MAX_PATH], script[MAX_PATH], setup[MAX_PATH];
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    swprintf(script, MAX_PATH, L"%ls\\dash_agent.pyw", dir);
    if (GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"같은 폴더에 dash_agent.pyw가 없어요.\nagent 폴더째로 풀어서 그 안의 HERV DASH.exe를 실행해 주세요.",
                    L"HERV DASH", MB_ICONWARNING);
        return 1;
    }
    if (run(L"pyw.exe", script, dir) || run(L"pythonw.exe", script, dir) || run_local(script, dir)) return 0;
    swprintf(setup, MAX_PATH, L"%ls\\setup.cmd", dir);
    if (GetFileAttributesW(setup) != INVALID_FILE_ATTRIBUTES) {
        // no Python on this PC: setup.cmd installs it (visible window with its progress) and starts the agent when it is done
        if ((INT_PTR)ShellExecuteW(NULL, L"open", setup, NULL, dir, SW_SHOWNORMAL) > 32) return 0;
    }
    MessageBoxW(NULL, L"Python 3를 찾지 못했어요.\n같은 폴더의 setup.cmd를 실행해 주세요.", L"HERV DASH", MB_ICONWARNING);
    return 1;
}
