"""Synthetic local files only. No shell, network or user documents."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_app import office_source as source
from desktop_app.office_source import SourceError, bind_source, load_source


@unittest.skipUnless(os.name == 'nt', 'Windows file handle contract')
class OfficeSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / '文件'
        self.folder.mkdir()
        self.file = self.folder / '每週.CSV'
        self.file.write_bytes(b'id,n\r\na,12\r\n')

    def rejected(self, code, fn, arg):
        with self.assertRaises(SourceError) as error:
            fn(arg)
        self.assertEqual(error.exception.code, code)
        self.assertTrue(str(self.root) not in str(error.exception))
        self.assertTrue(self.file.name not in str(error.exception))

    def test_replacement_and_snapshot_metadata(self):
        binding = json.loads(json.dumps(bind_source(self.file)))
        self.assertEqual(binding['label'], self.file.name)
        self.assertTrue(binding['path'] == str(self.file))
        self.assertEqual(load_source(binding)['text'], 'id\tn\r\na\t12')
        replacement = self.folder / 'new.csv'
        raw = b'\xef\xbb\xbfid,n\na,25'
        replacement.write_bytes(raw)
        replacement.replace(self.file)
        result = load_source(binding)
        self.assertEqual(set(result), {'text', 'kind', 'warnings', 'digest', 'modified'})
        self.assertEqual(result['kind'], 'table')
        self.assertEqual(result['text'], 'id\tn\r\na\t25')
        self.assertEqual(result['digest'], sha256(raw).hexdigest())
        modified = datetime.fromisoformat(result['modified'])
        self.assertEqual(modified.tzinfo, timezone.utc)
        self.assertAlmostEqual(modified.timestamp(), self.file.stat().st_mtime, places=4)

    def test_refuse_bad_names_before_io(self):
        with patch.object(source, '_drive') as drive:
            for value in ('input.csv', r'C:input.csv', r'\\server\share\input.csv',
                          r'\\?\C:\input.csv', r'\\.\NUL.csv', r'C:\aux.txt',
                          r'C:\bad:stream.csv', r'C:\dir.\input.csv', r'C:\..\input.csv'):
                self.rejected('unsafe', bind_source, Path(value))
            self.rejected('unsafe', bind_source, str(self.file))
            self.rejected('invalid', bind_source, self.file.with_suffix('.xlsm'))
            drive.assert_not_called()
            drive.return_value = 4  # mapped network drive
            self.rejected('unsafe', bind_source, self.file)

    def test_changed_directory_or_binding(self):
        binding = bind_source(self.file)
        self.rejected('changed', load_source, dict(binding, anchor=''))
        self.rejected('changed', load_source, dict(binding, label='else.csv'))
        self.rejected('changed', load_source, {})
        self.folder.rename(self.root / 'old')
        self.folder.mkdir()
        self.file.write_bytes(b'new')
        self.rejected('changed', load_source, binding)

    def test_reparse_or_cloud_file(self):
        import ctypes
        binding = bind_source(self.file)
        info = source._info

        def altered(handle, out):
            result = info(handle, out)
            meta = ctypes.cast(out, ctypes.POINTER(source._Info)).contents
            if not meta.attributes & 0x10:
                meta.attributes |= flag
            return result

        with patch.object(source, '_info', altered):
            for flag in (0x400, 0x1000, 0x40000, 0x400000):
                self.rejected('unsafe', bind_source, self.file)
                self.rejected('unsafe', load_source, binding)

    def test_reparse_point_ancestor(self):
        import _winapi
        binding = bind_source(self.file)
        moved = self.folder.rename(self.root / 'moved')
        _winapi.CreateJunction(str(moved), str(self.folder))
        try:
            self.rejected('unsafe', bind_source, self.file)
            self.rejected('unsafe', load_source, binding)
        finally:
            self.folder.rmdir()

    def test_hardlink_and_wrong_file_type(self):
        binding = bind_source(self.file)
        os.link(self.file, self.root / 'alias.csv')
        self.rejected('unsafe', bind_source, self.file)
        self.rejected('unsafe', load_source, binding)
        self.file.unlink()
        self.rejected('missing', load_source, binding)
        self.file.mkdir()
        self.rejected('unsafe', load_source, binding)

    def test_oversize_invalid_and_private_errors(self):
        binding = bind_source(self.file)
        with self.file.open('wb') as writer:
            writer.truncate(3 * 1024**2 + 1)
        self.rejected('too_large', bind_source, self.file)
        self.rejected('too_large', load_source, binding)
        self.file.write_bytes(b'\xff')
        self.rejected('invalid', load_source, binding)
        with patch.object(source.office_files, 'read_bytes', side_effect=RuntimeError(str(self.file))):
            self.rejected('unreadable', load_source, binding)

    def test_writer_blocks_read_and_read_blocks_rename(self):
        binding = bind_source(self.file)
        with self.file.open('ab'):
            self.rejected('busy', load_source, binding)
        read = source._read

        def during_read(*args):
            with self.assertRaises(PermissionError):
                self.file.rename(self.folder / 'changed.csv')
            with self.assertRaises(PermissionError):
                self.folder.rename(self.root / 'changed')
            return read(*args)

        with patch.object(source, '_read', during_read):
            self.assertEqual(load_source(binding)['kind'], 'table')

    def test_short_read_rejected_before_parsing(self):
        binding = bind_source(self.file)
        with patch.object(source, '_read', return_value=True), \
                patch.object(source.office_files, 'read_bytes') as parse:
            self.rejected('busy', load_source, binding)
            parse.assert_not_called()
