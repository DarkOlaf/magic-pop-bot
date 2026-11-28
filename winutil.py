"""Small Windows helpers: find a window, give it our icon, group it with our app on the taskbar."""

import ctypes
import uuid
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")

WM_SETICON = 0x0080
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
VT_LPWSTR = 31
APP_ID = "DarkOlaf.MagicPopBot"

user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                              ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
_ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_ENUM_PROC, wintypes.LPARAM]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def from_str(cls, s):
        u = uuid.UUID(s)
        g = cls(u.time_low, u.time_mid, u.time_hi_version)
        g.Data4[:] = list(u.bytes[8:])
        return g


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("pwszVal", ctypes.c_wchar_p), ("pad", ctypes.c_void_p)]


_IID_IPropertyStore = GUID.from_str("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
_PKEY_FMTID = "9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"
PKEY_AppUserModel_ID = PROPERTYKEY(GUID.from_str(_PKEY_FMTID), 5)
PKEY_AppUserModel_RelaunchIconResource = PROPERTYKEY(GUID.from_str(_PKEY_FMTID), 3)


def set_process_app_id(app_id=APP_ID):
    """Group this process's windows under our own taskbar button (not python.exe's)."""
    try:
        shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        pass


def find_window(title):
    found = []

    def cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith(title):
                found.append(hwnd)
        return True

    user32.EnumWindows(_ENUM_PROC(cb), 0)
    return found[0] if found else None


_icon_cache = {}


def set_window_icon(hwnd, ico_path):
    for which, size in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
        key = (ico_path, size)
        if key not in _icon_cache:
            _icon_cache[key] = user32.LoadImageW(None, ico_path, IMAGE_ICON, size, size, LR_LOADFROMFILE)
        if _icon_cache[key]:
            user32.SendMessageW(hwnd, WM_SETICON, which, _icon_cache[key])


def set_window_app_id(hwnd, app_id=APP_ID, icon_path=None):
    """Make another process's window share our taskbar button and icon."""
    store = ctypes.c_void_p()
    hr = shell32.SHGetPropertyStoreForWindow(wintypes.HWND(hwnd), ctypes.byref(_IID_IPropertyStore),
                                             ctypes.byref(store))
    if hr != 0 or not store:
        return False
    vtbl = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0],
                       ctypes.POINTER(ctypes.c_void_p))
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                                   ctypes.POINTER(PROPVARIANT))(vtbl[6])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    ok = True
    if icon_path:
        pv = PROPVARIANT(vt=VT_LPWSTR, pwszVal=icon_path)
        set_value(store, ctypes.byref(PKEY_AppUserModel_RelaunchIconResource), ctypes.byref(pv))
    pv = PROPVARIANT(vt=VT_LPWSTR, pwszVal=app_id)
    ok = set_value(store, ctypes.byref(PKEY_AppUserModel_ID), ctypes.byref(pv)) == 0
    release(store)
    return ok
