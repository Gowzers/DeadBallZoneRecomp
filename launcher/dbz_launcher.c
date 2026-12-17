/* DeadBallZone.exe: build Dead Ball Zone Recompiled from the player's own disc, then play.
 *
 * One program at the top of the release folder:
 *   DeadBallZone.exe                      built: start the game; not built: setup window
 *   DeadBallZone.exe --setup              setup window (pick another disc, build again);
 *                                         holding Shift at start does the same
 *   DeadBallZone.exe --prepare --disc=<.cue|.chd> [--data=<dir>]
 *                                         headless build (RecompLauncher's prepare step):
 *                                         no window, never waits for input, prints UTF-8
 *                                         "progress <0..1> <text>" lines, "wrong-input game
 *                                         <reason>" for a wrong file, the reason last on
 *                                         failure; exit 0 = built
 *   DeadBallZone.exe [--disc=<.cue>] [game arguments]
 *                                         built: start the game (with this disc; a .chd
 *                                         is not passed, its decoded copy is used)
 *   DeadBallZone.exe --copy-saves-from=<dir|auto>
 *                                         memory cards and settings from an older version
 *                                         (the window offers the same when this folder has
 *                                         no cards; never under RecompLauncher)
 * A --disc=<.bin> with its .cue beside it (same name) means that .cue: RecompLauncher
 * passes the .bin when the input's label doesn't name the .cue, and hashes it for `dumps`.
 * Options: --data=<dir> (or RECOMPLAUNCHER_DATA): one folder for everything this program
 * and the game write: toolchain and compile cache in <dir>\cache, logs in <dir>\logs, the
 * build (with the game's settings.toml, keybinds.ini, mods\state.toml) in <dir>\build,
 * memory cards in <dir>\saves (passed as --memcard-dir). Without it: build-release\ and
 * saves\ in this folder, toolchain in %LOCALAPPDATA%. --jobs=N; --toolchain-zip=<zip>
 * (use this copy of the pinned pack); --force (build even if built).
 *
 * The build itself is tools/build_local.py run by the pinned cmake-clang-v1 pack's
 * Python (verify-disc, prepare, generate, CMake + Ninja with Clang). This program
 * installs that pack (download with Windows' curl.exe, SHA-256 check, unpack with
 * Windows' tar.exe), keeps the build stamp's fast path, shows the window and starts
 * the game. Written for this project (not derived from the framework's setup host).
 * Windows 10 1803 or newer (curl.exe, tar.exe). C99 + Win32 only.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <commctrl.h>
#include <commdlg.h>
#include <shellapi.h>
#include <shlobj.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

/* ---- pinned toolchain: RetroPortingToolKit/RetroPorting-Toolchains v1.0.14 ---- */
#define PACK_VERSION   L"1.0.14"
#define PACK_URL       L"https://github.com/RetroPortingToolKit/RetroPorting-Toolchains/releases/download/v1.0.14/cmake-clang-v1-windows-x64.zip"
#define PACK_SIZE      209497009ULL
#define PACK_SHA256    "28da9742385e7ff875b3d9311e8ed89dbdc84f27b6ecba2bc0d0acc11f6d2b4d"
#define PACK_DIRNAME   L"clang-" PACK_VERSION
#define PACK_MARKER    L".dbz-pack-ok"

/* Bump when what this program makes a build do changes (forces a rebuild). */
#define LAUNCHER_RECIPE L"1"

#define BUILD_DIR   L"build-release"
#define GAME_EXE    L"Dead_Ball_Zone.exe"
#define STAMP_NAME  L"dbz-build-stamp.txt"
#define APP_TITLE   L"Dead Ball Zone Recompiled"

#define TC_SHARE 0.15   /* share of the bar for the toolchain download, when there is one */

enum { WM_APP_PROGRESS = WM_APP + 1, WM_APP_LINE, WM_APP_DONE, WM_APP_OFFER_SAVES };
enum { IDC_DISC = 100, IDC_BROWSE, IDC_STATUS, IDC_BAR, IDC_LOG, IDC_BUILD, IDC_PLAY, IDC_IMPORT };

/* ---- state ---- */
static wchar_t g_root[MAX_PATH];        /* folder of this program = the source tree */
static wchar_t g_data[MAX_PATH];        /* --data / RECOMPLAUNCHER_DATA, or empty */
static wchar_t g_disc[MAX_PATH];        /* the picked .cue or .chd */
static wchar_t g_tc_zip[MAX_PATH];      /* --toolchain-zip */
static int g_jobs, g_force, g_headless;
static wchar_t g_missing[MAX_PATH];     /* built, but the disc it was built from is gone */
static HANDLE g_out = INVALID_HANDLE_VALUE;
static int g_out_console;
static HWND g_wnd, g_status, g_bar, g_log, g_edit, g_btn_build, g_btn_play, g_btn_browse, g_btn_import;
static HANDLE g_job;                    /* the build's processes; closing it ends them */
static volatile LONG g_building, g_cancel;
static wchar_t g_wrong[1024];           /* last wrong-input reason */
static wchar_t g_last_line[1024];       /* last non-progress line (failure reason) */
static double g_base;                   /* where the Python build's 0 lands on the bar */

/* ---- small helpers ---- */
static wchar_t *wdup_utf8(const char *s, int n) {
    int len = MultiByteToWideChar(CP_UTF8, 0, s, n, NULL, 0);
    wchar_t *w = (wchar_t *)calloc((size_t)len + 1, sizeof(wchar_t));
    if (w) MultiByteToWideChar(CP_UTF8, 0, s, n, w, len);
    return w;
}

static char *utf8_dup(const wchar_t *w) {
    int len = WideCharToMultiByte(CP_UTF8, 0, w, -1, NULL, 0, NULL, NULL);
    char *s = (char *)malloc((size_t)len + 1);
    if (s) WideCharToMultiByte(CP_UTF8, 0, w, -1, s, len, NULL, NULL);
    return s;
}

static void path_join(wchar_t *out, size_t cap, const wchar_t *a, const wchar_t *b) {
    size_t n = wcslen(a);
    swprintf(out, cap, (n && (a[n - 1] == L'\\' || a[n - 1] == L'/')) ? L"%ls%ls" : L"%ls\\%ls", a, b);
}

static int file_exists(const wchar_t *p) {
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static int dir_exists(const wchar_t *p) {
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY);
}

static void make_dirs(const wchar_t *p) { SHCreateDirectoryExW(NULL, p, NULL); }

static void remove_tree(const wchar_t *p) {
    wchar_t buf[MAX_PATH + 2] = {0};             /* double-NUL terminated */
    if (!dir_exists(p)) return;
    wcsncpy(buf, p, MAX_PATH);
    SHFILEOPSTRUCTW op = {0};
    op.wFunc = FO_DELETE;
    op.pFrom = buf;
    op.fFlags = FOF_NO_UI;
    SHFileOperationW(&op);
}

static int file_stat(const wchar_t *p, unsigned long long *size, unsigned long long *mtime_ns) {
    WIN32_FILE_ATTRIBUTE_DATA d;
    if (!GetFileAttributesExW(p, GetFileExInfoStandard, &d)) return 0;
    *size = ((unsigned long long)d.nFileSizeHigh << 32) | d.nFileSizeLow;
    unsigned long long ft = ((unsigned long long)d.ftLastWriteTime.dwHighDateTime << 32) |
                            d.ftLastWriteTime.dwLowDateTime;
    *mtime_ns = (ft - 116444736000000000ULL) * 100ULL;     /* as Python's st_mtime_ns */
    return 1;
}

static void full_path(const wchar_t *in, wchar_t *out) {
    if (!GetFullPathNameW(in, MAX_PATH, out, NULL)) wcsncpy(out, in, MAX_PATH - 1);
}

/* A .bin with its .cue beside it (same name, as in a Redump dump) stands for that .cue:
 * the build, its stamp and the game all take the .cue. As tools/build_local.py does. */
static void bin_to_cue(wchar_t *disc) {
    size_t n = wcslen(disc);
    if (n < 5 || _wcsicmp(disc + n - 4, L".bin")) return;
    wchar_t cue[MAX_PATH];
    wcscpy(cue, disc);
    wcscpy(cue + n - 4, L".cue");
    if (file_exists(cue)) wcscpy(disc, cue);
}

/* Read a small UTF-8 text file into a wide string (caller frees). */
static wchar_t *read_text(const wchar_t *path) {
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL,
                           OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return NULL;
    DWORD size = GetFileSize(h, NULL), got = 0;
    if (size == INVALID_FILE_SIZE || size > (1u << 20)) { CloseHandle(h); return NULL; }
    char *buf = (char *)malloc(size + 1);
    if (!buf || !ReadFile(h, buf, size, &got, NULL)) { CloseHandle(h); free(buf); return NULL; }
    CloseHandle(h);
    buf[got] = 0;
    wchar_t *w = wdup_utf8(buf, (int)got);
    free(buf);
    return w;
}

