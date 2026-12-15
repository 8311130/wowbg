# -*- coding: utf-8 -*-
"""
魔兽世界战场排队提醒（纯 Win32 + ctypes，无第三方依赖）
========================================================
检测原理：魔兽最小化时排到战场会反复调用 FlashWindowEx，explorer 向注册了
shell hook 的窗口广播 HSHELL_FLASH。本程序监听该消息，确认来源是魔兽窗口
（Wow*.exe / 类名 GxWindow* / 标题含“魔兽世界”或“World of Warcraft”）后：
  - 弹出置顶提醒窗口：“排队成功提醒” + 【确定】【重排】按钮
  - 循环播放提示音
按钮行为：
  - 【确定】停止提示音 → 关闭弹窗 → 主窗口最小化到系统托盘，继续监测（带静默冷却）
  - 【重排】停止提示音 → 关闭弹窗 → 等待魔兽停止闪烁后自动恢复监测，继续等待下一次排队
退出方式：主窗口的“退出”按钮 / 托盘右键菜单“退出”。
托盘左键：显示主窗口；右键：显示主窗口 / 设置提示音乐 / 关于 / 退出。
设置提示音乐：选择 wav / mp3 等音频作为警报音，文件会复制到程序目录并写入 settings.json，
      换电脑随目录一起带走；再次选择程序自带 alarm.wav 即可恢复默认警报音。
关于：显示作者与声明。

用法：
  python wow_queue_alert.py                # 正常运行（有控制台日志）
  pythonw wow_queue_alert.py               # 无控制台窗口运行（推荐，run_alert.bat 即此方式）
  python wow_queue_alert.py --mute         # 调试：不实际播放声音
  python wow_queue_alert.py --selftest     # 自测：模拟魔兽窗口闪烁，自动验证完整流程
"""
import argparse
import ctypes
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import wave
from ctypes import wintypes as wt

APP_TITLE = "魔兽战场排队提醒"
POPUP_TEXT = "排队成功提醒"
POPUP_HINT = "点击【确定】最小化程序并停止监测 · 点击【重排】继续监测"
QUIET_SECONDS_DEFAULT = 5.0   # 关闭弹窗后，魔兽安静多久才重新武装（防止残余闪烁事件再次弹窗）
ABOUT_TEXT = (
    "作者：本工具由魔兽世界无限PVP-风舞叶 飘零制作\n"
    "抖音：上山吃老虎\n"
    "声明：本程序功能由windows操作系统自身事件进行提醒，不读取游戏内存，不干扰游戏进程，不是外挂。"
)

try:
    import winsound
except Exception:  # pragma: no cover
    winsound = None

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
winmm = ctypes.WinDLL("winmm", use_last_error=True)

# ---------------- 基础类型 / 常量 ----------------
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)

WS_OVERLAPPED = 0x00000000
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_TABSTOP = 0x00010000
WS_MINIMIZEBOX = 0x00020000
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20
WS_OVERLAPPEDWINDOW_FIXED = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX
WS_POPUP_DIALOG = WS_POPUP | WS_CAPTION | WS_SYSMENU

SS_CENTER = 0x00000001
SS_NOPREFIX = 0x00000080
BS_PUSHBUTTON = 0x00000000
BS_DEFPUSHBUTTON = 0x00000001

WM_CREATE = 0x0001
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_SETTEXT = 0x000C
WM_TIMER = 0x0113
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
WM_CTLCOLORSTATIC = 0x0138
WM_APP = 0x8000

BN_CLICKED = 0
BM_CLICK = 0x00F5

SW_HIDE = 0
SW_SHOW = 5
SW_MINIMIZE = 6

HWND_TOPMOST = wt.HWND(-1)
HWND_NOTOPMOST = wt.HWND(-2)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
COLOR_WINDOW = 5
IDC_ARROW = 32512
IDI_APPLICATION = 32512

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_INFO = 0x10
NIIF_INFO = 0x01
NIIF_NOSOUND = 0x10

TRAY_CB = WM_APP + 1
TM_TICK = 1
TM_BLINK = 2
TICK_MS = 300
BLINK_MS = 420

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WOW_PROCESS_NAMES = {"wow.exe", "wowclassic.exe", "wowt.exe", "wowclassict.exe"}

HSHELL_REDRAW = 6
HSHELL_FLASH = 0x8006

# 控件 ID
ID_CONFIRM = 101
ID_REQUEUE = 102
ID_HIDE = 201
ID_QUIT = 202
ID_START = 203
ID_SETTINGS = 204
ID_ABOUT = 205

# 托盘右键菜单命令
TRAY_SHOW = 1
TRAY_SETTINGS = 2
TRAY_ABOUT = 3
TRAY_EXIT = 4

# 文件选择对话框（GetOpenFileNameW）
OFN_HIDEREADONLY = 0x00000004
OFN_NOCHANGEDIR = 0x00000008
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_EXPLORER = 0x00080000

# 警报音设置
APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
DEFAULT_ALARM_NAME = "alarm.wav"
CUSTOM_ALARM_PREFIX = "alarm_custom"
AUDIO_EXTS = (".wav", ".mp3", ".wma", ".m4a", ".aac", ".ogg")
AUDIO_FILTER_TEXT = "音频文件 (*.wav;*.mp3;*.wma;*.m4a;*.aac;*.ogg)"
MCI_ALARM_ALIAS = "wqa_alarm_snd"
MCI_PROBE_ALIAS = "wqa_alarm_probe"
HIDDEN_DESKTOP = False   # 自测是否运行在独立隐藏桌面（隐藏桌面无法弹系统对话框）

# 颜色（COLORREF = 0x00BBGGRR）
def RGB(r, g, b):
    return r | (g << 8) | (b << 16)


COL_MAIN_BG = RGB(246, 247, 250)
COL_TEXT = RGB(33, 37, 41)
COL_TEXT_DIM = RGB(108, 117, 125)
COL_GREEN = RGB(36, 130, 60)
COL_RED = RGB(198, 40, 40)
COL_ORANGE = RGB(196, 112, 0)
COL_WHITE = RGB(255, 255, 255)
COL_POPUP_BG_A = RGB(183, 28, 28)    # 深红
COL_POPUP_BG_B = RGB(230, 81, 0)     # 橙红


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", ctypes.c_ubyte * 16),
        ("hBalloonIcon", wt.HICON),
    ]


class FLASHWINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("hwnd", wt.HWND),
        ("dwFlags", wt.DWORD),
        ("uCount", wt.UINT),
        ("dwTimeout", wt.DWORD),
    ]


class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wt.DWORD),
        ("hwndOwner", wt.HWND),
        ("hInstance", wt.HINSTANCE),
        ("lpstrFilter", wt.LPCWSTR),
        ("lpstrCustomFilter", wt.LPWSTR),
        ("nMaxCustFilter", wt.DWORD),
        ("nFilterIndex", wt.DWORD),
        ("lpstrFile", wt.LPWSTR),
        ("nMaxFile", wt.DWORD),
        ("lpstrFileTitle", wt.LPWSTR),
        ("nMaxFileTitle", wt.DWORD),
        ("lpstrInitialDir", wt.LPCWSTR),
        ("lpstrTitle", wt.LPCWSTR),
        ("Flags", wt.DWORD),
        ("nFileOffset", wt.WORD),
        ("nFileExtension", wt.WORD),
        ("lpstrDefExt", wt.LPCWSTR),
        ("lCustData", wt.LPARAM),
        ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", wt.LPCWSTR),
        ("pvReserved", ctypes.c_void_p),
        ("dwReserved", wt.DWORD),
        ("FlagsEx", wt.DWORD),
    ]


