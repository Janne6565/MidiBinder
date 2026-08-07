"""Identify the application the user is currently focused on."""

import ctypes
from ctypes import wintypes

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MAX_PATH_BUF = 512


def get_focused_app():
    """Return the executable name of the foreground window, or None.

    Uses QueryFullProcessImageNameW rather than psutil so that querying an
    elevated process only needs the limited-information right.
    """
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
        )
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(_MAX_PATH_BUF)
            size = wintypes.DWORD(_MAX_PATH_BUF)
            ctypes.windll.kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size)
            )
            return buf.value.split("\\")[-1] if buf.value else None
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return None