/* Value of "key=" in key=value lines (out empty if missing). */
static void kv_get(const wchar_t *text, const wchar_t *key, wchar_t *out, size_t cap) {
    size_t kl = wcslen(key);
    out[0] = 0;
    for (const wchar_t *p = text; p && *p;) {
        const wchar_t *e = wcschr(p, L'\n');
        size_t n = e ? (size_t)(e - p) : wcslen(p);
        if (n > kl && !wcsncmp(p, key, kl) && p[kl] == L'=') {
            size_t v = n - kl - 1;
            if (v && p[kl + v] == L'\r') v--;
            if (v >= cap) v = cap - 1;
            wcsncpy(out, p + kl + 1, v);
            out[v] = 0;
            return;
        }
        p = e ? e + 1 : NULL;
    }
}

static void trim(wchar_t *s) {
    size_t n = wcslen(s);
    while (n && (s[n - 1] == L'\r' || s[n - 1] == L'\n' || s[n - 1] == L' ' || s[n - 1] == L'\t'))
        s[--n] = 0;
    size_t i = 0;
    while (s[i] == L' ' || s[i] == L'\t' || s[i] == 0xFEFF) i++;
    if (i) memmove(s, s + i, (wcslen(s + i) + 1) * sizeof(wchar_t));
}

/* Append one argument to a command line, quoted the way CommandLineToArgvW reads it. */
static void arg_append(wchar_t *cmd, size_t cap, const wchar_t *arg) {
    size_t n = wcslen(cmd);
    if (n && n + 1 < cap) cmd[n++] = L' ';
    if (*arg && !wcspbrk(arg, L" \t\n\v\"")) {
        swprintf(cmd + n, cap - n, L"%ls", arg);
        return;
    }
    if (n + 1 < cap) cmd[n++] = L'"';
    for (const wchar_t *p = arg;; p++) {
        unsigned bs = 0;
        while (*p == L'\\') { p++; bs++; }
        unsigned reps = !*p ? bs * 2 : (*p == L'"' ? bs * 2 + 1 : bs);
        for (unsigned i = 0; i < reps && n + 1 < cap; i++) cmd[n++] = L'\\';
        if (!*p) break;
        if (n + 1 < cap) cmd[n++] = *p;
    }
    if (n + 1 < cap) cmd[n++] = L'"';
    cmd[n < cap ? n : cap - 1] = 0;
}

/* ---- output: stdout lines (headless) or the window ---- */
static void out_raw(const wchar_t *line) {
    if (g_out == INVALID_HANDLE_VALUE || !g_out) return;
    DWORD w;
    if (g_out_console) {
        WriteConsoleW(g_out, line, (DWORD)wcslen(line), &w, NULL);
        WriteConsoleW(g_out, L"\r\n", 2, &w, NULL);
    } else {
        char *s = utf8_dup(line);
        if (s) {
            WriteFile(g_out, s, (DWORD)strlen(s), &w, NULL);
            WriteFile(g_out, "\n", 1, &w, NULL);
            free(s);
        }
    }
}

static void post_text(UINT msg, WPARAM wp, const wchar_t *text) {
    wchar_t *copy = _wcsdup(text ? text : L"");
    if (!copy || !PostMessageW(g_wnd, msg, wp, (LPARAM)copy)) free(copy);
}

static void report_progress(double f, const wchar_t *text) {
    if (f < 0) f = 0;
    if (f > 1) f = 1;
    if (g_headless) {
        wchar_t line[1200];
        if (f >= 1) swprintf(line, 1200, L"progress 1 %ls", text);
        else swprintf(line, 1200, L"progress %.3f %ls", f, text);
        out_raw(line);
    } else {
        post_text(WM_APP_PROGRESS, (WPARAM)(f * 1000.0 + 0.5), text);
    }
}

/* A line of log output (headless: stdout; window: the detail box). */
static void report_line(const wchar_t *text) {
    wcsncpy(g_last_line, text, 1023);
    if (g_headless) out_raw(text);
    else post_text(WM_APP_LINE, 0, text);
}

static void report_linef(const wchar_t *fmt, ...) {
    wchar_t buf[2048];
    va_list ap;
    va_start(ap, fmt);
    vswprintf(buf, 2048, fmt, ap);
    va_end(ap);
    report_line(buf);
}

/* ---- processes ---- */
static HANDLE nul_handle(DWORD access) {
    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    return CreateFileW(L"NUL", access, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_EXISTING, 0, NULL);
}