# ---------------- 函数原型 ----------------
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.UpdateWindow.argtypes = [wt.HWND]
user32.UpdateWindow.restype = wt.BOOL
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
user32.SetWindowTextW.restype = wt.BOOL
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.restype = wt.BOOL
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD]
user32.AdjustWindowRectEx.restype = wt.BOOL
user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
user32.SendMessageW.restype = LRESULT
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, WPARAM, LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.PeekMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.TranslateMessage.restype = wt.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.InvalidateRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT), wt.BOOL]
user32.InvalidateRect.restype = wt.BOOL
user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wt.HICON
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wt.HANDLE
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
user32.RegisterWindowMessageW.restype = wt.UINT
user32.RegisterShellHookWindow.argtypes = [wt.HWND]
user32.RegisterShellHookWindow.restype = wt.BOOL
user32.DeregisterShellHookWindow.argtypes = [wt.HWND]
user32.DeregisterShellHookWindow.restype = wt.BOOL
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wt.BOOL
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = wt.BOOL
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.DestroyMenu.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetDpiForSystem.argtypes = []
user32.GetDpiForSystem.restype = wt.UINT
user32.SetProcessDPIAware.argtypes = []
user32.SetProcessDPIAware.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.FlashWindowEx.argtypes = [ctypes.POINTER(FLASHWINFO)]
user32.FlashWindowEx.restype = wt.BOOL
user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
comdlg32.GetOpenFileNameW.restype = wt.BOOL
comdlg32.CommDlgExtendedError.argtypes = []
comdlg32.CommDlgExtendedError.restype = wt.DWORD
winmm.mciSendStringW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.UINT, wt.HWND]
winmm.mciSendStringW.restype = wt.DWORD
winmm.mciGetErrorStringW.argtypes = [wt.DWORD, wt.LPWSTR, wt.UINT]
winmm.mciGetErrorStringW.restype = wt.BOOL
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND
user32.CreateDesktopW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
user32.CreateDesktopW.restype = wt.HANDLE
user32.SetThreadDesktop.argtypes = [wt.HANDLE]
user32.SetThreadDesktop.restype = wt.BOOL
user32.CloseDesktop.argtypes = [wt.HANDLE]
user32.CloseDesktop.restype = wt.BOOL

gdi32.CreateSolidBrush.argtypes = [wt.DWORD]
gdi32.CreateSolidBrush.restype = wt.HBRUSH
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR,
]
gdi32.CreateFontW.restype = wt.HFONT
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SetTextColor.argtypes = [wt.HDC, wt.DWORD]
gdi32.SetTextColor.restype = wt.DWORD
gdi32.SetBkColor.argtypes = [wt.HDC, wt.DWORD]
gdi32.SetBkColor.restype = wt.DWORD
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.GetStockObject.argtypes = [ctypes.c_int]
gdi32.GetStockObject.restype = wt.HGDIOBJ
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.BitBlt.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi32.GetDIBits.restype = ctypes.c_int

kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE

ERROR_ALREADY_EXISTS = 183


# ---------------- 工具函数 ----------------
def _h(h):
    """把 ctypes 返回的句柄统一转成 int，方便比较和作为 LRESULT 返回"""
    return h.value if hasattr(h, "value") else h


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass


def get_class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def get_window_title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def get_process_name(hwnd):
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(h)


def looks_like_wow(hwnd):
    """多特征判断是否魔兽窗口：进程名 / 窗口类 GxWindow* / 标题"""
    proc = get_process_name(hwnd).lower()
    if proc in WOW_PROCESS_NAMES:
        return True
    cls = get_class_name(hwnd)
    if cls.startswith("GxWindow"):
        return True
    title = get_window_title(hwnd).lower()
    return ("world of warcraft" in title) or ("魔兽世界" in title)


def alarm_wav_path():
    base = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(base, "alarm.wav")
    try:
        if os.path.exists(p) and os.path.getsize(p) > 2000:
            return p
        _generate_alarm_wav(p)
        return p
    except Exception:
        p2 = os.path.join(os.environ.get("TEMP", "."), "wow_queue_alert_alarm.wav")
        if not (os.path.exists(p2) and os.path.getsize(p2) > 2000):
            _generate_alarm_wav(p2)
        return p2


def _generate_alarm_wav(path):
    """生成循环警报音：高低音交替的“嘀嘟”警报，1.0 秒一循环"""
    rate = 22050
    amp = 0.55 * 32767
    segments = [(0.24, 1040.0), (0.02, 0.0), (0.24, 780.0), (0.02, 0.0),
                (0.24, 1040.0), (0.02, 0.0), (0.24, 780.0), (0.02, 0.0)]
    frames = bytearray()
    for dur, freq in segments:
        n = int(rate * dur)
        for i in range(n):
            if freq <= 0:
                v = 0.0
            else:
                v = math.sin(2 * math.pi * freq * i / rate)
                # 轻微包络，避免爆音
                fade = int(rate * 0.01)
                if i < fade:
                    v *= i / fade
                elif i >= n - fade:
                    v *= (n - i) / fade
            frames += struct.pack("<h", int(amp * v))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


# ---------------- 警报音设置（wav / mp3 等） ----------------
def default_alarm_path():
    return os.path.join(APP_DIR, DEFAULT_ALARM_NAME)


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data):
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)


def alarm_audio_kind(path):
    return "wav" if os.path.splitext(path)[1].lower() == ".wav" else "mci"


def mci_send(cmd):
    buf = ctypes.create_unicode_buffer(512)
    err = winmm.mciSendStringW(cmd, buf, len(buf), None)
    return int(err), buf.value


def mci_error_text(err):
    buf = ctypes.create_unicode_buffer(512)
    try:
        winmm.mciGetErrorStringW(int(err), buf, len(buf))
    except Exception:
        pass
    return buf.value or f"MCI error {err}"


