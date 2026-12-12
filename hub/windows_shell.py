"""Tells Windows what this app is, so pinning it to the taskbar works.

A pinned window normally reopens only the program behind it, which here is Python on its own.
These properties give Windows the app's real name, icon and launch command instead.
"""
import ctypes
from ctypes import wintypes
from pathlib import Path

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent

APP_ID = "ThorHub.App"
APP_NAME = "Thor Hub"
ICON_FILE = CODE / "thor_hub.ico"
RELAUNCH_COMMAND = f'"{ROOT / ".venv" / "Scripts" / "pythonw.exe"}" "{CODE / "thor_hub.py"}"'

VT_LPWSTR = 31
GPS_READWRITE = 2
SET_VALUE, GET_VALUE, COMMIT, RELEASE = 6, 5, 7, 2


class GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", wintypes.WORD), ("r1", wintypes.WORD), ("r2", wintypes.WORD), ("r3", wintypes.WORD),
                ("value", ctypes.c_void_p), ("extra", ctypes.c_void_p)]


def _guid(a, b, c, *d):
    return GUID(a, b, c, (ctypes.c_ubyte * 8)(*d))


IID_PROPERTY_STORE = _guid(0x886D8EEB, 0x8CF2, 0x4446, 0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99)
APP_MODEL = _guid(0x9F4C2855, 0x9F79, 0x4B39, 0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3)
KEY_RELAUNCH_COMMAND = PROPERTYKEY(APP_MODEL, 2)
KEY_RELAUNCH_ICON = PROPERTYKEY(APP_MODEL, 3)
KEY_RELAUNCH_NAME = PROPERTYKEY(APP_MODEL, 4)
KEY_ID = PROPERTYKEY(APP_MODEL, 5)


def _method(store, index, *argtypes):
    table = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])


def _set(store, key, text):
    value = ctypes.create_unicode_buffer(text)
    variant = PROPVARIANT(vt=VT_LPWSTR, value=ctypes.cast(value, ctypes.c_void_p))
    return _method(store, SET_VALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
        store, ctypes.byref(key), ctypes.byref(variant))


def _get(store, key):
    variant = PROPVARIANT()
    if _method(store, GET_VALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
            store, ctypes.byref(key), ctypes.byref(variant)) != 0 or variant.vt != VT_LPWSTR:
        return None
    return ctypes.wstring_at(variant.value)


def _release(store):
    table = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[RELEASE])(store)


def set_window_identity(hwnd, app_id=APP_ID, name=APP_NAME, icon=ICON_FILE, command=RELAUNCH_COMMAND):
    """Makes a pin of this window reopen the app, with its own name and icon."""
    ctypes.windll.ole32.CoInitialize(None)
    function = ctypes.windll.shell32.SHGetPropertyStoreForWindow
    function.argtypes = [wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    store = ctypes.c_void_p()
    if function(hwnd, ctypes.byref(IID_PROPERTY_STORE), ctypes.byref(store)) != 0:
        return False
    results = [
        _set(store, KEY_ID, app_id),
        _set(store, KEY_RELAUNCH_COMMAND, command),
        _set(store, KEY_RELAUNCH_NAME, name),
        _set(store, KEY_RELAUNCH_ICON, f"{icon},0"),
    ]
    same = _get(store, KEY_RELAUNCH_COMMAND) == command and _get(store, KEY_ID) == app_id
    _release(store)
    return all(result == 0 for result in results) and same


def set_shortcut_identity(path, app_id=APP_ID):
    """Gives a shortcut the same identity, so it shares a taskbar button with the running app."""
    ctypes.windll.ole32.CoInitialize(None)
    function = ctypes.windll.shell32.SHGetPropertyStoreFromParsingName
    function.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    store = ctypes.c_void_p()
    if function(str(path), None, GPS_READWRITE, ctypes.byref(IID_PROPERTY_STORE), ctypes.byref(store)) != 0:
        return False
    saved = _set(store, KEY_ID, app_id) == 0 and _method(store, COMMIT)(store) == 0
    _release(store)
    return saved


def read_shortcut_identity(path):
    ctypes.windll.ole32.CoInitialize(None)
    function = ctypes.windll.shell32.SHGetPropertyStoreFromParsingName
    function.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    store = ctypes.c_void_p()
    if function(str(path), None, 0, ctypes.byref(IID_PROPERTY_STORE), ctypes.byref(store)) != 0:
        return None
    value = _get(store, KEY_ID)
    _release(store)
    return value