static HANDLE new_kill_job(void) {
    HANDLE job = CreateJobObjectW(NULL, NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION li = {0};
    li.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (job) SetInformationJobObject(job, JobObjectExtendedLimitInformation, &li, sizeof li);
    return job;
}

/* Start cmd with no window and stdin = NUL. stdout+stderr go to *read_end (a pipe) if
 * given, else to NUL. The process joins job (if any). Returns the process handle. */
static HANDLE spawn(wchar_t *cmd, const wchar_t *cwd, HANDLE *read_end, HANDLE job,
                    const wchar_t *env_block) {
    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    HANDLE rd = NULL, wr = NULL, in = nul_handle(GENERIC_READ);
    if (read_end) {
        if (!CreatePipe(&rd, &wr, &sa, 0)) return NULL;
        SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
    } else {
        wr = nul_handle(GENERIC_WRITE);
    }
    STARTUPINFOW si = {sizeof si};
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = in;
    si.hStdOutput = wr;
    si.hStdError = wr;
    PROCESS_INFORMATION pi;
    BOOL ok = CreateProcessW(NULL, cmd, NULL, NULL, TRUE,
                             CREATE_NO_WINDOW | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT,
                             (LPVOID)env_block, cwd, &si, &pi);
    CloseHandle(wr);
    CloseHandle(in);
    if (!ok) {
        if (rd) CloseHandle(rd);
        return NULL;
    }
    if (job) AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    if (read_end) *read_end = rd;
    return pi.hProcess;
}

static void system_tool(wchar_t *out, const wchar_t *name) {
    wchar_t sys[MAX_PATH];
    GetSystemDirectoryW(sys, MAX_PATH);
    path_join(out, MAX_PATH, sys, name);
}

/* ---- the build version and the stamp ---- */
static void build_id(wchar_t *out, size_t cap) {
    wchar_t p[MAX_PATH], version[64] = L"unknown", pin[160] = L"unknown";
    path_join(p, MAX_PATH, g_root, L"VERSION");
    wchar_t *v = read_text(p);
    if (v) { wcsncpy(version, v, 63); trim(version); free(v); }
    path_join(p, MAX_PATH, g_root, L"framework_pins.txt");
    wchar_t *pins = read_text(p);
    if (pins) { kv_get(pins, L"psxrecomp", pin, 160); trim(pin); free(pins); }
    swprintf(out, cap, L"dbz %ls | psxrecomp %ls | toolchain %ls | launcher %ls",
             version, pin, PACK_VERSION, LAUNCHER_RECIPE);
}

/* The build folder: <data>\build with a data folder, else build-release\ here. */
static void build_dir(wchar_t *out) {
    if (g_data[0]) path_join(out, MAX_PATH, g_data, L"build");
    else path_join(out, MAX_PATH, g_root, BUILD_DIR);
}

static void game_exe(wchar_t *out) {
    wchar_t b[MAX_PATH];
    build_dir(b);
    path_join(out, MAX_PATH, b, GAME_EXE);
}

static void stamp_path(wchar_t *out) {
    wchar_t b[MAX_PATH];
    build_dir(b);
    path_join(out, MAX_PATH, b, STAMP_NAME);
}

static int stamp_file_matches(const wchar_t *stamp, const wchar_t *pkey, const wchar_t *skey,
                              const wchar_t *mkey, const wchar_t *path) {
    wchar_t sp[MAX_PATH], a[MAX_PATH], b[MAX_PATH], v[64];
    unsigned long long size, mt;
    kv_get(stamp, pkey, sp, MAX_PATH);
    if (!sp[0]) return 0;
    full_path(sp, a);
    full_path(path, b);
    if (_wcsicmp(a, b) || !file_stat(b, &size, &mt)) return 0;
    kv_get(stamp, skey, v, 64);
    if (_wcstoui64(v, NULL, 10) != size) return 0;
    kv_get(stamp, mkey, v, 64);
    return _wcstoui64(v, NULL, 10) == mt;
}

/* Built with this build version? With disc: and from this unchanged disc (paths, sizes
 * and times of the .cue and its .bin, or of the .chd, as the stamp recorded them; no
 * hashing). */
static int is_built(const wchar_t *disc) {
    wchar_t sp[MAX_PATH], exe[MAX_PATH], id[512], have[512], bin[MAX_PATH];
    stamp_path(sp);
    game_exe(exe);
    if (!file_exists(exe)) return 0;
    wchar_t *st = read_text(sp);
    if (!st) return 0;
    build_id(id, 512);
    kv_get(st, L"build", have, 512);
    int ok = !wcscmp(id, have);
    if (ok && disc && disc[0]) {
        kv_get(st, L"bin", bin, MAX_PATH);
        ok = stamp_file_matches(st, L"disc", L"disc_size", L"disc_mtime_ns", disc) &&
             stamp_file_matches(st, L"bin", L"bin_size", L"bin_mtime_ns", bin);
    }
    free(st);
    return ok;
}

/* Built from a .cue whose .bin is gone (moved, renamed, deleted)? Then the path into out.
 * A .chd doesn't count: the build decoded it into prepared_disc\. */
static int disc_missing(wchar_t *out) {
    wchar_t sp[MAX_PATH], disc[MAX_PATH], bin[MAX_PATH];
    out[0] = 0;
    stamp_path(sp);
    wchar_t *st = read_text(sp);
    if (!st) return 0;
    kv_get(st, L"disc", disc, MAX_PATH);
    kv_get(st, L"bin", bin, MAX_PATH);
    free(st);
    size_t n = wcslen(disc);
    if (!n || (n > 4 && !_wcsicmp(disc + n - 4, L".chd"))) return 0;
    if (!bin[0] || file_exists(bin)) return 0;
    wcscpy(out, bin);
    return 1;
}

static void stamp_disc(wchar_t *out) {
    wchar_t sp[MAX_PATH];
    out[0] = 0;
    stamp_path(sp);
    wchar_t *st = read_text(sp);
    if (st) { kv_get(st, L"disc", out, MAX_PATH); free(st); }
}

/* The disc to show first: the last build's, else the one .cue or .chd in disc\, if any. */
static void initial_disc(wchar_t *out) {
    wchar_t pat[MAX_PATH], dir[MAX_PATH];
    WIN32_FIND_DATAW fd;
    stamp_disc(out);
    if (out[0] && file_exists(out)) return;
    out[0] = 0;
    path_join(dir, MAX_PATH, g_root, L"disc");
    int count = 0;
    wchar_t first[MAX_PATH];
    static const wchar_t *const kinds[] = {L"*.cue", L"*.chd"};
    for (int k = 0; k < 2; k++) {
        path_join(pat, MAX_PATH, dir, kinds[k]);
        HANDLE f = FindFirstFileW(pat, &fd);
        if (f == INVALID_HANDLE_VALUE) continue;
        do {
            if (!count) path_join(first, MAX_PATH, dir, fd.cFileName);
            count++;
        } while (FindNextFileW(f, &fd));
        FindClose(f);
    }
    if (count == 1) wcscpy(out, first);
}

/* ---- toolchain: pinned pack, SHA-256 checked, unpacked once ---- */
static void toolchain_dir(wchar_t *out) {
    wchar_t base[MAX_PATH];
    if (g_data[0]) {
        path_join(base, MAX_PATH, g_data, L"cache\\toolchain");
    } else {
        wchar_t local[MAX_PATH];
        if (!GetEnvironmentVariableW(L"LOCALAPPDATA", local, MAX_PATH))
            wcscpy(local, g_root);
        path_join(base, MAX_PATH, local, L"retcomm\\toolchains\\dbz-pinned");
    }
    path_join(out, MAX_PATH, base, PACK_DIRNAME);
}

static int toolchain_ready(const wchar_t *dir) {
    wchar_t p[MAX_PATH];
    path_join(p, MAX_PATH, dir, PACK_MARKER);
    if (!file_exists(p)) return 0;
    path_join(p, MAX_PATH, dir, L"bin\\cmake.exe");
    if (!file_exists(p)) return 0;
    path_join(p, MAX_PATH, dir, L"python\\python.exe");
    return file_exists(p);
}

/* SHA-256 of a file as lowercase hex; progress from lo to hi. */
static int sha256_file(const wchar_t *path, char hex[65], double lo, double hi) {
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE h = NULL;
    unsigned char digest[32];
    int ok = 0;
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                           FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (f == INVALID_HANDLE_VALUE) return 0;
    LARGE_INTEGER total;
    GetFileSizeEx(f, &total);
    unsigned char *buf = (unsigned char *)malloc(1 << 20);
    if (buf && BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) >= 0 &&
        BCryptCreateHash(alg, &h, NULL, 0, NULL, 0, 0) >= 0) {
        unsigned long long done = 0;
        DWORD got;
        int last = -1;
        ok = 1;
        while (ReadFile(f, buf, 1 << 20, &got, NULL) && got) {
            if (BCryptHashData(h, buf, got, 0) < 0) { ok = 0; break; }
            done += got;
            int pct = total.QuadPart ? (int)(done * 100 / (unsigned long long)total.QuadPart) : 100;
            if (pct / 10 != last / 10) {
                last = pct;
                report_progress(lo + (hi - lo) * pct / 100.0, L"Checking the build tools download");
            }
        }
        if (ok && BCryptFinishHash(h, digest, 32, 0) >= 0) {
            for (int i = 0; i < 32; i++) sprintf(hex + 2 * i, "%02x", digest[i]);
            hex[64] = 0;
        } else {
            ok = 0;
        }
    }
    if (h) BCryptDestroyHash(h);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    free(buf);
    CloseHandle(f);
    return ok;
}

/* Run a tool to the end, its output to NUL (cancelable). */
static DWORD run_quiet(wchar_t *cmd, const wchar_t *cwd) {
    HANDLE p = spawn(cmd, cwd, NULL, g_job, NULL);
    if (!p) return (DWORD)-1;
    while (WaitForSingleObject(p, 250) == WAIT_TIMEOUT)
        if (g_cancel) TerminateProcess(p, 1);
    DWORD code = 1;
    GetExitCodeProcess(p, &code);
    CloseHandle(p);
    return code;
}

static int fail_msg(wchar_t *err, size_t cap, const wchar_t *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vswprintf(err, cap, fmt, ap);
    va_end(ap);
    return 0;
}