def probe_audio_file(path):
    """检查文件能否作为警报音循环播放；返回 (kind, err_text)，kind=None 表示不可用。
    wav 走 winsound（实际播放时），其余格式（mp3/wma 等）用 Windows 自带 MCI 解码器试开一次。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in AUDIO_EXTS:
        return None, "仅支持 " + " / ".join(e[1:] for e in AUDIO_EXTS) + " 格式"
    try:
        if os.path.getsize(path) < 16:
            return None, "文件为空或过小"
    except OSError as e:
        return None, f"无法读取文件：{e}"
    if ext == ".wav":
        try:
            with open(path, "rb") as f:
                head = f.read(12)
        except OSError as e:
            return None, f"无法读取文件：{e}"
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return None, "不是有效的 WAV 文件"
        return "wav", ""
    alias = MCI_PROBE_ALIAS
    mci_send(f"close {alias}")
    err, _ = mci_send(f'open "{path}" type mpegvideo alias {alias}')
    if err:
        mci_send(f"close {alias}")
        err, _ = mci_send(f'open "{path}" alias {alias}')
        if err:
            mci_send(f"close {alias}")
            return None, f"系统解码器无法打开该文件（{mci_error_text(err)}）"
    mci_send(f"close {alias}")
    return "mci", ""


def resolve_saved_alarm():
    """读取 settings.json 里保存的自定义警报音；文件不存在或无效时返回 None"""
    name = load_settings().get("alarm_file")
    if not isinstance(name, str) or not name:
        return None
    name = os.path.basename(name)  # 只接受程序目录内的文件名，保证整目录可搬走
    if not name or name == DEFAULT_ALARM_NAME:
        return None
    p = os.path.join(APP_DIR, name)
    try:
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return p
    except OSError:
        pass
    return None


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def _save_dc_as_bmp(mem_dc, bmp, w, h, path):
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h  # top-down
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 24
    bi.bmiHeader.biCompression = 0
    stride = ((w * 3 + 3) // 4) * 4
    buf = ctypes.create_string_buffer(stride * h)
    gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    with open(path, "wb") as f:
        f.write(b"BM" + struct.pack("<IHHI", 14 + 40 + stride * h, 0, 0, 54))
        f.write(struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 24, 0, stride * h, 0, 0, 0, 0))
        f.write(buf.raw[: stride * h])


def capture_window_bmp(hwnd, path):
    """用 PrintWindow 把指定窗口渲染成 BMP（自测用，隐藏桌面/被遮挡也能截）"""
    rc = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        return False
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w <= 0 or h <= 0:
        return False
    hdc_screen = user32.GetDC(None)
    mem_dc = gdi32.CreateCompatibleDC(hdc_screen)
    bmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
    gdi32.SelectObject(mem_dc, bmp)
    ok = bool(user32.PrintWindow(hwnd, mem_dc, 2))  # PW_RENDERFULLCONTENT
    if ok:
        _save_dc_as_bmp(mem_dc, bmp, w, h, path)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(None, hdc_screen)
    return ok


# ---------------- 主程序 ----------------
class AlertApp:
    def __init__(self, mute=False, quiet_seconds=QUIET_SECONDS_DEFAULT, selftest=False):
        self.mute = mute
        self.quiet_seconds = quiet_seconds
        self.selftest = selftest
        self.exit_code = 0
        self.quitting = False

        # 状态：idle(未开始) / monitoring(监测中) / alerting(提醒中) / quiet(关闭后等魔兽停止闪烁) / stopped(已停止)
        self.state = "idle"
        self.state_text_shown = ""
        self.last_wow_flash = -1e9
        self.alert_count = 0
        self.last_alert_time = "-"
        self.sound_playing = False

        self.hwnd_main = None
        self.hwnd_popup = None
        self.hwnd_status = None
        self.hwnd_hint = None
        self.hwnd_btn_confirm = None
        self.hwnd_btn_requeue = None
        self.hwnd_btn_start = None
        self.main_buttons = []

        self.hfont_popup_title = None
        self.hfont_popup_hint = None
        self.hfont_btn_big = None
        self.hfont_status = None
        self.hfont_hint = None
        self.hfont_btn = None
        self.brush_main_bg = None
        self.brush_popup = [None, None]
        self.popup_bg_idx = 0

        self.hicon = None
        self.tray_added = False
        self.wav_path = None
        self.audio_kind = "wav"

        self.selftest_thread = None
        self.selftest_failed = False
        self.selftest_messages = []

        self.dpi = 96
        try:
            user32.SetProcessDPIAware()
            self.dpi = int(user32.GetDpiForSystem()) or 96
        except Exception:
            self.dpi = 96
        self.sc = self.dpi / 96.0

        self.hinst = kernel32.GetModuleHandleW(None)
        self.wp = WNDPROC(self._wndproc)  # 保持引用
        self.msg_shellhook = user32.RegisterWindowMessageW("SHELLHOOK")
        self.msg_taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

        # 托盘图标
        try:
            self.hicon = _h(user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION)))
        except Exception:
            self.hicon = None

        # 画刷
        self.brush_main_bg = _h(gdi32.CreateSolidBrush(COL_MAIN_BG))
        self.brush_popup[0] = _h(gdi32.CreateSolidBrush(COL_POPUP_BG_A))
        self.brush_popup[1] = _h(gdi32.CreateSolidBrush(COL_POPUP_BG_B))

        # 字体
        self._create_fonts()
        # 警报音文件（mute 时也生成默认文件，保证真实运行无误；有自定义设置则优先用自定义）
        try:
            self.wav_path = alarm_wav_path()
            custom = resolve_saved_alarm()
            if custom:
                kind, err = probe_audio_file(custom)
                if kind:
                    self.wav_path = custom
                    self.audio_kind = kind
                    log(f"已加载自定义警报音: {custom} ({kind})")
                else:
                    log(f"自定义警报音不可用（{err}），改用默认警报音")
        except Exception as e:
            self.wav_path = None
            log(f"生成警报音失败: {e}")

        self._register_class()
        self._create_main_window()

    # ---------- 尺寸/字体 ----------
    def S(self, v):
        return int(round(v * self.sc))

    def _font(self, pt, weight=400, face="Microsoft YaHei UI"):
        h = gdi32.CreateFontW(-self.S(pt * 96 / 72 * 1.0), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, face)
        if not h:
            h = gdi32.GetStockObject(17)  # DEFAULT_GUI_FONT
        return _h(h)

    def _create_fonts(self):
        self.hfont_popup_title = self._font(32, 700)
        self.hfont_popup_hint = self._font(10, 400)
        self.hfont_btn_big = self._font(12, 700)
        self.hfont_status = self._font(11, 700)
        self.hfont_hint = self._font(9, 400)
        self.hfont_btn = self._font(10, 400)

    # ---------- 窗口类 ----------
    def _register_class(self):
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = self.wp
        wc.hInstance = self.hinst
        wc.hIcon = self.hicon
        wc.hCursor = _h(user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)))
        wc.hbrBackground = None
        wc.lpszClassName = "WowQueueAlertWnd"
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            raise ctypes.WinError(ctypes.get_last_error())

    def _create_main_window(self):
        client_w, client_h = self.S(430), self.S(212)
        rect = wt.RECT(0, 0, client_w, client_h)
        user32.AdjustWindowRectEx(ctypes.byref(rect), WS_OVERLAPPEDWINDOW_FIXED, False, 0)
        win_w, win_h = rect.right - rect.left, rect.bottom - rect.top
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        x, y = (sw - win_w) // 2, (sh - win_h) // 2
        self.hwnd_main = _h(user32.CreateWindowExW(
            0, "WowQueueAlertWnd", APP_TITLE, WS_OVERLAPPEDWINDOW_FIXED,
            x, y, win_w, win_h, None, None, self.hinst, None,
        ))
        if not self.hwnd_main:
            raise ctypes.WinError(ctypes.get_last_error())

        self.hwnd_status = _h(user32.CreateWindowExW(
            0, "STATIC", "", WS_CHILD | WS_VISIBLE | SS_NOPREFIX,
            self.S(26), self.S(28), self.S(378), self.S(30),
            self.hwnd_main, None, self.hinst, None,
        ))
        self.hwnd_hint = _h(user32.CreateWindowExW(
            0, "STATIC",
            "排到时弹窗提醒并循环响铃：【确定】最小化并停止监测，【重排】继续监测。\n点【开始监测】后自动最小化到托盘；托盘图标可再次打开本窗口。",
            WS_CHILD | WS_VISIBLE | SS_NOPREFIX,
            self.S(26), self.S(66), self.S(378), self.S(74),
            self.hwnd_main, None, self.hinst, None,
        ))
        self.hwnd_btn_start = _h(user32.CreateWindowExW(
            0, "BUTTON", "开始监测", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            self.S(26), self.S(148), self.S(120), self.S(40),
            self.hwnd_main, wt.HMENU(ID_START), self.hinst, None,
        ))
        self.hwnd_btn_hide = _h(user32.CreateWindowExW(
            0, "BUTTON", "隐藏到托盘", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            self.S(156), self.S(148), self.S(130), self.S(40),
            self.hwnd_main, wt.HMENU(ID_HIDE), self.hinst, None,
        ))
        self.hwnd_btn_quit = _h(user32.CreateWindowExW(
            0, "BUTTON", "退出", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            self.S(296), self.S(148), self.S(108), self.S(40),
            self.hwnd_main, wt.HMENU(ID_QUIT), self.hinst, None,
        ))
        for ctrl, font in ((self.hwnd_status, self.hfont_status), (self.hwnd_hint, self.hfont_hint),
                           (self.hwnd_btn_start, self.hfont_btn), (self.hwnd_btn_hide, self.hfont_btn),
                           (self.hwnd_btn_quit, self.hfont_btn)):
            user32.SendMessageW(ctrl, WM_SETFONT, font, True)
        self._set_status()

        # 托盘图标 + shell hook + 定时器
        self.tray_add()
        ok = user32.RegisterShellHookWindow(self.hwnd_main)
        log(f"RegisterShellHookWindow -> {'OK' if ok else 'FAIL err=' + str(ctypes.get_last_error())}")
        user32.SetTimer(self.hwnd_main, TM_TICK, TICK_MS, None)
        if os.environ.get("WQA_DEBUG"):
            log(f"hwnd_main=0x{self.hwnd_main:X} hwnd_status=0x{self.hwnd_status:X}")
        user32.ShowWindow(self.hwnd_main, SW_SHOW)
        user32.UpdateWindow(self.hwnd_main)

    # ---------- 状态文本 ----------
    def _status_desc(self):
        if self.state == "idle":
            return "○ 未开始监测：点击【开始监测】开始"
        if self.state == "monitoring":
            return f"● 监测中：等待战场排入…（已提醒 {self.alert_count} 次）"
        if self.state == "alerting":
            return "● 提醒中：排队成功提醒已弹出，请点击弹窗按钮"
        if self.state == "stopped":
            return "○ 已停止提醒和监测：点击【开始监测】重新开始"
        return "○ 已关闭提醒，等待魔兽停止闪烁后自动恢复监测…"

    def _set_status(self):
        text = self._status_desc()
        if self.hwnd_status and text != self.state_text_shown:
            self.state_text_shown = text
            user32.SetWindowTextW(self.hwnd_status, text)
            user32.InvalidateRect(self.hwnd_status, None, True)

    # ---------- 托盘 ----------
    def _tray_base(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd_main
        nid.uID = 1
        return nid

    def _tray_status(self):
        return {"idle": "未开始监测", "monitoring": "监测中", "alerting": "提醒中",
                "quiet": "等待恢复监测", "stopped": "已停止监测"}.get(self.state, "监测中")

    def tray_add(self):
        if not self.hwnd_main:
            return
        nid = self._tray_base()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = TRAY_CB
        nid.hIcon = self.hicon
        nid.szTip = f"{APP_TITLE} · {self._tray_status()}"
        ok = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self.tray_added = bool(ok)
        if not ok:
            log(f"Shell_NotifyIcon NIM_ADD 失败 err={ctypes.get_last_error()}")

    def tray_delete(self):
        if not self.tray_added:
            return
        nid = self._tray_base()
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self.tray_added = False

    def tray_update_tip(self, status=None):
        if not self.tray_added:
            return
        if status is None:
            status = self._tray_status()
        nid = self._tray_base()
        nid.uFlags = NIF_TIP
        nid.szTip = f"{APP_TITLE} · {status}"
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def tray_balloon(self, title, text):
        if not self.tray_added:
            return
        nid = self._tray_base()
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    # ---------- 声音 ----------
    def start_sound(self):
        if self.sound_playing:
            return
        self.sound_playing = True
        if self.mute:
            log("SOUND: start (mute, 未实际播放)")
            return
        if not self.wav_path:
            log("SOUND: 未找到可用警报音，跳过播放")
            return
        if self.audio_kind == "wav":
            if winsound:
                try:
                    winsound.PlaySound(self.wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
                except Exception as e:
                    log(f"播放警报音失败: {e}")
            else:
                log("播放警报音失败: winsound 不可用")
            return
        # mp3 / wma 等：用 MCI（Windows 自带解码器）循环播放
        alias = MCI_ALARM_ALIAS
        mci_send(f"close {alias}")
        err, _ = mci_send(f'open "{self.wav_path}" type mpegvideo alias {alias}')
        if err:
            mci_send(f"close {alias}")
            err, _ = mci_send(f'open "{self.wav_path}" alias {alias}')
        if err:
            log(f"播放警报音失败(MCI open): {mci_error_text(err)}")
            return
        err, _ = mci_send(f"play {alias} repeat")
        if err:
            log(f"播放警报音失败(MCI play): {mci_error_text(err)}")
            mci_send(f"close {alias}")

    def stop_sound(self):
        if not self.sound_playing:
            return
        self.sound_playing = False
        if self.mute:
            log("SOUND: stop (mute)")
            return
        if winsound:
            try:
                winsound.PlaySound(None, 0)
            except Exception as e:
                log(f"停止警报音失败: {e}")
        mci_send(f"stop {MCI_ALARM_ALIAS}")
        mci_send(f"close {MCI_ALARM_ALIAS}")

    # ---------- 提醒弹窗 ----------
    def show_popup(self):
        if self.hwnd_popup:
            return
        client_w, client_h = self.S(460), self.S(244)
        rect = wt.RECT(0, 0, client_w, client_h)
        user32.AdjustWindowRectEx(ctypes.byref(rect), WS_POPUP_DIALOG, False, 0)
        win_w, win_h = rect.right - rect.left, rect.bottom - rect.top
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        x, y = (sw - win_w) // 2, (sh - win_h) // 2

        # WS_EX_NOACTIVATE：弹出时不抢键盘焦点；WS_EX_TOOLWINDOW：不占任务栏/Alt+Tab
        self.hwnd_popup = _h(user32.CreateWindowExW(
            WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, "WowQueueAlertWnd", APP_TITLE, WS_POPUP_DIALOG,
            x, y, win_w, win_h, None, None, self.hinst, None,
        ))
        if not self.hwnd_popup:
            log(f"创建弹窗失败 err={ctypes.get_last_error()}")
            return
        self._popup_title = _h(user32.CreateWindowExW(
            0, "STATIC", POPUP_TEXT, WS_CHILD | WS_VISIBLE | SS_CENTER | SS_NOPREFIX,
            self.S(10), self.S(40), self.S(440), self.S(58),
            self.hwnd_popup, None, self.hinst, None,
        ))
        self._popup_hint = _h(user32.CreateWindowExW(
            0, "STATIC", POPUP_HINT, WS_CHILD | WS_VISIBLE | SS_CENTER | SS_NOPREFIX,
            self.S(10), self.S(110), self.S(440), self.S(26),
            self.hwnd_popup, None, self.hinst, None,
        ))
        self.hwnd_btn_confirm = _h(user32.CreateWindowExW(
            0, "BUTTON", "确定", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
            self.S(62), self.S(166), self.S(150), self.S(50),
            self.hwnd_popup, wt.HMENU(ID_CONFIRM), self.hinst, None,
        ))
        self.hwnd_btn_requeue = _h(user32.CreateWindowExW(
            0, "BUTTON", "重排", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
            self.S(248), self.S(166), self.S(150), self.S(50),
            self.hwnd_popup, wt.HMENU(ID_REQUEUE), self.hinst, None,
        ))
        for ctrl, font in ((self._popup_title, self.hfont_popup_title),
                           (self._popup_hint, self.hfont_popup_hint),
                           (self.hwnd_btn_confirm, self.hfont_btn_big),
                           (self.hwnd_btn_requeue, self.hfont_btn_big)):
            user32.SendMessageW(ctrl, WM_SETFONT, font, True)

        self.popup_bg_idx = 0
        user32.SetTimer(self.hwnd_popup, TM_BLINK, BLINK_MS, None)
        # 置顶显示但不激活（SWP_NOACTIVATE），不抢前台程序的键盘/鼠标焦点
        user32.SetWindowPos(self.hwnd_popup, HWND_TOPMOST, x, y, win_w, win_h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        user32.UpdateWindow(self.hwnd_popup)
        log(f"POPUP shown: rect=({x},{y},{win_w}x{win_h})（置顶不抢焦点）")

    def destroy_popup(self):
        if self.hwnd_popup:
            user32.KillTimer(self.hwnd_popup, TM_BLINK)
            user32.DestroyWindow(self.hwnd_popup)
        self.hwnd_popup = None
        self.hwnd_btn_confirm = None
        self.hwnd_btn_requeue = None

    # ---------- 核心事件 ----------
    def on_shell_flash(self, hwnd):
        """收到 HSHELL_FLASH：更新魔兽活跃时间，必要时触发提醒"""
        if not looks_like_wow(hwnd):
            return
        self.last_wow_flash = time.monotonic()
        if self.state == "monitoring":
            self.trigger_alert(hwnd)

    def trigger_alert(self, hwnd):
        if self.state != "monitoring":
            return
        self.state = "alerting"
        self.last_wow_flash = max(self.last_wow_flash, time.monotonic())
        self.alert_count += 1
        self.last_alert_time = time.strftime("%H:%M:%S")
        log(f"ALERT #{self.alert_count}: 检测到魔兽闪烁 hwnd=0x{hwnd:X} -> 弹出提醒并播放警报音")
        self.show_popup()
        self.start_sound()
        self._set_status()
        self.tray_update_tip()

    def on_confirm(self):
        """【确定】：停止提示音、关闭弹窗、最小化程序，并停止所有提醒和监测（直到手动点【开始监测】）"""
        if not self.hwnd_popup:
            return
        self.stop_sound()
        self.destroy_popup()
        self.state = "stopped"
        self._set_status()
        self.tray_update_tip()
        if self.hwnd_main:
            user32.ShowWindow(self.hwnd_main, SW_HIDE)
        self.tray_balloon("已停止提醒和监测", "程序已最小化到系统托盘；需要时打开主窗口点击【开始监测】。")
        log("CONFIRM: 提示音停止，弹窗关闭，程序最小化到托盘，已停止提醒和监测")

    def start_monitoring(self):
        """点击【开始监测】：进入监测状态，并自动最小化到托盘"""
        if self.state == "monitoring":
            return
        self.state = "monitoring"
        self.last_wow_flash = -1e9
        self._set_status()
        self.tray_update_tip()
        if self.hwnd_main:
            user32.ShowWindow(self.hwnd_main, SW_HIDE)
        self.tray_balloon("已开始监测", "程序已最小化到系统托盘，战场排到时会弹出提醒窗口。")
        log("START: 手动开始监测，程序已最小化到托盘，等待战场排入…")

    def on_requeue(self):
        """【重排】：停止提示音、关闭弹窗，等待魔兽停止闪烁后重新开始监测循环"""
        if not self.hwnd_popup:
            return
        self.stop_sound()
        self.destroy_popup()
        self.state = "quiet"
        self._set_status()
        self.tray_update_tip()
        if self.hwnd_main:
            user32.ShowWindow(self.hwnd_main, SW_HIDE)
        self.tray_balloon("已重新开始监测", "等待下一次战场排入，排到后会再次弹出提醒。")
        log("REQUEUE: 提示音停止，弹窗关闭，等待魔兽停止闪烁后重新开始监测")

    def on_tick(self):
        if self.state == "quiet":
            gap = time.monotonic() - self.last_wow_flash
            if gap >= self.quiet_seconds:
                self.state = "monitoring"
                log(f"REARMED: 魔兽已静默 {gap:.1f}s，重新进入监测状态")
            self._set_status()
            self.tray_update_tip()
        else:
            self._set_status()

    # ---------- 界面命令 ----------
    def show_main(self):
        if self.hwnd_main:
            user32.ShowWindow(self.hwnd_main, SW_SHOW)
            user32.SetForegroundWindow(self.hwnd_main)

    def do_exit(self, code=0):
        if self.quitting:
            return
        self.quitting = True
        self.exit_code = code
        if os.environ.get("WQA_DEBUG"):
            import traceback
            log("do_exit caller: " + " <- ".join(f"{f.name}:{f.lineno}" for f in traceback.extract_stack()[-4:-1]))
        log("EXIT: 正在退出…")
        self.stop_sound()
        self.destroy_popup()
        self.tray_delete()
        if self.hwnd_main:
            user32.KillTimer(self.hwnd_main, TM_TICK)
            try:
                user32.DeregisterShellHookWindow(self.hwnd_main)
            except Exception:
                pass
            user32.DestroyWindow(self.hwnd_main)

    def _show_tray_menu(self):
        menu = _h(user32.CreatePopupMenu())
        user32.AppendMenuW(menu, MF_STRING, TRAY_SHOW, "显示主窗口")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, TRAY_SETTINGS, "设置提示音乐")
        user32.AppendMenuW(menu, MF_STRING, TRAY_ABOUT, "关于")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, TRAY_EXIT, "退出")
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd_main)
        cmd = user32.TrackPopupMenu(
            menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD,
            pt.x, pt.y, 0, self.hwnd_main, None,
        )
        user32.PostMessageW(self.hwnd_main, 0, 0, 0)
        user32.DestroyMenu(menu)
        if cmd == TRAY_SHOW:
            self.show_main()
        elif cmd == TRAY_SETTINGS:
            self.on_settings()
        elif cmd == TRAY_ABOUT:
            self.on_about()
        elif cmd == TRAY_EXIT:
            self.do_exit(0)

    # ---------- 托盘菜单：设置 / 关于 ----------
    def on_about(self):
        user32.MessageBoxW(self.hwnd_main, ABOUT_TEXT, "关于", 0x40)  # MB_OK | MB_ICONINFORMATION

    def pick_audio_file(self):
        """弹出系统文件选择框，返回选中的音频路径；取消返回 None"""
        owner = self.hwnd_main if (self.hwnd_main and user32.IsWindowVisible(self.hwnd_main)) else None
        buf = ctypes.create_unicode_buffer(1024)
        ofn = OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
        ofn.hwndOwner = owner
        ofn.lpstrFilter = (AUDIO_FILTER_TEXT + "\0*.wav;*.mp3;*.wma;*.m4a;*.aac;*.ogg\0"
                           "所有文件 (*.*)\0*.*\0\0")
        ofn.nFilterIndex = 1
        ofn.lpstrFile = ctypes.cast(buf, wt.LPWSTR)
        ofn.nMaxFile = len(buf)
        ofn.lpstrInitialDir = APP_DIR
        ofn.lpstrTitle = "选择提示音乐文件（支持 wav / mp3 等）"
        ofn.Flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY
        ok = comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
        if not ok:
            err = comdlg32.CommDlgExtendedError()
            if err:
                log(f"SETTINGS: 文件选择框出错 err=0x{err:X}")
            return None
        return buf.value

    def change_alarm_file(self, src):
        """更换警报音：校验可播放 → 复制进程序目录 → 写 settings.json；返回 (ok, msg)"""
        if not src or not os.path.isfile(src):
            return False, "文件不存在"
        src = os.path.abspath(src)
        ext = os.path.splitext(src)[1].lower()
        kind, err = probe_audio_file(src)
        if not kind:
            return False, err
        default_path = default_alarm_path()
        was_playing = self.sound_playing
        if was_playing:
            self.stop_sound()
        try:
            settings = load_settings()
            old_name = settings.get("alarm_file") if isinstance(settings.get("alarm_file"), str) else ""
            if os.path.normcase(src) == os.path.normcase(default_path):
                # 选中程序自带 alarm.wav：恢复默认，删除自定义文件与设置
                settings.pop("alarm_file", None)
                if settings:
                    save_settings(settings)
                elif os.path.exists(SETTINGS_PATH):
                    try:
                        os.remove(SETTINGS_PATH)
                    except OSError as e:
                        log(f"删除空 settings.json 失败: {e}")
                self.wav_path = default_path
                self.audio_kind = "wav"
                self._remove_old_custom(old_name)
                msg = "已恢复默认警报音 alarm.wav"
            else:
                dst_name = CUSTOM_ALARM_PREFIX + ext
                dst = os.path.join(APP_DIR, dst_name)
                if os.path.normcase(src) != os.path.normcase(dst):
                    shutil.copyfile(src, dst)
                settings["alarm_file"] = dst_name
                save_settings(settings)
                if old_name and old_name != dst_name:
                    self._remove_old_custom(old_name)
                self.wav_path = dst
                self.audio_kind = kind
                msg = f"警报音已更换为：{os.path.basename(src)}"
        except Exception as e:
            log(f"SETTINGS: 保存警报音失败: {e}")
            return False, f"保存设置失败：{e}"
        if was_playing:
            self.start_sound()
        log(f"SETTINGS: 警报音已更新 path={self.wav_path} kind={self.audio_kind}")
        return True, msg

    def _remove_old_custom(self, name):
        """只删除程序目录内旧的 alarm_custom.* 副本，不动其它文件"""
        if not name or name == DEFAULT_ALARM_NAME:
            return
        base = os.path.basename(name)
        if not base.startswith(CUSTOM_ALARM_PREFIX + "."):
            return
        p = os.path.join(APP_DIR, base)
        if os.path.normcase(p) == os.path.normcase(self.wav_path or ""):
            return
        try:
            if os.path.isfile(p):
                os.remove(p)
        except OSError as e:
            log(f"删除旧自定义警报音失败: {e}")

    def on_settings(self):
        src = self.pick_audio_file()
        if not src:
            log("SETTINGS: 已取消选择音频文件")
            return
        ok, msg = self.change_alarm_file(src)
        if ok:
            if user32.IsWindowVisible(self.hwnd_main):
                user32.MessageBoxW(self.hwnd_main, msg, APP_TITLE, 0x40)
            else:
                self.tray_balloon("警报音设置已保存", msg)
        else:
            log(f"SETTINGS: 更换警报音失败: {msg}")
            user32.MessageBoxW(self.hwnd_main, f"更换警报音失败：\n{msg}", APP_TITLE, 0x30)  # MB_ICONWARNING

    # ---------- 窗口过程 ----------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        if os.environ.get("WQA_DEBUG") and msg == WM_COMMAND:
            log(f"WM_COMMAND hwnd=0x{hwnd:X} wparam=0x{wparam & 0xFFFFFFFF:X} lparam=0x{lparam & 0xFFFFFFFFFFFFFFFF:X} "
                f"(main=0x{self.hwnd_main or 0:X} popup=0x{self.hwnd_popup or 0:X}, type(hwnd)={type(hwnd).__name__})")
        if msg == self.msg_shellhook:
            code = wparam & 0xFFFF
            if os.environ.get("WQA_DEBUG"):
                log(f"SHELLHOOK code=0x{code:X} wP=0x{wparam & 0xFFFFFFFFFFFFFFFF:X} lP=0x{lparam & 0xFFFFFFFFFFFFFFFF:X}")
            if code == HSHELL_FLASH:
                h = lparam if user32.IsWindow(lparam or 0) else (wparam if user32.IsWindow(wparam or 0) else 0)
                if h:
                    try:
                        self.on_shell_flash(h)
                    except Exception as e:
                        log(f"on_shell_flash 异常: {e}")
            return 0
        if msg == self.msg_taskbar_created:
            if hwnd == self.hwnd_main:
                self.tray_add()
            return 0

        if hwnd == self.hwnd_main:
            if msg == WM_TIMER and wparam == TM_TICK:
                try:
                    self.on_tick()
                except Exception as e:
                    log(f"on_tick 异常: {e}")
                return 0
            if msg == WM_COMMAND:
                cid = wparam & 0xFFFF
                if os.environ.get("WQA_DEBUG"):
                    log(f"MAIN WM_COMMAND cid={cid} code={(wparam >> 16) & 0xFFFF}")
                if cid == ID_START:
                    self.start_monitoring()
                elif cid == ID_HIDE:
                    user32.ShowWindow(self.hwnd_main, SW_HIDE)
                    if self.state == "stopped":
                        self.tray_balloon("已隐藏到托盘", "当前处于停止监测状态，打开主窗口点【开始监测】可恢复。")
                    else:
                        self.tray_balloon("已隐藏到托盘", "程序仍在后台监测，排到战场会弹出提醒。")
                elif cid == ID_QUIT:
                    self.do_exit(0)
                return 0
            if msg == TRAY_CB:
                ev = lparam & 0xFFFF
                if ev in (0x0202, 0x0203):  # WM_LBUTTONUP / WM_LBUTTONDBLCLK
                    self.show_main()
                elif ev == 0x0205:  # WM_RBUTTONUP
                    self._show_tray_menu()
                return 0
            if msg == WM_APP + 61:  # 自测：在主线程模拟一次“魔兽闪烁”触发
                try:
                    self.trigger_alert(int(lparam or 0))
                except Exception as e:
                    log(f"trigger_alert 异常: {e}")
                return 0
            if msg == WM_APP + 60:  # 自测线程通知退出
                self.do_exit(int(lparam or 0))
                return 0
            if msg == WM_CLOSE:
                if os.environ.get("WQA_DEBUG"):
                    log(f"MAIN WM_CLOSE selftest={self.selftest} quitting={self.quitting}")
                if self.selftest or self.quitting:
                    self.do_exit(0)
                else:
                    user32.ShowWindow(self.hwnd_main, SW_HIDE)
                    self.tray_balloon("已隐藏到托盘", "程序仍在后台监测，排到战场会弹出提醒。")
                return 0
            if msg == WM_ERASEBKGND:
                rect = wt.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                user32.FillRect(wparam, ctypes.byref(rect), self.brush_main_bg)
                return 1
            if msg == WM_CTLCOLORSTATIC:
                hdc = wparam
                ctrl = lparam
                gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
                gdi32.SetBkColor(hdc, COL_MAIN_BG)
                if ctrl == self.hwnd_status:
                    color = {"monitoring": COL_GREEN, "alerting": COL_RED, "quiet": COL_ORANGE,
                             "idle": COL_TEXT_DIM, "stopped": COL_TEXT_DIM}.get(self.state, COL_TEXT)
                else:
                    color = COL_TEXT_DIM
                gdi32.SetTextColor(hdc, color)
                return self.brush_main_bg
            if msg == WM_DESTROY:
                if os.environ.get("WQA_DEBUG"):
                    log("MAIN WM_DESTROY")
                user32.PostQuitMessage(self.exit_code)
                return 0

        if hwnd == self.hwnd_popup and hwnd:
            if msg == WM_TIMER and wparam == TM_BLINK:
                self.popup_bg_idx = 1 - self.popup_bg_idx
                user32.InvalidateRect(hwnd, None, True)
                return 0
            if msg == WM_COMMAND:
                cid = wparam & 0xFFFF
                code = (wparam >> 16) & 0xFFFF
                if code == BN_CLICKED:
                    if cid == ID_CONFIRM:
                        self.on_confirm()
                    elif cid == ID_REQUEUE:
                        self.on_requeue()
                return 0
            if msg == WM_CLOSE:
                self.on_confirm()
                return 0
            if msg == WM_ERASEBKGND:
                rect = wt.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))
                user32.FillRect(wparam, ctypes.byref(rect), self.brush_popup[self.popup_bg_idx])
                return 1
            if msg == WM_CTLCOLORSTATIC:
                hdc = wparam
                gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
                gdi32.SetTextColor(hdc, COL_WHITE)
                return self.brush_popup[self.popup_bg_idx]
            if msg == WM_DESTROY:
                return 0

        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ---------- 消息循环 ----------
    def run(self):
        msg = wt.MSG()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self.exit_code_final = self.exit_code
        return self.exit_code

    # ---------- 自测 ----------
    def start_selftest(self):
        t = threading.Thread(target=self._selftest_thread, daemon=True)
        t.start()

    def _selftest_thread(self):
        """自测（在独立隐藏桌面运行，不影响桌面显示）：
        初始未开始 -> 点【开始监测】自动隐藏并开始 -> 触发提醒检查弹窗/声音 -> 点【重排】恢复监测
        -> 再触发 -> 点【确定】最小化并停止监测 -> 托盘恢复窗口点【开始监测】再次开始"""
        ok = True
        _tsleep = time.sleep

        def report(cond, msg):
            nonlocal ok
            tag = "PASS" if cond else "FAIL"
            line = f"[SELFTEST] {tag} - {msg}"
            self.selftest_messages.append(line)
            log(line)
            if not cond:
                ok = False

        def wait_until(cond, timeout):
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                if cond():
                    return True
                _tsleep(0.04)
            return cond()

        def click_ctrl(parent, ctrl_id, ctrl_hwnd):
            """向父窗口投递按钮点击产生的 WM_COMMAND(BN_CLICKED) 通知，等价于鼠标点击事件派发"""
            ok = user32.PostMessageW(parent, WM_COMMAND, (BN_CLICKED << 16) | ctrl_id, ctrl_hwnd or 0)
            if os.environ.get("WQA_DEBUG"):
                log(f"click_ctrl: PostMessage(parent=0x{parent:X}, id={ctrl_id}) -> ok={ok} err={ctypes.get_last_error()} IsWindow={bool(user32.IsWindow(parent))}")

        def inject_flash():
            """通过主线程消息模拟一次魔兽闪烁事件（确保弹窗创建在主线程）"""
            user32.PostMessageW(self.hwnd_main, WM_APP + 61, 0, 0x1234)

        try:
            _tsleep(0.8)
            report(bool(self.hwnd_main) and bool(user32.IsWindowVisible(self.hwnd_main)), "主窗口已创建并显示")
            report(self.state == "idle", f"初始状态为 idle/未开始监测 (实际 {self.state})")
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(self.hwnd_status, buf, 256)
            report("未开始监测" in buf.value, f"主窗口初始状态文字显示“未开始监测” (实际: {buf.value})")
            try:
                mp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selftest_main.bmp")
                if capture_window_bmp(self.hwnd_main, mp):
                    log(f"[SELFTEST] 主窗口截图已保存: {mp}")
            except Exception as e:
                log(f"[SELFTEST] 主窗口截图失败: {e}")

            # ---- 托盘【设置提示音乐】【关于】自测 ----
            expected_about = (
                "作者：本工具由魔兽世界无限PVP-风舞叶 飘零制作\n"
                "抖音：上山吃老虎\n"
                "声明：本程序功能由windows操作系统自身事件进行提醒，不读取游戏内存，不干扰游戏进程，不是外挂。"
            )
            report(ABOUT_TEXT == expected_about, "关于文案与要求逐字一致")

            if not HIDDEN_DESKTOP:
                seen_about = {"ok": False}

                def _close_about():
                    t0 = time.monotonic()
                    while time.monotonic() - t0 < 5.0:
                        h = user32.FindWindowW("#32770", "关于")
                        if h:
                            seen_about["ok"] = True
                            user32.PostMessageW(h, WM_CLOSE, 0, 0)
                            return
                        _tsleep(0.05)

                threading.Thread(target=_close_about, daemon=True).start()
                self.on_about()
                report(seen_about["ok"], "托盘【关于】弹窗能正常弹出并关闭")

                seen_dlg = {"ok": False}

                def _close_open_dlg():
                    t0 = time.monotonic()
                    while time.monotonic() - t0 < 6.0:
                        h = user32.FindWindowW("#32770", "选择提示音乐文件（支持 wav / mp3 等）")
                        if h:
                            seen_dlg["ok"] = True
                            user32.PostMessageW(h, WM_CLOSE, 0, 0)
                            return
                        _tsleep(0.05)

                threading.Thread(target=_close_open_dlg, daemon=True).start()
                picked = self.pick_audio_file()
                report(picked is None and seen_dlg["ok"], "托盘【设置提示音乐】文件选择框能正常打开，取消返回空")
            else:
                log("[SELFTEST] SKIP - 隐藏桌面下系统对话框（关于/文件选择框）不可用，对话框交互在交互桌面单独验证")

            # 自定义警报音流程：替换 wav → 拒绝非法文件 → 选 alarm.wav 恢复默认（结束后恢复现场）
            tmp_src = os.path.join(tempfile.gettempdir(), "wqa_selftest_src.wav")
            tmp_bad = os.path.join(tempfile.gettempdir(), "wqa_selftest_bad.mp3")
            settings_existed = os.path.exists(SETTINGS_PATH)
            orig_settings = None
            if settings_existed:
                with open(SETTINGS_PATH, "rb") as f:
                    orig_settings = f.read()
            orig_custom = resolve_saved_alarm()
            orig_custom_bytes = None
            if orig_custom:
                with open(orig_custom, "rb") as f:
                    orig_custom_bytes = f.read()
            orig_wav_path, orig_kind = self.wav_path, self.audio_kind
            try:
                shutil.copyfile(default_alarm_path(), tmp_src)
                ok_c, msg_c = self.change_alarm_file(tmp_src)
                custom_wav = os.path.join(APP_DIR, "alarm_custom.wav")
                got = (ok_c and os.path.normcase(self.wav_path) == os.path.normcase(custom_wav)
                       and self.audio_kind == "wav" and load_settings().get("alarm_file") == "alarm_custom.wav")
                report(got, f"设置自定义 wav 警报音：复制到程序目录并写入 settings.json ({msg_c})")
                with open(tmp_bad, "wb") as f:
                    f.write(b"this is not a real mp3 file" * 8)
                ok_b, msg_b = self.change_alarm_file(tmp_bad)
                report((not ok_b) and os.path.normcase(self.wav_path) == os.path.normcase(custom_wav),
                       f"非法/无法解码的文件被拒绝，原警报音不变 ({msg_b})")
                ok_r, msg_r = self.change_alarm_file(default_alarm_path())
                got_r = (ok_r and os.path.normcase(self.wav_path) == os.path.normcase(default_alarm_path())
                         and "alarm_file" not in load_settings() and not os.path.exists(custom_wav))
                report(got_r, f"选择自带 alarm.wav 恢复默认并清理自定义副本 ({msg_r})")
            except Exception as e:
                report(False, f"警报音设置自测异常: {e}")
            finally:
                try:
                    if settings_existed and orig_settings is not None:
                        with open(SETTINGS_PATH, "wb") as f:
                            f.write(orig_settings)
                    elif os.path.exists(SETTINGS_PATH):
                        os.remove(SETTINGS_PATH)
                    if orig_custom and orig_custom_bytes is not None and not os.path.exists(orig_custom):
                        with open(orig_custom, "wb") as f:
                            f.write(orig_custom_bytes)
                    p_new = os.path.join(APP_DIR, "alarm_custom.wav")
                    if ((not orig_custom) or os.path.normcase(orig_custom) != os.path.normcase(p_new)) and os.path.exists(p_new):
                        os.remove(p_new)
                    self.wav_path, self.audio_kind = orig_wav_path, orig_kind
                    for p in (tmp_src, tmp_bad):
                        if os.path.exists(p):
                            os.remove(p)
                except Exception as e:
                    log(f"[SELFTEST] 还原警报音设置现场失败: {e}")

            # 未开始监测时，即使魔兽闪烁也不应触发提醒
            inject_flash()
            _tsleep(0.4)
            report(self.alert_count == 0 and self.state == "idle",
                   f"未点击【开始监测】前不触发提醒 (state={self.state}, alert_count={self.alert_count})")

            # 点击【开始监测】→ 进入 monitoring 并自动隐藏到托盘
            btn = self.hwnd_btn_start
            report(btn is not None, "找到【开始监测】按钮句柄")
            click_ctrl(self.hwnd_main, ID_START, btn)
            got = wait_until(lambda: self.state == "monitoring", 2.0)
            report(got, f"点击【开始监测】后进入 monitoring 状态 (state={self.state})")
            report(wait_until(lambda: not bool(user32.IsWindowVisible(self.hwnd_main)), 1.5),
                   "点击【开始监测】后主窗口自动最小化到托盘（隐藏）")

            # 阶段 1：注入一次“魔兽闪烁”触发提醒（检测链路 HSHELL_FLASH 已在真实场景单独验证）
            _tsleep(0.3)
            fg_before = _h(user32.GetForegroundWindow())
            inject_flash()
            got = wait_until(lambda: self.state == "alerting", 2.0)
            report(got, f"触发后进入 alerting 状态 (state={self.state})")
            report(self.alert_count == 1, f"alert_count == 1 (实际 {self.alert_count})")
            report(self.hwnd_popup is not None and bool(user32.IsWindowVisible(self.hwnd_popup)), "提醒弹窗已显示")
            report(self.sound_playing, "提示音已开始（自测为 mute 模拟）")
            report(self.hwnd_btn_confirm is not None and self.hwnd_btn_requeue is not None,
                   "【确定】【重排】按钮已创建")
            ex = user32.GetWindowLongW(self.hwnd_popup, GWL_EXSTYLE)
            report(bool(ex & WS_EX_NOACTIVATE), "弹窗带 WS_EX_NOACTIVATE（不抢键盘焦点）")
            fg_after = _h(user32.GetForegroundWindow())
            report(fg_before == fg_after,
                   f"弹窗弹出不改变前台窗口 (before=0x{fg_before or 0:X}, after=0x{fg_after or 0:X})")

            _tsleep(0.5)
            try:
                bmp_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selftest_popup.bmp")
                if capture_window_bmp(self.hwnd_popup, bmp_path):
                    log(f"[SELFTEST] 弹窗截图已保存: {bmp_path}（PrintWindow 渲染）")
            except Exception as e:
                log(f"[SELFTEST] 截图失败（不影响功能）: {e}")

            # 提醒期间重复触发应被忽略
            inject_flash()
            _tsleep(0.3)
            report(self.alert_count == 1, f"提醒期间重复触发被忽略，alert_count 仍为 1 (实际 {self.alert_count})")

            # 阶段 2：点【重排】→ 停止声音/关闭弹窗/隐藏主窗口 → 静默后恢复监测
            btn = self.hwnd_btn_requeue
            report(btn is not None, "找到【重排】按钮句柄")
            click_ctrl(self.hwnd_popup, ID_REQUEUE, btn)
            got = wait_until(lambda: self.state == "quiet", 2.0)
            report(got, f"点击【重排】后进入 quiet 状态 (state={self.state})")
            report(self.hwnd_popup is None, "【重排】后弹窗已关闭")
            report(not self.sound_playing, "【重排】后提示音已停止")
            report(not bool(user32.IsWindowVisible(self.hwnd_main)), "【重排】后主窗口已最小化到托盘（隐藏）")
            got = wait_until(lambda: self.state == "monitoring", self.quiet_seconds + 2.0)
            report(got, f"静默 {self.quiet_seconds:.1f}s 后重新进入 monitoring 状态 (state={self.state})")

            # 阶段 3：再次触发 → 点【确定】→ 最小化程序并停止所有提醒和监测
            _tsleep(0.3)
            inject_flash()
            got = wait_until(lambda: self.state == "alerting", 2.0)
            report(got and self.alert_count == 2, f"再次触发提醒成功 (state={self.state}, alert_count={self.alert_count})")
            btn = self.hwnd_btn_confirm
            report(btn is not None, "找到【确定】按钮句柄")
            click_ctrl(self.hwnd_popup, ID_CONFIRM, btn)
            got = wait_until(lambda: self.state == "stopped", 2.0)
            report(got, f"点击【确定】后进入 stopped 状态 (state={self.state})")
            report(self.hwnd_popup is None and not self.sound_playing, "【确定】后弹窗关闭且提示音停止")
            report(not bool(user32.IsWindowVisible(self.hwnd_main)), "【确定】后程序已最小化到托盘（隐藏）")
            inject_flash()
            _tsleep(0.3)
            report(self.alert_count == 2 and self.state == "stopped",
                   f"停止监测期间不再触发提醒 (state={self.state}, alert_count={self.alert_count})")

            # 阶段 4：从托盘恢复主窗口 → 点【开始监测】→ 恢复监测循环
            self.show_main()
            _tsleep(0.4)
            report(bool(user32.IsWindowVisible(self.hwnd_main)), "从托盘恢复主窗口显示")
            btn = self.hwnd_btn_start
            report(btn is not None, "找到【开始监测】按钮句柄")
            click_ctrl(self.hwnd_main, ID_START, btn)
            got = wait_until(lambda: self.state == "monitoring", 2.0)
            report(got, f"点击【开始监测】后恢复 monitoring 状态 (state={self.state})")
            report(wait_until(lambda: not bool(user32.IsWindowVisible(self.hwnd_main)), 1.5),
                   "点击【开始监测】后主窗口再次自动最小化到托盘")
            inject_flash()
            got = wait_until(lambda: self.state == "alerting" and self.alert_count == 3, 2.0)
            report(got, f"恢复监测后能再次触发提醒 (state={self.state}, alert_count={self.alert_count})")
        except Exception as e:
            import traceback
            report(False, f"自测异常: {e}\n{traceback.format_exc()}")

        # 仅在失败路径（或【确定】未退出）才会走到这里：通知主窗口结束
        log(f"[SELFTEST] 结果: {'ALL PASS' if ok else 'FAILED'}")
        self.selftest_failed = not ok
        user32.PostMessageW(self.hwnd_main, WM_APP + 60, 0, 1 if not ok else 0)


def main():
    # 兼容无控制台运行（pythonw）时的日志输出
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description=APP_TITLE)
    ap.add_argument("--mute", action="store_true", help="调试：不实际播放提示音")
    ap.add_argument("--quiet", type=float, default=QUIET_SECONDS_DEFAULT,
                    help=f"关闭弹窗后等待魔兽静默多少秒恢复监测（默认 {QUIET_SECONDS_DEFAULT}）")
    ap.add_argument("--selftest", action="store_true", help="自测模式：模拟魔兽窗口闪烁并自动点按钮验证全流程（静音）")
    args = ap.parse_args()

    selftest = args.selftest
    mute = args.mute or selftest
    quiet = 1.2 if selftest else max(0.5, args.quiet)

    # 自测模式：切到独立隐藏桌面运行，避免窗口和弹窗打扰当前桌面
    global HIDDEN_DESKTOP
    if selftest:
        if os.environ.get("WQA_SELFTEST_VISIBLE"):
            log("自测在当前桌面运行（可见，用于验证系统对话框交互）")
        else:
            try:
                hdesk = user32.CreateDesktopW("WowQueueAlertSelfTestDesk", None, None, 0, 0x000F01FF, None)
                if hdesk:
                    user32.SetThreadDesktop(hdesk)
                    HIDDEN_DESKTOP = True
                    log("自测运行在独立隐藏桌面（桌面不可见，不影响你的操作）")
            except Exception as e:
                log(f"创建隐藏桌面失败（改在当前桌面自测）: {e}")

    # 单实例检查（自测模式跳过）
    mutex = None
    if not selftest:
        mutex = kernel32.CreateMutexW(None, False, "Local\\WowQueueAlert_SingleInstance")
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            user32.MessageBoxW(None, "提醒程序已在运行，请查看系统托盘图标（或已打开的主窗口）。",
                               APP_TITLE, 0x40)  # MB_OK | MB_ICONINFORMATION
            return 0

    try:
        app = AlertApp(mute=mute, quiet_seconds=quiet, selftest=selftest)
    except Exception as e:
        log(f"启动失败: {e}")
        user32.MessageBoxW(None, f"启动失败：{e}", APP_TITLE, 0x10)
        return 1

    log(f"启动完成：DPI={app.dpi}，静默阈值={quiet}s，警报音={app.wav_path}")
    log("监测中：请把魔兽窗口最小化或切到后台，排到战场后会弹出提醒窗口。")

    if selftest:
        app.start_selftest()

    code = app.run()
    if selftest:
        if app.selftest_failed:
            log("SELFTEST FAILED")
            return 2
        log("SELFTEST ALL PASS")
        return 0
    return code


if __name__ == "__main__":
    sys.exit(main())
