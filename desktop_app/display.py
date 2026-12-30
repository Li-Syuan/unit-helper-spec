"""Windows DPI awareness for the WebView2 host."""
import ctypes
from ctypes import wintypes
import sys


def awareness():
    if sys.platform != 'win32':
        return 'not_windows'
    try:
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        return {0:'unaware', 1:'system', 2:'per_monitor'}.get(
            user.GetAwarenessFromDpiAwarenessContext(user.GetThreadDpiAwarenessContext()), 'unknown')
    except (AttributeError, OSError):
        return 'unknown'


def initialize_dpi():
    """Run before creating the first window and preserve higher awareness."""
    before = awareness()
    if before != 'unaware':
        return {'before':before, 'after':before, 'changed':False}
    try:
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        changed = bool(user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-2)))
    except (AttributeError, OSError):
        try:
            changed = bool(ctypes.windll.user32.SetProcessDPIAware())
        except (AttributeError, OSError):
            changed = False
    return {'before':before, 'after':awareness(), 'changed':changed}