/* Make sure the pinned pack is unpacked in dir. Progress 0..TC_SHARE. */
static int ensure_toolchain(const wchar_t *dir, int *installed, wchar_t *err, size_t cap) {
    wchar_t zip[MAX_PATH], unpack[MAX_PATH], tool[MAX_PATH], cmd[4096], p[MAX_PATH];
    char hex[65];
    *installed = 0;
    if (toolchain_ready(dir)) return 1;
    *installed = 1;
    wchar_t parent[MAX_PATH];
    wcscpy(parent, dir);
    wchar_t *slash = wcsrchr(parent, L'\\');
    if (slash) *slash = 0;
    make_dirs(parent);

    int own_zip = !g_tc_zip[0];
    if (own_zip) {
        swprintf(zip, MAX_PATH, L"%ls.zip.part", dir);
        unsigned long long size = 0, mt;
        if (!file_stat(zip, &size, &mt) || size != PACK_SIZE) {
            system_tool(tool, L"curl.exe");
            if (!file_exists(tool))
                return fail_msg(err, cap, L"Windows' curl.exe is missing (it comes with Windows 10 "
                                L"version 1803 and newer). Update Windows, or pass "
                                L"--toolchain-zip=<the downloaded cmake-clang-v1 zip>.");
            report_progress(0.0, L"Downloading the build tools (210 MB, first time only)");
            report_linef(L"Downloading %ls", PACK_URL);
            cmd[0] = 0;
            arg_append(cmd, 4096, tool);
            const wchar_t *opts[] = {L"--location", L"--fail", L"--silent", L"--show-error",
                                     L"--retry", L"3", L"--retry-delay", L"2",
                                     L"--connect-timeout", L"30", L"--continue-at", L"-",
                                     L"--output"};
            for (size_t i = 0; i < sizeof opts / sizeof *opts; i++) arg_append(cmd, 4096, opts[i]);
            arg_append(cmd, 4096, zip);
            arg_append(cmd, 4096, PACK_URL);
            HANDLE rd = NULL, proc = spawn(cmd, parent, &rd, g_job, NULL);
            if (!proc) return fail_msg(err, cap, L"Could not start curl.exe (error %lu).", GetLastError());
            int last = -1;
            ULONGLONG t_last = GetTickCount64();
            while (WaitForSingleObject(proc, 500) == WAIT_TIMEOUT) {
                if (g_cancel) TerminateProcess(proc, 1);
                if (file_stat(zip, &size, &mt)) {
                    int pct = (int)(size * 100 / PACK_SIZE);
                    if (pct != last && (pct - last >= 2 || GetTickCount64() - t_last > 30000)) {
                        wchar_t t[160];
                        swprintf(t, 160, L"Downloading the build tools (%d of 210 MB, first time only)",
                                 (int)(size / 1000000));
                        report_progress(TC_SHARE * 0.8 * pct / 100.0, t);
                        last = pct;
                        t_last = GetTickCount64();
                    }
                }
            }
            DWORD code = 1, got = 0;
            GetExitCodeProcess(proc, &code);
            CloseHandle(proc);
            char ebuf[2048] = {0};
            ReadFile(rd, ebuf, sizeof ebuf - 1, &got, NULL);
            CloseHandle(rd);
            if (g_cancel) return fail_msg(err, cap, L"Stopped.");
            if (code) {
                wchar_t *w = wdup_utf8(ebuf, -1);
                if (w) trim(w);
                fail_msg(err, cap, L"Downloading the build tools failed (curl exit %lu: %ls). "
                         L"Check the internet connection and try again.", code, w ? w : L"");
                free(w);
                return 0;
            }
        }
    } else {
        wcscpy(zip, g_tc_zip);
        report_linef(L"Using the build tools from %ls", zip);
    }

    if (!sha256_file(zip, hex, TC_SHARE * 0.8, TC_SHARE * 0.9))
        return fail_msg(err, cap, L"Could not read %ls.", zip);
    if (strcmp(hex, PACK_SHA256)) {
        if (own_zip) DeleteFileW(zip);
        wchar_t *w = wdup_utf8(hex, -1);
        fail_msg(err, cap, L"The build tools download is damaged (SHA-256 %ls, expected %hs)%ls. "
                 L"Try again.", w ? w : L"?", PACK_SHA256, own_zip ? L"; it was deleted" : L"");
        free(w);
        return 0;
    }

    report_progress(TC_SHARE * 0.9, L"Unpacking the build tools");
    swprintf(unpack, MAX_PATH, L"%ls.unpack", dir);
    remove_tree(unpack);
    make_dirs(unpack);
    system_tool(tool, L"tar.exe");
    if (!file_exists(tool))
        return fail_msg(err, cap, L"Windows' tar.exe is missing (it comes with Windows 10 "
                        L"version 1803 and newer). Update Windows.");
    cmd[0] = 0;
    arg_append(cmd, 4096, tool);
    arg_append(cmd, 4096, L"-xf");
    arg_append(cmd, 4096, zip);
    arg_append(cmd, 4096, L"-C");
    arg_append(cmd, 4096, unpack);
    DWORD code = run_quiet(cmd, parent);
    path_join(p, MAX_PATH, unpack, L"bin\\cmake.exe");
    if (code || !file_exists(p)) {
        remove_tree(unpack);
        if (g_cancel) return fail_msg(err, cap, L"Stopped.");
        return fail_msg(err, cap, L"Unpacking the build tools failed (tar exit %lu). Is the "
                        L"drive full? About 0.8 GB is needed.", code);
    }
    remove_tree(dir);                       /* an earlier, incomplete copy */
    if (!MoveFileExW(unpack, dir, 0))
        return fail_msg(err, cap, L"Could not move the build tools into %ls (error %lu).",
                        dir, GetLastError());
    path_join(p, MAX_PATH, dir, PACK_MARKER);
    HANDLE m = CreateFileW(p, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (m != INVALID_HANDLE_VALUE) {
        DWORD w;
        WriteFile(m, PACK_SHA256 "\n", 65, &w, NULL);
        CloseHandle(m);
    }
    if (own_zip) DeleteFileW(zip);
    report_progress(TC_SHARE, L"Build tools ready");
    return 1;
}

/* ---- build jobs from this PC ---- */
static int default_jobs(void) {
    DWORD cpus = GetActiveProcessorCount(ALL_PROCESSOR_GROUPS);
    MEMORYSTATUSEX ms = {sizeof ms};
    unsigned long long by_mem = cpus;
    if (GlobalMemoryStatusEx(&ms)) {
        const unsigned long long gb = 1024ULL * 1024 * 1024;
        unsigned long long avail = ms.ullAvailPhys > gb ? ms.ullAvailPhys - gb : 0;
        by_mem = avail / (768ULL * 1024 * 1024);     /* the largest compile took ~0.7 GB */
    }
    unsigned long long j = cpus < by_mem ? cpus : by_mem;
    return j < 1 ? 1 : (int)j;
}

/* ---- the build: tools/build_local.py with the pack's Python ---- */
static void handle_build_line(char *line) {
    size_t n = strlen(line);
    while (n && (line[n - 1] == '\r' || line[n - 1] == '\n')) line[--n] = 0;
    wchar_t *w = wdup_utf8(line, -1);
    if (!w) return;
    if (!wcsncmp(w, L"progress ", 9)) {
        wchar_t *end;
        double f = wcstod(w + 9, &end);
        while (*end == L' ') end++;
        report_progress(g_base + (1.0 - g_base) * f, end);
    } else if (!wcsncmp(w, L"wrong-input ", 12)) {
        const wchar_t *reason = wcschr(w + 12, L' ');
        wcsncpy(g_wrong, reason ? reason + 1 : w + 12, 1023);
        if (g_headless) out_raw(w);
        else report_line(g_wrong);
    } else {
        report_line(w);
    }
    free(w);
}

/* Returns the build's exit code (0 built, 3 wrong disc, other: failed); err for our own
 * failures (then the code is 1). */
static int run_build(wchar_t *err, size_t cap) {
    wchar_t tc[MAX_PATH], py[MAX_PATH], script[MAX_PATH], logdir[MAX_PATH], log[MAX_PATH];
    wchar_t id[512], jobs[16], cmd[8192], bdir[MAX_PATH];
    int installed;
    err[0] = 0;
    g_wrong[0] = 0;
    toolchain_dir(tc);
    g_base = 0;
    if (!ensure_toolchain(tc, &installed, err, cap)) return 1;
    if (installed) g_base = TC_SHARE;

    path_join(py, MAX_PATH, tc, L"python\\python.exe");
    path_join(script, MAX_PATH, g_root, L"tools\\build_local.py");
    if (!file_exists(script))
        return fail_msg(err, cap, L"%ls is missing: unpack the whole release again.", script), 1;
    path_join(logdir, MAX_PATH, g_data[0] ? g_data : g_root, L"logs");
    make_dirs(logdir);
    SYSTEMTIME t;
    GetLocalTime(&t);
    wchar_t name[64];
    swprintf(name, 64, L"build-%04d%02d%02d-%02d%02d%02d.log", t.wYear, t.wMonth, t.wDay,
             t.wHour, t.wMinute, t.wSecond);
    path_join(log, MAX_PATH, logdir, name);
    build_id(id, 512);
    swprintf(jobs, 16, L"%d", g_jobs > 0 ? g_jobs : default_jobs());

    build_dir(bdir);
    cmd[0] = 0;
    const wchar_t *args[] = {py, L"-I", L"-X", L"utf8", script, L"--toolchain", tc, L"--progress",
                             L"--build-id", id, L"--jobs", jobs, L"--log", log, L"--disc", g_disc,
                             L"--build-dir", bdir};
    for (size_t i = 0; i < sizeof args / sizeof *args; i++) arg_append(cmd, 8192, args[i]);
    if (g_force) arg_append(cmd, 8192, L"--force");
    report_linef(L"Build jobs: %ls. Log: %ls", jobs, log);

    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");
    HANDLE rd = NULL, proc = spawn(cmd, g_root, &rd, g_job, NULL);
    if (!proc) return fail_msg(err, cap, L"Could not start the build (error %lu).", GetLastError()), 1;
    char buf[8192], line[8192];
    size_t ll = 0;
    DWORD got;
    while (ReadFile(rd, buf, sizeof buf, &got, NULL) && got) {
        for (DWORD i = 0; i < got; i++) {
            if (buf[i] == '\n' || ll == sizeof line - 1) {
                line[ll] = 0;
                handle_build_line(line);
                ll = 0;
            } else {
                line[ll++] = buf[i];
            }
        }
    }
    if (ll) { line[ll] = 0; handle_build_line(line); }
    CloseHandle(rd);
    WaitForSingleObject(proc, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(proc, &code);
    CloseHandle(proc);
    if (g_cancel) return fail_msg(err, cap, L"Stopped."), 1;
    return (int)code;
}

/* ---- play ---- */
static int play(int argc, wchar_t **argv, int first_game_arg, int wait) {
    wchar_t exe[MAX_PATH], dir[MAX_PATH], cmd[32768];
    game_exe(exe);
    build_dir(dir);
    cmd[0] = 0;
    arg_append(cmd, 32768, exe);
    if (g_data[0]) {                    /* memory cards (and the game's options) in <data>\saves */
        wchar_t saves[MAX_PATH];
        path_join(saves, MAX_PATH, g_data, L"saves");
        arg_append(cmd, 32768, L"--memcard-dir");
        arg_append(cmd, 32768, saves);
    }
    /* --disc=<file> without --prepare (RecompLauncher's start passes the player's copy):
     * the game reads its disc while it runs, so hand it over. Not a .chd: the build
     * decoded that into prepared_disc\, which the game finds by itself. */
    size_t dl = wcslen(g_disc);
    if (dl && !(dl > 4 && !_wcsicmp(g_disc + dl - 4, L".chd"))) {
        arg_append(cmd, 32768, L"--disc");
        arg_append(cmd, 32768, g_disc);
    }
    for (int i = first_game_arg; i < argc; i++) arg_append(cmd, 32768, argv[i]);
    STARTUPINFOW si = {sizeof si};
    PROCESS_INFORMATION pi;
    HANDLE job = new_kill_job();        /* if this program is ended, the game ends too */
    if (!CreateProcessW(exe, cmd, NULL, NULL, FALSE, CREATE_SUSPENDED, NULL, dir, &si, &pi)) {
        wchar_t m[1200];
        swprintf(m, 1200, L"Could not start %ls (error %lu).", exe, GetLastError());
        MessageBoxW(NULL, m, APP_TITLE, MB_ICONERROR);
        return 1;
    }
    if (job) AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    DWORD code = 0;
    if (wait) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        GetExitCodeProcess(pi.hProcess, &code);
    }
    CloseHandle(pi.hProcess);
    if (job && !wait) {
        /* Window mode Play: let the game outlive this window. */
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION li = {0};
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &li, sizeof li);
    }
    if (job) CloseHandle(job);
    return (int)code;
}

