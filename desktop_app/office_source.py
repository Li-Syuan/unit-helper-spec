"""Windows only. The native picker supplies a Path. Bindings never cross the bridge."""
from contextlib import ExitStack
import ctypes as c
from ctypes.wintypes import BOOL, DWORD, FILETIME, HANDLE, LPCWSTR, LPWSTR, LPVOID
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
import re

from . import office_files


_MESSAGES = {
    'unsafe': '請選擇本機固定磁碟的一般檔案，不能使用連結或重新導向的資料夾。',
    'changed': '來源位置已變更，請重新選取來源並確認。',
    'missing': '找不到來源，請確認檔案仍在原位置。',
    'busy': '來源正在使用或讀取時有變動，請等候存檔完成後再試。',
    'too_large': '來源檔案超過 3 MiB，請分批處理。',
    'invalid': '請核對來源格式及內容，支援 CSV、TSV、TXT、MD、XLSX 或 DOCX。',
    'unreadable': '無法讀取來源，請檢查檔案及存取權限。',
}


class SourceError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(_MESSAGES[code])


class _Info(c.Structure):
    """BY_HANDLE_FILE_INFORMATION"""
    _fields_ = [('attributes', DWORD), ('created', FILETIME), ('accessed', FILETIME),
                ('written', FILETIME), ('volume', DWORD), ('size_hi', DWORD),
                ('size_lo', DWORD), ('links', DWORD), ('id_hi', DWORD), ('id_lo', DWORD)]

    @property
    def size(self):
        return self.size_hi << 32 | self.size_lo

    @property
    def ticks(self):
        return self.written.dwHighDateTime << 32 | self.written.dwLowDateTime


if os.name == 'nt':
    _kernel = c.WinDLL('kernel32', use_last_error=True)

    def _api(name, result, *args):
        fn = getattr(_kernel, name)
        fn.argtypes, fn.restype = args, result
        return fn

    _drive = _api('GetDriveTypeW', DWORD, LPCWSTR)
    _volume = _api('GetVolumeNameForVolumeMountPointW', BOOL, LPCWSTR, LPWSTR, DWORD)
    _open = _api('CreateFileW', HANDLE, LPCWSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE)
    _close = _api('CloseHandle', BOOL, HANDLE)
    _type = _api('GetFileType', DWORD, HANDLE)
    _info = _api('GetFileInformationByHandle', BOOL, HANDLE, c.POINTER(_Info))
    _final = _api('GetFinalPathNameByHandleW', DWORD, HANDLE, LPWSTR, DWORD, DWORD)
    _read = _api('ReadFile', BOOL, HANDLE, LPVOID, DWORD, c.POINTER(DWORD), LPVOID)


def _validate(path):
    if (os.name != 'nt' or not isinstance(path, Path) or not path.is_absolute()
            or not re.fullmatch('[A-Za-z]:', path.drive) or not path.name
            or any(part.endswith((' ', '.')) or Path(part).is_reserved()
                   or re.search(r'[:*?"<>|\x00-\x1f\ud800-\udfff]', part)
                   for part in path.parts[1:])):
        raise SourceError('unsafe')
    if path.suffix.lower() not in ('.csv', '.tsv', '.txt', '.md', '.xlsx', '.docx'):
        raise SourceError('invalid')


def _inspect(handle, folder):
    info = _Info()
    if not _info(handle, c.byref(info)):
        raise SourceError('unreadable')
    # REPARSE_POINT, OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
    if (info.attributes & (0x400 | 0x1000 | 0x40000 | 0x400000)
            or bool(info.attributes & 0x10) != folder or not folder and info.links != 1):
        raise SourceError('unsafe')
    if not folder and info.size > office_files._LIMIT:
        raise SourceError('too_large')
    return info


def _pin(stack, name, folder):
    # OPEN_EXISTING, OPEN_REPARSE_POINT, BACKUP_SEMANTICS. Hold every ancestor
    # without sharing write/delete access until the final read has completed.
    # Include FILE_LIST_DIRECTORY in the access mask for sharing checks.
    # A metadata-only handle does not exclude competing writers/renames.
    handle = _open(name, 0x81 if folder else 0x80000000, 1, None, 3, 0x02200000, None)
    if handle == HANDLE(-1).value:
        error = c.get_last_error()
        if error in (2, 3):
            raise SourceError('missing')
        raise SourceError('busy' if error in (32, 33) else 'unreadable')
    stack.callback(_close, handle)
    if _type(handle) != 1:  # FILE_TYPE_DISK
        raise SourceError('unsafe')
    info = _inspect(handle, folder)
    target = c.create_unicode_buffer(32768)
    n = _final(handle, target, len(target), 1)  # normalized path, VOLUME_NAME_GUID
    if not 0 < n < len(target) or os.path.normcase(target.value) != os.path.normcase(name):
        raise SourceError('unsafe')
    return handle, info


def _snapshot(path, expected=None):
    _validate(path)
    root = c.create_unicode_buffer(64)
    if _drive(path.anchor) != 3 or not _volume(path.anchor, root, len(root)):
        raise SourceError('unsafe')
    # Use the volume GUID for the entire walk, independent of drive remapping.
    name = root.value
    anchor = sha256((name + str(path)).encode('utf-8'))
    with ExitStack() as stack:
        for part in path.parts[1:-1]:
            name += part
            _, directory = _pin(stack, name, True)
            anchor.update(f'/{directory.volume}:{directory.id_hi}:{directory.id_lo}'.encode())
            name += '\\'
        binding = dict(path=str(path), label=path.name, anchor=anchor.hexdigest())
        if expected is not None and binding != expected:
            raise SourceError('changed')
        handle, before = _pin(stack, name + path.name, False)
        if expected is None:
            return binding
        raw = c.create_string_buffer(before.size + 1)
        count = DWORD()
        if not _read(handle, raw, len(raw), c.byref(count), None):
            raise SourceError('unreadable')
        after = _inspect(handle, False)
        if count.value != before.size or before.size != after.size or before.ticks != after.ticks:
            raise SourceError('busy')
    modified = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=before.ticks // 10)
    data = raw[:count.value]
    return dict(office_files.read_bytes(path.suffix.lower(), data),
                digest=sha256(data).hexdigest(), modified=modified.isoformat())


def bind_source(path: Path) -> dict:
    """For service-side storage only. Only label may be presented to the user."""
    try:
        return _snapshot(path)
    except SourceError:
        raise
    except Exception:
        raise SourceError('unreadable') from None


def load_source(binding: dict) -> dict:
    try:
        if type(binding) is not dict or not isinstance(binding.get('path'), str):
            raise SourceError('changed')
        return _snapshot(Path(binding['path']), binding)
    except SourceError:
        raise
    except office_files.OfficeFileError:
        raise SourceError('invalid') from None
    except Exception:
        raise SourceError('unreadable') from None
