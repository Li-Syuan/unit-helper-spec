"""Application identity and bundled icons; independent of cwd and user data paths."""
from pathlib import Path
import sys

APP_NAME = 'QA agent'
APP_ID = 'QAagent.UnitHelper.Desktop'
ASSETS = Path(__file__).resolve().parent / 'assets'


def set_windows_identity():
    if sys.platform != 'win32':
        return True
    try:
        import ctypes
        setter = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        setter.argtypes = [ctypes.c_wchar_p]
        setter.restype = ctypes.c_long
        return setter(APP_ID) == 0
    except (AttributeError, OSError):
        return False