/* ---- the window ---- */
static int g_dpi = 96;
static int S(int v) { return MulDiv(v, g_dpi, 96); }

/* ---- OneDrive ----
 * Desktop and Documents are inside OneDrive on many PCs (Known Folder Move): a game folder
 * there gets its build files (and a disc image put in disc\\) uploaded. */
static int path_under(const wchar_t *dir, const wchar_t *base) {
    wchar_t d[MAX_PATH], b[MAX_PATH];
    if (!base[0]) return 0;
    full_path(dir, d);
    full_path(base, b);
    size_t n = wcslen(b);
    while (n > 3 && (b[n - 1] == L'\\' || b[n - 1] == L'/')) b[--n] = 0;
    return !_wcsnicmp(d, b, n) && (d[n] == 0 || d[n] == L'\\' || d[n] == L'/');
}

/* The OneDrive folder that holds `dir` (into out), or 0. */
static int onedrive_folder(const wchar_t *dir, wchar_t *out) {
    static const wchar_t *const vars[] = {L"OneDrive", L"OneDriveConsumer", L"OneDriveCommercial"};
    for (size_t i = 0; i < sizeof vars / sizeof *vars; i++) {
        if (GetEnvironmentVariableW(vars[i], out, MAX_PATH) && path_under(dir, out)) return 1;
    }
    HKEY accounts;
    int found = 0;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, L"Software\\Microsoft\\OneDrive\\Accounts", 0,
                      KEY_READ, &accounts) == ERROR_SUCCESS) {
        wchar_t sub[256];
        for (DWORD i = 0; !found; i++) {
            DWORD len = 256;
            if (RegEnumKeyExW(accounts, i, sub, &len, NULL, NULL, NULL, NULL) != ERROR_SUCCESS) break;
            DWORD size = MAX_PATH * sizeof(wchar_t);
            if (RegGetValueW(accounts, sub, L"UserFolder", RRF_RT_REG_SZ, NULL, out, &size) == ERROR_SUCCESS
                && path_under(dir, out))
                found = 1;
        }
        RegCloseKey(accounts);
    }
    if (!found) out[0] = 0;
    return found;
}

#define ONEDRIVE_TEXT L"This game folder is inside OneDrive (%ls). OneDrive would upload the " \
    L"build's files (about 0.25 GB), and your disc image too if it is in this folder. Move " \
    L"the folder to a place OneDrive doesn't sync, for example C:\\Games\\DeadBallZoneRecomp, " \
    L"and start DeadBallZone.exe there."

/* ---- memory cards and settings from an older install ----
 * A new version is unzipped into a new folder. The old one-click builder (v0.1.0) copied
 * these from the previous install; we do the same, in window mode only, and never with a
 * data folder (RecompLauncher sets RECOMPLAUNCHER_DATA: its own backups carry user files
 * over; and these paths are those of a folder without one). */
static const wchar_t *const MIGRATE_ITEMS[] = {
    L"saves", L"build-release\\settings.toml", L"build-release\\keybinds.ini",
    L"build-release\\mods\\state.toml",
};

static int data_folder_mode(void) {
    return g_data[0] != 0;
}

static int same_dir(const wchar_t *a, const wchar_t *b) {
    wchar_t x[MAX_PATH], y[MAX_PATH];
    full_path(a, x);
    full_path(b, y);
    for (wchar_t *s = x; s; s = (s == x ? y : NULL)) {
        size_t n = wcslen(s);
        while (n > 3 && (s[n - 1] == L'\\' || s[n - 1] == L'/')) s[--n] = 0;
    }
    return !_wcsicmp(x, y);
}

/* Number of files in dir\saves (top level); *newest = latest write time among them. */
static int count_cards(const wchar_t *dir, unsigned long long *newest) {
    wchar_t pat[MAX_PATH];
    path_join(pat, MAX_PATH, dir, L"saves\\*");
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(pat, &fd);
    int n = 0;
    if (newest) *newest = 0;
    if (h == INVALID_HANDLE_VALUE) return 0;
    do {
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) continue;
        unsigned long long t = ((unsigned long long)fd.ftLastWriteTime.dwHighDateTime << 32) |
                               fd.ftLastWriteTime.dwLowDateTime;
        if (newest && t > *newest) *newest = t;
        n++;
    } while (FindNextFileW(h, &fd));
    FindClose(h);
    return n;
}

static void consider(const wchar_t *dir, wchar_t *best, unsigned long long *best_t) {
    unsigned long long t;
    if (!dir[0] || same_dir(dir, g_root) || !count_cards(dir, &t)) return;
    if (!best[0] || t > *best_t) {
        full_path(dir, best);
        *best_t = t;
    }
}

/* The "root" values of the old builder's builder.json (ConvertTo-Json output). */
static void consider_builder_json(const wchar_t *shared, wchar_t *best, unsigned long long *best_t) {
    wchar_t p[MAX_PATH];
    path_join(p, MAX_PATH, shared, L"builder.json");
    wchar_t *text = read_text(p);
    if (!text) return;
    for (wchar_t *k = wcsstr(text, L"\"root\""); k; k = wcsstr(k + 1, L"\"root\"")) {
        wchar_t *q = k + 6;
        while (*q == L' ' || *q == L'\t' || *q == L'\r' || *q == L'\n' || *q == L':') q++;
        if (*q++ != L'"') continue;
        wchar_t dir[MAX_PATH];
        size_t n = 0;
        for (; *q && *q != L'"' && n + 1 < MAX_PATH; q++) {
            wchar_t c = *q;
            if (c == L'\\') {
                c = *++q;
                if (c == L'u' && iswxdigit(q[1]) && iswxdigit(q[2]) && iswxdigit(q[3]) && iswxdigit(q[4])) {
                    wchar_t hex[5] = {q[1], q[2], q[3], q[4], 0};
                    c = (wchar_t)wcstoul(hex, NULL, 16);
                    q += 4;
                } else if (c == L'n') c = L'\n';
                else if (c == L't') c = L'\t';
                else if (!c) break;
            }
            dir[n++] = c;
        }
        dir[n] = 0;
        consider(dir, best, best_t);
    }
    free(text);
}

#define APP_PREFIX L"DeadBallZoneRecomp"

/* consider() each folder in dir (at most 500). With `wrappers`, only the
 * DeadBallZoneRecomp* folders, and the DeadBallZoneRecomp* folders inside each of them. */
static void scan_folders(const wchar_t *dir, int wrappers, wchar_t *best, unsigned long long *best_t) {
    wchar_t pat[MAX_PATH], p[MAX_PATH];
    path_join(pat, MAX_PATH, dir, L"*");
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(pat, &fd);
    int seen = 0;
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || fd.cFileName[0] == L'.') continue;
        if (wrappers && _wcsnicmp(fd.cFileName, APP_PREFIX, wcslen(APP_PREFIX))) continue;
        path_join(p, MAX_PATH, dir, fd.cFileName);
        consider(p, best, best_t);
        if (wrappers == 1) scan_folders(p, 2, best, best_t);
    } while (++seen < 500 && FindNextFileW(h, &fd));
    FindClose(h);
}

/* The older install with the most recently written memory card, or 0. */
static int find_older_install(wchar_t *out) {
    unsigned long long best_t = 0;
    wchar_t p[MAX_PATH];
    out[0] = 0;
    if (GetEnvironmentVariableW(L"DBZ_BUILDER_SHAREDDIR", p, MAX_PATH)) consider_builder_json(p, out, &best_t);
    if (GetEnvironmentVariableW(L"LOCALAPPDATA", p, MAX_PATH)) {
        wchar_t s[MAX_PATH];
        path_join(s, MAX_PATH, p, L"DeadBallZoneRecomp");
        consider_builder_json(s, out, &best_t);
    }
    consider_builder_json(L"C:\\DBZRecomp\\shared", out, &best_t);
    /* Folders next to this one (each version unzipped beside the last). Windows' "Extract
     * All" puts each ZIP's folder inside a folder named after the ZIP
     * (...\DeadBallZoneRecomp-v0.2.0-Windows-x64\DeadBallZoneRecomp-v0.2.0), so when this
     * folder sits in such a wrapper, also look beside the wrapper and inside the
     * DeadBallZoneRecomp* folders there. */
    wchar_t parent[MAX_PATH];
    wcscpy(parent, g_root);
    wchar_t *slash = wcsrchr(parent, L'\\');
    if (slash && slash > parent + 2) {
        *slash = 0;
        scan_folders(parent, 0, out, &best_t);
        wchar_t *pslash = wcsrchr(parent, L'\\');
        if (pslash && pslash > parent + 2 && !_wcsnicmp(pslash + 1, APP_PREFIX, wcslen(APP_PREFIX))) {
            *pslash = 0;
            scan_folders(parent, 1, out, &best_t);
        }
    }
    return out[0] != 0;
}

static int files_equal(const wchar_t *a, const wchar_t *b) {
    wchar_t *x = read_text(a), *y = read_text(b);
    int eq = x && y && !wcscmp(x, y);
    free(x);
    free(y);
    return eq;
}

typedef struct { int copied, kept; void (*say)(const wchar_t *); } Migration;

static void migrate_file(Migration *m, const wchar_t *src, const wchar_t *dst, const wchar_t *rel) {
    wchar_t line[MAX_PATH + 80];
    if (file_exists(dst)) {
        /* The build stages the default keybinds.ini when there is none: that copy is not
         * the player's, so the older install's file replaces it. Anything else stays. */
        wchar_t def[MAX_PATH];
        path_join(def, MAX_PATH, g_root, L"assets\\keybinds.default.ini");
        int is_default = !_wcsicmp(rel, L"build-release\\keybinds.ini") && files_equal(dst, def);
        if (!is_default) {
            swprintf(line, MAX_PATH + 80, L"Kept (already in this folder): %ls", rel);
            m->say(line);
            m->kept++;
            return;
        }
    }
    wchar_t dir[MAX_PATH];
    wcscpy(dir, dst);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) { *slash = 0; make_dirs(dir); }
    if (CopyFileW(src, dst, FALSE)) {
        swprintf(line, MAX_PATH + 80, L"Copied %ls", rel);
        m->copied++;
    } else {
        swprintf(line, MAX_PATH + 80, L"Could not copy %ls (error %lu)", rel, GetLastError());
    }
    m->say(line);
}

static void migrate_tree(Migration *m, const wchar_t *src, const wchar_t *dst, const wchar_t *rel) {
    wchar_t pat[MAX_PATH];
    path_join(pat, MAX_PATH, src, L"*");
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(pat, &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if (!wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L"..")) continue;
        wchar_t s[MAX_PATH], d[MAX_PATH], r[MAX_PATH];
        path_join(s, MAX_PATH, src, fd.cFileName);
        path_join(d, MAX_PATH, dst, fd.cFileName);
        path_join(r, MAX_PATH, rel, fd.cFileName);
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) migrate_tree(m, s, d, r);
        else migrate_file(m, s, d, r);
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

/* Copy memory cards and settings from `from`; never overwrites the player's files. */
static Migration migrate_from(const wchar_t *from, void (*say)(const wchar_t *)) {
    Migration m = {0, 0, say};
    for (size_t i = 0; i < sizeof MIGRATE_ITEMS / sizeof *MIGRATE_ITEMS; i++) {
        wchar_t s[MAX_PATH], d[MAX_PATH];
        path_join(s, MAX_PATH, from, MIGRATE_ITEMS[i]);
        path_join(d, MAX_PATH, g_root, MIGRATE_ITEMS[i]);
        if (dir_exists(s)) migrate_tree(&m, s, d, MIGRATE_ITEMS[i]);
        else if (file_exists(s)) migrate_file(&m, s, d, MIGRATE_ITEMS[i]);
    }
    return m;
}

/* A folder the player picked: the install itself, or its saves folder. */
static int usable_older_install(wchar_t *dir) {
    wchar_t p[MAX_PATH];
    size_t n = wcslen(dir);
    if (n > 6 && !_wcsicmp(dir + n - 6, L"\\saves")) dir[n - 6] = 0;
    path_join(p, MAX_PATH, dir, L"build-release\\settings.toml");
    return count_cards(dir, NULL) || file_exists(p);
}

static void log_append(const wchar_t *text);
static void say_window(const wchar_t *line) { log_append(line); }

static void import_from(HWND hwnd, const wchar_t *from) {
    wchar_t head[MAX_PATH + 40];
    swprintf(head, MAX_PATH + 40, L"Memory cards and settings from %ls:", from);
    log_append(head);
    Migration m = migrate_from(from, say_window);
    wchar_t msg[600];
    if (m.kept)
        swprintf(msg, 600, L"Copied %d file(s). %d file(s) were already in this folder and were "
                 L"kept; to replace them, delete them here first (see the log).", m.copied, m.kept);
    else
        swprintf(msg, 600, L"Copied %d file(s). The older folder was not changed.", m.copied);
    SetWindowTextW(g_status, msg);
    MessageBoxW(hwnd, msg, APP_TITLE, MB_ICONINFORMATION);
}

static void pick_older_install(HWND hwnd) {
    BROWSEINFOW bi = {0};
    wchar_t name[MAX_PATH];
    bi.hwndOwner = hwnd;
    bi.pszDisplayName = name;
    bi.lpszTitle = L"Pick the folder of your older Dead Ball Zone Recompiled version "
                   L"(the one with the saves folder).";
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_NONEWFOLDERBUTTON;
    PIDLIST_ABSOLUTE pidl = SHBrowseForFolderW(&bi);
    if (!pidl) return;
    wchar_t dir[MAX_PATH];
    int ok = SHGetPathFromIDListW(pidl, dir);
    CoTaskMemFree(pidl);
    if (!ok) return;
    if (!usable_older_install(dir)) {
        MessageBoxW(hwnd, L"That folder has no memory cards (saves folder) and no settings. "
                    L"Pick the folder of the older version itself.", APP_TITLE, MB_ICONWARNING);
        return;
    }
    if (same_dir(dir, g_root)) {
        MessageBoxW(hwnd, L"That is this folder. Pick the folder of the older version.",
                    APP_TITLE, MB_ICONWARNING);
        return;
    }
    import_from(hwnd, dir);
}

static void offer_saves(HWND hwnd) {
    wchar_t from[MAX_PATH];
    if (data_folder_mode() || count_cards(g_root, NULL) || !find_older_install(from)) return;
    wchar_t q[MAX_PATH + 300];
    swprintf(q, MAX_PATH + 300, L"Memory cards from an older version were found in:\n\n%ls\n\n"
             L"Copy them, with your settings and key bindings, into this folder? "
             L"The older folder is not changed.", from);
    if (MessageBoxW(hwnd, q, APP_TITLE, MB_YESNO | MB_ICONQUESTION) == IDYES)
        import_from(hwnd, from);
}

static void set_building(int on) {
    InterlockedExchange(&g_building, on);
    EnableWindow(g_btn_build, !on);
    EnableWindow(g_btn_browse, !on);
    if (g_btn_import) EnableWindow(g_btn_import, !on);
    if (on) EnableWindow(g_btn_play, FALSE);
}

static void log_append(const wchar_t *text) {
    int n = GetWindowTextLengthW(g_log);
    if (n > 60000) { SendMessageW(g_log, EM_SETSEL, 0, 20000); SendMessageW(g_log, EM_REPLACESEL, 0, (LPARAM)L""); n = GetWindowTextLengthW(g_log); }
    SendMessageW(g_log, EM_SETSEL, n, n);
    SendMessageW(g_log, EM_REPLACESEL, 0, (LPARAM)text);
    SendMessageW(g_log, EM_REPLACESEL, 0, (LPARAM)L"\r\n");
}

static DWORD WINAPI build_thread(LPVOID unused) {
    (void)unused;
    wchar_t err[2048];
    int code = run_build(err, 2048);
    wchar_t msg[2100];
    if (code == 0) wcscpy(msg, L"Built. Press Play.");
    else if (code == 3) swprintf(msg, 2100, L"Wrong file: %ls", g_wrong[0] ? g_wrong : L"see below");
    else if (err[0]) swprintf(msg, 2100, L"%ls", err);
    else swprintf(msg, 2100, L"The build failed: %ls", g_last_line);
    post_text(WM_APP_DONE, (WPARAM)code, msg);
    return 0;
}

static void start_build(HWND hwnd) {
    wchar_t od[MAX_PATH];
    if (onedrive_folder(g_root, od)) {
        wchar_t q[MAX_PATH + 600];
        swprintf(q, MAX_PATH + 600, ONEDRIVE_TEXT L"\n\nBuild here anyway?", od);
        if (MessageBoxW(hwnd, q, APP_TITLE, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) != IDYES)
            return;
    }
    GetWindowTextW(g_edit, g_disc, MAX_PATH);
    trim(g_disc);
    bin_to_cue(g_disc);
    if (!g_disc[0]) {
        MessageBoxW(hwnd, L"Pick the .cue or .chd file of your Dead Ball Zone (USA) disc first.",
                    APP_TITLE, MB_ICONINFORMATION);
        return;
    }
    SetWindowTextW(g_log, L"");
    SendMessageW(g_bar, PBM_SETPOS, 0, 0);
    SetWindowTextW(g_status, L"Starting...");
    g_cancel = 0;
    set_building(1);
    HANDLE th = CreateThread(NULL, 0, build_thread, NULL, 0, NULL);
    if (th) CloseHandle(th);
    else set_building(0);
}

static void browse(HWND hwnd) {
    wchar_t file[MAX_PATH] = {0};
    GetWindowTextW(g_edit, file, MAX_PATH);
    OPENFILENAMEW ofn = {sizeof ofn};
    ofn.hwndOwner = hwnd;
    ofn.lpstrFilter = L"Disc image (.cue, .chd)\0*.cue;*.chd\0All files\0*.*\0";
    ofn.lpstrFile = file;
    ofn.nMaxFile = MAX_PATH;
    ofn.lpstrTitle = L"Your Dead Ball Zone (USA) disc: the .cue or .chd file";
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
    if (GetOpenFileNameW(&ofn)) {
        SetWindowTextW(g_edit, file);
        EnableWindow(g_btn_build, TRUE);
    }
}

static HWND child(HWND parent, const wchar_t *cls, const wchar_t *text, DWORD style, int x, int y,
                  int w, int h, int id, HFONT font) {
    HWND c = CreateWindowExW(0, cls, text, WS_CHILD | WS_VISIBLE | style, S(x), S(y), S(w), S(h),
                             parent, (HMENU)(INT_PTR)id, GetModuleHandleW(NULL), NULL);
    SendMessageW(c, WM_SETFONT, (WPARAM)font, TRUE);
    return c;
}

static LRESULT CALLBACK wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_CREATE: {
        NONCLIENTMETRICSW ncm = {sizeof ncm};
        SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, sizeof ncm, &ncm, 0);
        HFONT font = CreateFontIndirectW(&ncm.lfMessageFont);
        ncm.lfMessageFont.lfWeight = FW_BOLD;
        ncm.lfMessageFont.lfHeight = MulDiv(ncm.lfMessageFont.lfHeight, 4, 3);
        HFONT big = CreateFontIndirectW(&ncm.lfMessageFont);
        child(hwnd, L"STATIC", APP_TITLE, 0, 12, 10, 536, 26, 0, big);
        child(hwnd, L"STATIC", L"Your disc: the .cue of a Redump dump of the USA disc (SLUS-00658, "
              L".cue + .bin), or a .chd made from it. It is only read, never changed.", 0, 12, 40, 536, 34, 0, font);
        g_edit = child(hwnd, L"EDIT", L"", WS_BORDER | ES_AUTOHSCROLL, 12, 78, 430, 24, IDC_DISC, font);
        g_btn_browse = child(hwnd, L"BUTTON", L"Browse...", BS_PUSHBUTTON, 450, 77, 98, 26, IDC_BROWSE, font);
        g_status = child(hwnd, L"STATIC", L"", SS_LEFTNOWORDWRAP, 12, 114, 536, 20, IDC_STATUS, font);
        g_bar = child(hwnd, PROGRESS_CLASSW, L"", 0, 12, 136, 536, 18, IDC_BAR, font);
        SendMessageW(g_bar, PBM_SETRANGE32, 0, 1000);
        g_log = child(hwnd, L"EDIT", L"", WS_BORDER | WS_VSCROLL | ES_MULTILINE | ES_READONLY |
                      ES_AUTOVSCROLL, 12, 162, 536, 140, IDC_LOG, font);
        if (!data_folder_mode())
            g_btn_import = child(hwnd, L"BUTTON", L"Copy saves from older version...", BS_PUSHBUTTON,
                                 12, 312, 220, 30, IDC_IMPORT, font);
        g_btn_build = child(hwnd, L"BUTTON", L"Build the game", BS_DEFPUSHBUTTON, 300, 312, 140, 30, IDC_BUILD, font);
        g_btn_play = child(hwnd, L"BUTTON", L"Play", BS_PUSHBUTTON, 448, 312, 100, 30, IDC_PLAY, font);
        wchar_t disc[MAX_PATH];
        initial_disc(disc);
        if (g_disc[0]) wcscpy(disc, g_disc);
        SetWindowTextW(g_edit, disc);
        int built = is_built(NULL);
        EnableWindow(g_btn_play, built && !g_missing[0]);
        if (built) SetWindowTextW(g_btn_build, L"Build again");
        SetWindowTextW(g_status, built ? L"Built and ready. Play, or pick a disc and build again."
                                       : L"Pick your disc, then Build the game (about 2 minutes "
                                         L"on a fast PC, longer on older ones).");
        if (g_missing[0]) {
            wchar_t t[MAX_PATH + 600];
            swprintf(t, MAX_PATH + 600, L"The disc the game was built from wasn't found: %ls is "
                     L"gone (moved, renamed or deleted). The game needs it to play. Pick your "
                     L".cue (or a .chd) with Browse..., then click Build again: with the same disc "
                     L"this only checks it (about 10 seconds).", g_missing);
            log_append(t);
            SetWindowTextW(g_status, L"Your disc wasn't found: pick it again, then Build again.");
        }
        wchar_t od[MAX_PATH];
        if (!built && onedrive_folder(g_root, od)) {
            wchar_t t[MAX_PATH + 600];
            swprintf(t, MAX_PATH + 600, ONEDRIVE_TEXT, od);
            log_append(t);
            SetWindowTextW(g_status, L"This folder is inside OneDrive: see below before you build.");
        }
        PostMessageW(hwnd, WM_APP_OFFER_SAVES, 0, 0);   /* once the window is on screen */
        return 0;
    }
    case WM_APP_OFFER_SAVES:
        offer_saves(hwnd);
        return 0;
    case WM_COMMAND:
        switch (LOWORD(wp)) {
        case IDC_BROWSE: browse(hwnd); return 0;
        case IDC_IMPORT: pick_older_install(hwnd); return 0;
        case IDC_BUILD: start_build(hwnd); return 0;
        case IDC_PLAY:
            ShowWindow(hwnd, SW_HIDE);
            play(0, NULL, 0, 0);
            DestroyWindow(hwnd);
            return 0;
        }
        break;
    case WM_APP_PROGRESS: {
        wchar_t *t = (wchar_t *)lp;
        SendMessageW(g_bar, PBM_SETPOS, wp, 0);
        SetWindowTextW(g_status, t);
        free(t);
        return 0;
    }
    case WM_APP_LINE: {
        wchar_t *t = (wchar_t *)lp;
        log_append(t);
        free(t);
        return 0;
    }
    case WM_APP_DONE: {
        wchar_t *t = (wchar_t *)lp;
        set_building(0);
        SetWindowTextW(g_status, t);
        log_append(t);
        if (wp == 0) {
            SendMessageW(g_bar, PBM_SETPOS, 1000, 0);
            SetWindowTextW(g_btn_build, L"Build again");
            EnableWindow(g_btn_play, TRUE);
            SetFocus(g_btn_play);
            SendMessageW(hwnd, DM_SETDEFID, IDC_PLAY, 0);
        } else {
            EnableWindow(g_btn_play, is_built(NULL));
        }
        free(t);
        return 0;
    }
    case WM_CLOSE:
        if (g_building) {
            if (MessageBoxW(hwnd, L"The build is still running. Stop it?", APP_TITLE,
                            MB_YESNO | MB_ICONQUESTION) != IDYES)
                return 0;
            InterlockedExchange(&g_cancel, 1);
            if (g_job) TerminateJobObject(g_job, 1);
        }
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

static int run_window(void) {
    INITCOMMONCONTROLSEX icc = {sizeof icc, ICC_PROGRESS_CLASS | ICC_STANDARD_CLASSES};
    InitCommonControlsEx(&icc);
    CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);     /* folder picker */
    HDC dc = GetDC(NULL);
    g_dpi = GetDeviceCaps(dc, LOGPIXELSY);
    ReleaseDC(NULL, dc);
    WNDCLASSEXW wc = {sizeof wc};
    wc.lpfnWndProc = wnd_proc;
    wc.hInstance = GetModuleHandleW(NULL);
    wc.hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_ARROW);
    wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
    wc.hIcon = LoadIconW(wc.hInstance, MAKEINTRESOURCEW(1));
    wc.lpszClassName = L"DeadBallZoneSetup";
    RegisterClassExW(&wc);
    RECT r = {0, 0, S(560), S(354)};
    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    AdjustWindowRect(&r, style, FALSE);
    g_wnd = CreateWindowExW(0, wc.lpszClassName, APP_TITLE L" - setup", style, CW_USEDEFAULT,
                            CW_USEDEFAULT, r.right - r.left, r.bottom - r.top, NULL, NULL,
                            wc.hInstance, NULL);
    if (!g_wnd) return 1;
    ShowWindow(g_wnd, SW_SHOWNORMAL);
    MSG m;
    while (GetMessageW(&m, NULL, 0, 0) > 0) {
        if (!IsDialogMessageW(g_wnd, &m)) {
            TranslateMessage(&m);
            DispatchMessageW(&m);
        }
    }
    return 0;
}

/* ---- headless ---- */
static void open_stdout(void) {
    g_out = GetStdHandle(STD_OUTPUT_HANDLE);
    if (!g_out || g_out == INVALID_HANDLE_VALUE) {
        /* Started from a terminal without redirection: write to that console. */
        if (AttachConsole(ATTACH_PARENT_PROCESS))
            g_out = CreateFileW(L"CONOUT$", GENERIC_WRITE, FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
    }
    DWORD mode;
    g_out_console = g_out != INVALID_HANDLE_VALUE && GetConsoleMode(g_out, &mode);
}

static int run_headless(void) {
    wchar_t err[2048];
    if (!g_disc[0]) {
        out_raw(L"--prepare needs --disc=<the .cue or .chd file of your Dead Ball Zone (USA) disc>.");
        return 2;
    }
    if (!g_force && is_built(g_disc)) {
        report_progress(1, L"Already built");
        return 0;
    }
    int code = run_build(err, 2048);
    if (code && err[0]) out_raw(err);       /* our own failure: the reason, last */
    return code;
}

/* --copy-saves-from=<dir|auto>: the window's copy, without the window (scripts, tests). */
static int run_copy_saves(const wchar_t *from_arg) {
    wchar_t from[MAX_PATH];
    if (data_folder_mode()) {
        out_raw(L"Not copying: a data folder is set (--data or RECOMPLAUNCHER_DATA); "
                L"RecompLauncher carries files over itself.");
        return 2;
    }
    if (!_wcsicmp(from_arg, L"auto")) {
        if (!find_older_install(from)) {
            out_raw(L"No older version with memory cards found.");
            return 1;
        }
    } else {
        full_path(from_arg, from);
        if (!usable_older_install(from) || same_dir(from, g_root)) {
            out_raw(L"That folder is not an older version with memory cards or settings.");
            return 1;
        }
    }
    wchar_t head[MAX_PATH + 40];
    swprintf(head, MAX_PATH + 40, L"From %ls:", from);
    out_raw(head);
    Migration m = migrate_from(from, out_raw);
    swprintf(head, MAX_PATH + 40, L"Copied %d, kept %d.", m.copied, m.kept);
    out_raw(head);
    return 0;
}

/* --check-folder[=<dir>]: the window's folder checks on this folder (or <dir>, which need
 * not exist yet), without the window (support, tests). */
static int run_check_folder(const wchar_t *dir) {
    wchar_t od[MAX_PATH], t[MAX_PATH + 600];
    if (onedrive_folder(dir[0] ? dir : g_root, od)) {
        swprintf(t, MAX_PATH + 600, ONEDRIVE_TEXT, od);
        out_raw(t);
        return 1;
    }
    out_raw(L"This folder is fine for building (not inside OneDrive).");
    return 0;
}

static void usage(void) {
    const wchar_t *lines[] = {
        APP_TITLE L": builds the game from your own disc, then starts it.",
        L"",
        L"  DeadBallZone.exe                         start the game (setup window if not built yet)",
        L"  DeadBallZone.exe --setup                 setup window: pick a disc, build again",
        L"                                           (or hold Shift while starting it)",
        L"  DeadBallZone.exe --prepare --disc=<cue>  build without a window (progress lines)",
        L"  DeadBallZone.exe [game arguments]        start the game with these arguments",
        L"  DeadBallZone.exe --copy-saves-from=<folder|auto>",
        L"                                           copy memory cards and settings from an older",
        L"                                           version (never overwrites; auto = find it)",
        L"  DeadBallZone.exe --check-folder[=<dir>]  is this folder (or <dir>) a good place to build",
        L"",
        L"Options: --data=<dir> (build tools in <dir>\\cache, logs in <dir>\\logs; default from",
        L"RECOMPLAUNCHER_DATA), --jobs=N, --toolchain-zip=<zip>, --force.",
    };
    for (size_t i = 0; i < sizeof lines / sizeof *lines; i++) out_raw(lines[i]);
}

/* "--name=value" or "--name value": returns the value and advances *i, or NULL. */
static const wchar_t *opt_value(int argc, wchar_t **argv, int *i, const wchar_t *name) {
    size_t n = wcslen(name);
    if (wcsncmp(argv[*i], name, n)) return NULL;
    if (argv[*i][n] == L'=') return argv[*i] + n + 1;
    if (argv[*i][n] == 0 && *i + 1 < argc) return argv[++*i];
    return NULL;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, LPWSTR cmdline, int show) {
    (void)inst; (void)prev; (void)cmdline; (void)show;
    int argc = 0, setup = 0, prepare = 0, help = 0, first_game_arg = 1;
    const wchar_t *copy_from = NULL;
    int check_folder = 0;
    wchar_t check_dir[MAX_PATH] = {0};
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    wchar_t self[MAX_PATH];
    GetModuleFileNameW(NULL, self, MAX_PATH);
    wcscpy(g_root, self);
    wchar_t *slash = wcsrchr(g_root, L'\\');
    if (slash) *slash = 0;
    GetEnvironmentVariableW(L"RECOMPLAUNCHER_DATA", g_data, MAX_PATH);

    /* Our own options come first; the first other argument starts the game's. */
    int i = 1;
    for (; i < argc; i++) {
        const wchar_t *v;
        if (!wcscmp(argv[i], L"--prepare")) prepare = 1;
        else if (!wcscmp(argv[i], L"--setup")) setup = 1;
        else if (!wcscmp(argv[i], L"--force")) g_force = 1;
        else if (!wcscmp(argv[i], L"--check-folder")) check_folder = 1;
        else if (!wcsncmp(argv[i], L"--check-folder=", 15)) { check_folder = 1; full_path(argv[i] + 15, check_dir); }
        else if (!wcscmp(argv[i], L"--help") || !wcscmp(argv[i], L"-h") || !wcscmp(argv[i], L"/?")) help = 1;
        else if ((v = opt_value(argc, argv, &i, L"--disc"))) full_path(v, g_disc);
        else if ((v = opt_value(argc, argv, &i, L"--data"))) full_path(v, g_data);
        else if ((v = opt_value(argc, argv, &i, L"--toolchain-zip"))) full_path(v, g_tc_zip);
        else if ((v = opt_value(argc, argv, &i, L"--jobs"))) g_jobs = _wtoi(v);
        else if ((v = opt_value(argc, argv, &i, L"--copy-saves-from"))) copy_from = v;
        else break;
    }
    first_game_arg = i;
    bin_to_cue(g_disc);
    g_job = new_kill_job();

    if (help) {
        open_stdout();
        usage();
        return 0;
    }
    if (check_folder) {
        open_stdout();
        return run_check_folder(check_dir);
    }
    if (copy_from) {
        open_stdout();
        return run_copy_saves(copy_from);
    }
    if (prepare) {
        g_headless = 1;
        open_stdout();
        return run_headless();
    }
    /* Shift held at start (Shift + double-click) = --setup: rebuild, other disc. */
    if (GetAsyncKeyState(VK_SHIFT) & 0x8000) setup = 1;
    /* Built, but the .bin it was built from is gone (and no --disc given): say so in the
     * window instead of letting the game open a bare file picker. */
    if (!setup && is_built(NULL) && (g_disc[0] || !disc_missing(g_missing)))
        return play(argc, argv, first_game_arg, 1);
    return run_window();
}
